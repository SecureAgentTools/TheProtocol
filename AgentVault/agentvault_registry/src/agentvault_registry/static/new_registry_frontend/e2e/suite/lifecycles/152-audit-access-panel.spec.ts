/**
 * V0672 72-T1 (Guild gwo_6785732676c514f2f80073fa): the audit access panel, driven as the people who meet it (V0671 71-A1/71-A2 panel, 71-A5 reads).
 *
 * An organization owner (here: an account, the scope every member has) gives an auditor read access in Settings > Audit access: a scope, a purpose, an end date.
 * The auditor opens the same tab, sees the grant under "Access you hold" and reads under it; the owner's record shows the read; the owner revokes it and the
 * access ends. The refusals a person can meet are read from the screen and the request log: the form's own (nothing sent), the server's (an auditor who does not
 * exist), the frame-wide scopes an ordinary account is not offered, and the auditor's read after the revoke.
 * NOT MEASURED where the registry does not serve audit grants (AUDIT_GRANTS_MODE off: every route answers 404 and the tab is not drawn), with that said.
 * RED on V0670's console (no panel): the tab never draws and the first step fails.
 */
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX } from '../support/env'
import { developerId } from '../support/social'
import { openRoute } from '../support/ui'
import { routeLocalBuild } from '../support/target'

const TIER = 'ui:developer'
const PANEL = '[data-testid="audit-access-panel"]'

test('audit_access_panel', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(8 * 60_000)
  const owner = await registerDeveloper(api, 'auditowner')
  const auditor = await registerDeveloper(api, 'auditor')
  const auditorId = await developerId(api, auditor)
  const purpose = `${PREFIX}: an audit read of the owner's account`

  const served = await steps.run('the-registry-serves-audit-grants', TIER, async () => {
    const r = await api.json('GET', '/api/v1/audit-grants', { token: owner.token })
    if (r.status === 404) return new NotMeasuredHere('this registry does not serve audit grants (AUDIT_GRANTS_MODE is off: every route answers 404)')
    expect(r.status, 'the audit grants list answers').toBe(200)
    return 'the list answers 200'
  })
  if (served instanceof NotMeasuredHere) return

  // the refusals this lifecycle provokes on purpose
  capture.allow(/POST \/api\/v1\/audit-grants$/, null, 'an auditor who does not exist is refused by the server')
  capture.allow(/GET \/api\/v1\/audit\/[^/]+\/[^/]+$/, null, 'an auditor reading under a grant that was revoked is refused')

  await seedSession(context, owner.token)
  const posts: string[] = []
  page.on('request', (r) => { if (r.method() === 'POST' && /\/api\/v1\/audit-grants$/.test(new URL(r.url()).pathname)) posts.push(r.url()) })

  await steps.check('the-panel-opens-on-the-audit-tab', TIER, async () => {
    await openRoute(page, '/settings?tab=audit')
    await expect(page.locator(PANEL), 'Settings draws the Audit access panel').toBeVisible({ timeout: 20_000 })
    await expect(page.locator(PANEL)).toContainText('Nobody holds read access to your account')
    await expect(page.locator(PANEL)).toContainText('You hold no audit grant')
    return 'the panel is drawn, with both lists empty'
  })

  await steps.check('an-ordinary-account-is-offered-no-frame-wide-scope', TIER, async () => {
    await expect(page.locator(`${PANEL} input[value="developer"]`), 'my account is offered').toBeVisible()
    expect(await page.locator(`${PANEL} input[value="frame_money"]`).count(), 'the frame-wide scopes are an administrator\'s').toBe(0)
    expect(await page.locator(`${PANEL} input[value="frame_compliance"]`).count()).toBe(0)
    await expect(page.locator(`${PANEL} input[value="organization"]`), 'no organization owned: that scope is off').toBeDisabled()
    return 'my account only: no frame scope, no organization scope'
  })

  await steps.check('the-form-refuses-in-the-open-and-sends-nothing', TIER, async () => {
    const before = posts.length
    await page.locator('[data-testid="audit-access-issue"]').click()
    const problems = page.locator('[data-testid="audit-access-problems"]')
    await expect(problems, 'an empty form names what is missing').toBeVisible()
    await expect(problems).toContainText('grantee')
    await expect(problems).toContainText('purpose')
    await page.locator('[data-testid="audit-access-grantee"]').fill(auditorId)
    await page.locator('[data-testid="audit-access-purpose"]').fill(purpose)
    await page.locator('[data-testid="audit-access-days"]').fill('31')
    await page.locator('[data-testid="audit-access-issue"]').click()
    await expect(problems, 'more than 30 days is named').toContainText('days')
    expect(posts.length, 'a refusal in the form sends no request').toBe(before)
    return 'grantee, purpose and days named; no request sent'
  })

  await steps.check('an-auditor-who-does-not-exist-is-refused-by-the-server', TIER, async () => {
    await page.locator('[data-testid="audit-access-days"]').fill('3')
    await page.locator('[data-testid="audit-access-grantee"]').fill(`fesuite-nobody-${Date.now()}`)
    const answered = page.waitForResponse((r) => r.request().method() === 'POST' && /\/api\/v1\/audit-grants$/.test(new URL(r.url()).pathname))
    await page.locator('[data-testid="audit-access-issue"]').click()
    const resp = await answered
    expect(resp.status(), 'the server refuses an unknown auditor').toBeGreaterThanOrEqual(400)
    const msg = page.locator('[data-testid="audit-access-msg"]')
    await expect(msg, 'the refusal is on the screen, as an error').toBeVisible()
    await expect(msg).toHaveClass(/aap-msg--err/)
    expect((await msg.innerText()).trim().length, 'in words').toBeGreaterThan(5)
    return `POST /audit-grants answered ${resp.status()}: ${(await msg.innerText()).trim().slice(0, 100)}`
  })

  let grantId = ''
  await steps.check('the-owner-issues-a-grant-and-it-shows-live', TIER, async () => {
    await page.locator('[data-testid="audit-access-grantee"]').fill(auditorId)
    const answered = page.waitForResponse((r) => r.request().method() === 'POST' && /\/api\/v1\/audit-grants$/.test(new URL(r.url()).pathname))
    await page.locator('[data-testid="audit-access-issue"]').click()
    const resp = await answered
    expect(resp.status(), 'the grant is issued').toBeLessThan(300)
    grantId = String((await resp.json())?.id || '')
    expect(grantId, 'the answer names the grant').not.toBe('')
    await expect(page.locator('[data-testid="audit-access-msg"]')).toContainText('The grant is issued')
    const row = page.locator('[data-testid="audit-access-about"]')
    await expect(row, 'the grant is in "Access to your data"').toHaveCount(1)
    await expect(row).toHaveAttribute('data-state', 'live')
    await expect(row).toContainText(purpose)
    await expect(row).toContainText(`#${auditorId}`)
    await expect(row).toContainText('0 reads')
    const held = await api.json('GET', '/api/v1/audit-grants', { token: owner.token })
    const mine = (held.body?.about_me || []).find((g: any) => g.id === grantId)
    expect(mine?.state, 'the API holds the grant live').toBe('live')
    return `grant ${grantId.slice(0, 8)} live, 0 reads`
  })

  let readName = ''
  const auditorCtx = await context.browser()!.newContext({ locale: 'en' })
  try {
    await routeLocalBuild(auditorCtx)   // a context of its own serves the build under test too
    await seedSession(auditorCtx, auditor.token)
    const ap = await auditorCtx.newPage()

    await steps.check('the-auditor-sees-the-grant-and-reads-under-it', TIER, async () => {
      await openRoute(ap, '/settings?tab=audit')
      const held = ap.locator('[data-testid="audit-access-held"]')
      await expect(held, 'the grant is in "Access you hold"').toHaveCount(1, { timeout: 20_000 })
      await expect(held).toHaveAttribute('data-state', 'live')
      await expect(held).toContainText(purpose)
      const list = await api.json('GET', '/api/v1/audit-grants', { token: auditor.token })
      const g = (list.body?.held || []).find((x: any) => x.id === grantId)
      readName = String(g?.reads_available?.[0]?.name || '')
      expect(readName, 'the grant offers at least one read').not.toBe('')
      const answered = ap.waitForResponse((r) => r.request().method() === 'GET' && new URL(r.url()).pathname.endsWith(`/audit/${grantId}/${readName}`))
      await held.getByRole('button', { name: readName }).click()
      const resp = await answered
      expect(resp.status(), 'the read is served').toBe(200)
      const answer = ap.locator('.aap-answer')
      await expect(answer, 'the answer is drawn under the grant').toBeVisible()
      const text = await answer.innerText()
      expect(text, 'an answer never carries the owner\'s address').not.toContain(owner.email)
      // what a secret looks like in an answer: a secret-named field holding a value, or a value shaped like a key, a hash or a private key. A field NAMED
      // "api_keys" holding an empty list is the record saying there are none, not a key.
      const leaks: string[] = []
      const walk = (v: unknown, path: string): void => {
        if (Array.isArray(v)) { v.forEach((x, i) => walk(x, `${path}[${i}]`)); return }
        if (v && typeof v === 'object') { for (const [k, x] of Object.entries(v as Record<string, unknown>)) walk(x, `${path}.${k}`); return }
        const leaf = path.split('.').pop() || ''
        if (typeof v === 'string' && v && (/(password|secret|hashed|private_key|token)/i.test(leaf) || /avreg_|\bapt_[0-9a-f]{16}|\$2[aby]\$|BEGIN [A-Z ]*PRIVATE KEY/.test(v))) leaks.push(path)
      }
      walk(await resp.json(), 'answer')
      expect(leaks, 'nor a secret, a key or a hash').toEqual([])
      return `read ${readName} served 200`
    })

    await steps.check('the-owners-record-shows-the-read', TIER, async () => {
      await openRoute(page, '/settings?tab=audit')
      const row = page.locator('[data-testid="audit-access-about"]')
      await expect(row).toHaveCount(1, { timeout: 20_000 })
      await expect(row, 'the grant counts the read').toContainText('1 reads')
      await row.getByRole('button', { name: 'The read log' }).click()
      const reads = page.locator('[data-testid="audit-access-reads"]')
      await expect(reads, 'the read log is drawn').toBeVisible()
      await expect(reads).toContainText(readName)
      await expect(reads).toContainText('rows')
      return `the log names ${readName}, with when and how many rows`
    })

    await steps.check('revoke-ends-the-access', TIER, async () => {
      const row = page.locator('[data-testid="audit-access-about"]')
      await row.locator('[data-testid="audit-access-revoke"]').click()
      await expect(page.locator('[data-testid="audit-access-msg"]')).toContainText('Revoked')
      await expect(row, 'the grant reads revoked').toHaveAttribute('data-state', 'revoked')
      expect(await row.locator('[data-testid="audit-access-revoke"]').count(), 'a revoked grant offers no second revoke').toBe(0)
      // the auditor: the page shows it revoked and offers no read
      await openRoute(ap, '/settings?tab=audit')
      const held = ap.locator('[data-testid="audit-access-held"]')
      await expect(held).toHaveAttribute('data-state', 'revoked', { timeout: 20_000 })
      expect(await held.getByRole('button', { name: readName }).count(), 'a revoked grant offers no read').toBe(0)
      // and the server refuses the read a stale page might still send
      const refused = await api.json('GET', `/api/v1/audit/${grantId}/${readName}`, { token: auditor.token })
      expect(refused.status, 'the read after the revoke is refused').toBeGreaterThanOrEqual(400)
      return `the revoke is on both screens; a read after it answered ${refused.status}`
    })
  } finally {
    await auditorCtx.close().catch(() => {})
  }

  steps.assertChecks()
})
