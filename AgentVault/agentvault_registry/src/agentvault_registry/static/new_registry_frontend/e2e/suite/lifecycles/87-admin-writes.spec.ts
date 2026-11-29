/**
 * The frame admin's harmless writes, each taken back (§FESUITE, 2026-10-10; his batch "harmless admin writes"). The
 * admin is logged in over the API and never signed out; what is made is the suite's own and is taken back:
 *   - a broadcast aimed at one organization (the suite's, its one member a fresh developer): its button and toast name
 *     the organization's members as its reach; the member's console receives it live and lists it, while a developer
 *     outside the organization, connected at the same moment, receives nothing; retracted, it leaves the member's bell;
 *   - an invite code minted in Settings → Invitations (no admin grants): the registry calls it valid; revoked, invalid
 *     (V0595 shows the tab on an open registry too, its panel saying what a code is worth there; NOT MEASURED there on
 *     a console before V0595, which showed the tab only where a code is needed);
 *   - a registry card field (the description) edited in the card editor reaches the public card, and put back the same
 *     way leaves the WHOLE card as it was (the editor saves every section it read: a section it changed without being
 *     asked would be a defect; the card is restored from the snapshot either way).
 * Red on V0591 by design: the org broadcast's live push reached every connected developer (the outsider received it),
 * and its button and toast claimed every live connection on the frame as its reach; the first save in the card editor
 * dropped "operator since" from the published card (measured on sbx-beta, fe/batch-v0592 (7)).
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { ledger, registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast, uniqueName } from '../support/env'
import { confirmDialog, openRoute, pinia, settle, toast } from '../support/ui'

const bellTitles = (p: Page) => pinia<string[]>(p, 'notifications', (s) => (s.items || []).map((i: any) => String(i.title || '')))
const socketOpen = (p: Page) => pinia<boolean>(p, 'realtime', (s) => !!s.isConnected)

test('admin_org_broadcast_reaches_its_members_only', async ({ page, context, steps, api, openAs }) => {
  test.setTimeout(6 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-writes', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const member = await registerDeveloper(api, 'bcmember')
  const outsider = await registerDeveloper(api, 'bcoutsider')
  const orgName = uniqueName('bcorg')
  const made = await api.json('POST', '/api/v1/organizations', { token: member.token, body: { name: orgName, description: 'made by the console lifecycle suite' } })
  if (made.status >= 300) throw new Error(`the organization (${made.status}): ${JSON.stringify(made.body).slice(0, 160)}`)
  const orgId = String(made.body?.id || '')
  ledger('organization', { name: orgName, id: orgId, owner: member.email })
  const adminToken = await api.login(admin!.email, admin!.password)
  await seedSession(context, adminToken)
  const title = `${PREFIX} org notice`
  let broadcastId = 0
  const memberPage = await openAs(member.token)
  const outsiderPage = await openAs(outsider.token)
  let buttonSaid = ''
  let toastSaid = ''

  try {
    await steps.run('both-consoles-listen', 'ui:developer', async () => {
      for (const [who, p] of [['member', memberPage], ['outsider', outsiderPage]] as const) {
        await openRoute(p, '/mission-control')
        await expect.poll(() => socketOpen(p), { timeout: 30_000, message: `the ${who}'s console opens its socket` }).toBe(true)
      }
      return 'the member\'s and the outsider\'s consoles hold an open socket'
    })

    await steps.run('the-admin-broadcasts-to-one-organization', 'ui:admin', async () => {
      expect(await openRoute(page, '/admin/broadcasts')).toBe('/admin/broadcasts')
      await page.locator('.adb-compose-btn').click()
      const modal = page.locator('.adb-modal')
      await expect(modal).toBeVisible()
      await modal.locator('input').first().fill(title)
      await modal.locator('textarea').fill('A notice for one organization, sent by the console lifecycle suite.')
      await modal.locator('input[maxlength="255"]').fill(orgId)
      const send = page.locator('.adb-modal-footer .adb-btn-primary')
      buttonSaid = (await send.innerText()).trim()
      const posted = page.waitForResponse((r) => /\/api\/v1\/admin\/broadcasts$/.test(new URL(r.url()).pathname) && r.request().method() === 'POST')
      await send.click()
      const resp = await posted
      expect(resp.status(), 'the registry took the broadcast').toBeLessThan(300)
      broadcastId = Number((await resp.json())?.id || 0)
      const said = await toast(page, 'success', /sent to|pushed to/i)
      toastSaid = said
      await expect(page.locator('.adb-row').filter({ hasText: title }), 'the list shows it').toBeVisible({ timeout: 15_000 })
      return `#${broadcastId} to the organization; "${said.slice(0, 90)}"`
    })

    await steps.check('the-send-names-the-organizations-members-as-its-reach', 'ui:admin', async () => {
      expect({ button: buttonSaid, toast: toastSaid }, 'the button and the toast name the organization\'s members, not every connection')
        .toMatchObject({ button: expect.stringMatching(/organization's members/i), toast: expect.stringMatching(/organization's members/i) })
      return `button "${buttonSaid}"; toast "${toastSaid.slice(0, 80)}"`
    })

    await steps.run('the-member-gets-it-live-and-the-outsider-does-not', 'ui:developer', async () => {
      await expect.poll(() => bellTitles(memberPage), { timeout: 20_000, message: 'the member\'s bell lists it, live' }).toContain(title)
      // the push and the outsider's socket are the same moment: a few seconds more, then read the outsider's bell
      await memberPage.waitForTimeout(3_000)
      const leaked = (await bellTitles(outsiderPage)).includes(title)
      // and from a fresh read: the bell's list is scoped on the registry (§bc4 T4.4), the live push must be too
      await outsiderPage.reload({ waitUntil: 'domcontentloaded' })
      await settle(outsiderPage)
      const afterRead = (await bellTitles(outsiderPage)).includes(title)
      expect({ live: leaked, afterRead }, 'the outsider receives nothing of it').toEqual({ live: false, afterRead: false })
      return 'the member\'s bell listed it live; the outsider received nothing, live or on a fresh read'
    })

    await steps.run('retracted-it-leaves-the-members-bell', 'ui:admin', async () => {
      if (!broadcastId) return new NotMeasuredHere('no broadcast id (the step before)')
      const row = page.locator('.adb-row').filter({ hasText: title })
      await row.locator('.adb-icon-btn-danger').click()
      await confirmDialog(page)
      await expect(row.locator('.adb-status-retracted'), 'the row reads retracted').toBeVisible({ timeout: 15_000 })
      broadcastId = -broadcastId
      await expect.poll(() => bellTitles(memberPage), { timeout: 20_000, message: 'it leaves the member\'s bell' }).not.toContain(title)
      return 'retracted: the row reads retracted and the member\'s bell no longer lists it'
    })
  } finally {
    if (broadcastId > 0) await api.json('DELETE', `/api/v1/admin/broadcasts/${broadcastId}`, { token: adminToken })
    if (orgId) await api.json('DELETE', `/api/v1/organizations/${orgId}`, { token: member.token })
  }
  await settle(page)
  steps.assertChecks()
})

test('admin_invite_code_minted_and_revoked', async ({ page, context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-invite-code', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  await seedSession(context, await api.login(admin!.email, admin!.password))
  let code = ''
  const valid = async (c: string) => {
    const r = await api.json('GET', `/api/v1/admin/invite-codes/validate/${encodeURIComponent(c)}`)
    return r.status === 200 ? r.body?.valid === true : false
  }

  try {
    await steps.run('a-code-is-minted', 'ui:admin', async () => {
      // V0595: the tab shows to every admin; where registration is open the panel says a code is asked for nowhere and
      // grants nothing until invite-only is on, and minting stays offered. A console before V0595 hid the tab there.
      const cfg = await api.json('GET', '/api/v1/auth/registration-config')
      const open = cfg.body?.beta_invite_required !== true
      await openRoute(page, '/settings?tab=invitations')
      const panel = page.locator('.iv-field').first()
      if (open && !(await panel.waitFor({ state: 'visible', timeout: 20_000 }).then(() => true, () => false))) {
        if (deployedConsoleAtLeast(595)) throw new Error('registration is open here and this console (V0595 or later, as deployed) shows no Invitations tab: V0595 shows it to every admin')
        return new NotMeasuredHere('registration is open here and this console hides the Invitations tab there (a console before V0595)')
      }
      await expect(panel, 'the invitations panel').toBeVisible({ timeout: 20_000 })
      if (open) await expect(page.locator('[data-testid="iv-open-registration"]'), 'an open registry\'s panel says what a code is worth here').toBeVisible()
      await page.locator('.iv-field').filter({ hasText: /how many/i }).locator('input').fill('1')
      await page.locator('.iv-field').filter({ hasText: /uses per code/i }).locator('input').fill('1')
      await page.locator('.iv-field').filter({ hasText: /^\s*note/i }).locator('input').fill(`${PREFIX} code`)
      await expect(page.locator('[data-testid="iv-grants-admin"]'), 'an ordinary code').not.toBeChecked()
      await page.locator('[data-testid="iv-mint"]').click()
      const fresh = page.locator('.iv-fresh-row code.iv-code')
      await expect(fresh, 'the minted code is laid out to copy').toHaveCount(1, { timeout: 20_000 })
      code = (await fresh.innerText()).trim()
      ledger('invite_code', { code: code.slice(0, 4) + '…', note: `${PREFIX} code` })
      expect(await valid(code), 'the registry calls it valid').toBe(true)
      return `minted 1 ordinary code (${code.slice(0, 4)}…), valid${open ? ' (registration is open here: the panel says so)' : ''}`
    })

    await steps.run('revoked-it-no-longer-registers-anyone', 'ui:admin', async () => {
      if (!code) return new NotMeasuredHere('no code (the step before)')
      await page.locator(`[data-testid="iv-revoke-${code}"]`).click()
      await confirmDialog(page)
      await expect(page.locator(`[data-testid="iv-revoke-${code}"]`), 'gone from the list').toHaveCount(0, { timeout: 15_000 })
      expect(await valid(code), 'the registry calls it invalid').toBe(false)
      const revoked = code
      code = ''
      return `revoked (${revoked.slice(0, 4)}…): invalid`
    })
  } finally {
    if (code) await api.json('DELETE', `/api/v1/admin/invite-codes/${encodeURIComponent(code)}`, { token: await api.login(admin!.email, admin!.password) })
  }
  await settle(page)
})

/** the card's sections the editor saves (what an edit of one field must leave as it was) */
const SECTIONS = ['display_name', 'description', 'tags', 'operator', 'visual', 'links', 'commitments']

function moved(a: any, b: any, at = ''): string[] {
  // a key that is absent and one that is null say the same (the editor writes nulls for the fields it leaves empty)
  if ((a === undefined || a === null) && (b === undefined || b === null)) return []
  if (JSON.stringify(a) === JSON.stringify(b)) return []
  if (a && b && typeof a === 'object' && typeof b === 'object' && !Array.isArray(a) && !Array.isArray(b)) {
    const keys = new Set([...Object.keys(a), ...Object.keys(b)])
    return [...keys].flatMap((k) => moved(a[k], b[k], at ? `${at}.${k}` : k))
  }
  return [`${at}: ${JSON.stringify(a)?.slice(0, 60)} -> ${JSON.stringify(b)?.slice(0, 60)}`]
}

test('admin_registry_card_field_edited_and_put_back', async ({ page, context, steps, api }) => {
  test.setTimeout(4 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-card-edit', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const adminToken = await api.login(admin!.email, admin!.password)
  await seedSession(context, adminToken)
  const read = async () => (await api.json('GET', '/api/v1/admin/registry-card', { token: adminToken })).body || {}
  const before = await read()
  const snapshot = Object.fromEntries(SECTIONS.map((k) => [k, before[k]]))
  const original = String(before.description || '')
  const marked = `${original} (${PREFIX})`.trim()
  let restoreNeeded = false

  const saveDescription = async (text: string) => {
    expect(await openRoute(page, '/admin/registry-card')).toBe('/admin/registry-card')
    const box = page.locator('#rc-desc-tags-description')
    await expect(box, 'the description field').toBeVisible({ timeout: 20_000 })
    await expect(box, 'the editor read the card').toHaveValue(original === text ? marked : original, { timeout: 15_000 })
    await box.fill(text)
    await page.locator('.rc-btn-save').click()
    await expect(page.locator('.rce-status-success'), 'the editor says it saved').toBeVisible({ timeout: 20_000 })
  }

  try {
    await steps.run('a-description-edited-reaches-the-public-card', 'ui:admin', async () => {
      restoreNeeded = true
      await saveDescription(marked)
      const pub = await api.json('GET', '/.well-known/registry-card.json')
      expect(String(pub.body?.description || ''), 'the public card carries it').toBe(marked)
      return 'saved in the editor; the public card carries the edit'
    })

    await steps.run('put-back-the-whole-card-is-as-it-was', 'ui:admin', async () => {
      await saveDescription(original)
      const pub = await api.json('GET', '/.well-known/registry-card.json')
      expect(String(pub.body?.description || ''), 'the public card is back').toBe(original)
      const after = await read()
      const diff = SECTIONS.flatMap((k) => moved(snapshot[k], after[k], k))
      if (!diff.length) restoreNeeded = false
      expect(diff, 'an edit of the description and back leaves every other field as it was').toEqual([])
      return `put back: the public card's description is the original and every section the editor saves is unchanged`
    })
  } finally {
    if (restoreNeeded) {
      // the description goes back whatever the page did (what a save changed beyond it, a PUT cannot take back: the
      // merge only sets keys; the step above names it)
      const r = await api.json('PUT', '/api/v1/admin/registry-card', { token: adminToken, body: { description: original } })
      if (r.status >= 300) throw new Error(`the card's description could not be put back (${r.status}): ${JSON.stringify(r.body).slice(0, 200)}`)
    }
  }
  await settle(page)
})
