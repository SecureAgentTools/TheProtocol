/**
 * The organization dashboard, past what 05 covers (§FESUITE, agentvault2-5b, 2026-10-15; his list of views for deep
 * tests, through agentvault2-61). An owner, a member who joined by invitation, a team and an assigned agent, set up over
 * the API; everything is the run's own and goes at the end.
 *   - The tab counts are the registry's (teams, members, agents).
 *   - A role change through its door reaches the registry (member -> admin) and goes back.
 *   - A member's procurement cap set in the members table is the organization's setting; emptied, the override is gone.
 *   - The settings form saves the name, the description and the website (read back), and puts them back (an emptied
 *     field is cleared); the registry refuses a website that is not http(s), and whatever it holds, the console never
 *     makes a javascript: website a link (the header's website link ran in the console's origin).
 *   - Every tab reads (no read-failed notice) as the owner sees it.
 *   - On a phone: the page fits, and every tab comes free for a finger.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { createAgentApi, ledger, registerDeveloper, seedSession, type Developer } from '../support/accounts'
import { PREFIX, uniqueName } from '../support/env'
import { closeNotices, openRoute, settle } from '../support/ui'
import { sideScroll } from '../support/pages'
import { expectReachable } from '../support/hygiene'
import type { Api } from '../support/fixtures'

const TABS = ['teams', 'members', 'agents', 'room', 'cicd', 'treasury', 'governance', 'settings']
const READ_FAILED = '[data-testid="read-failed"]:visible, [data-read-failed]:visible, [data-testid$="-failed"]:visible'

async function makeOrg(api: Api, owner: Developer, member: Developer) {
  const name = uniqueName('deeporg')
  const made = await api.json('POST', '/api/v1/organizations', { token: owner.token, body: { name, description: 'made by the console lifecycle suite' } })
  if (made.status >= 300) throw new Error(`the organization (${made.status}): ${JSON.stringify(made.body).slice(0, 160)}`)
  const orgId = String(made.body?.id || '')
  ledger('organization', { name, id: orgId, owner: owner.email })
  const inv = await api.json('POST', `/api/v1/organizations/${orgId}/invite`, { token: owner.token, body: { email: member.email, role: 'member' } })
  if (inv.status >= 300) throw new Error(`the invitation (${inv.status}): ${JSON.stringify(inv.body).slice(0, 160)}`)
  const inviteToken = String(inv.body?.token || inv.body?.invitation_token || inv.body?.invitation?.token || '')
  const acc = await api.json('POST', `/api/v1/organizations/invitations/${inviteToken}/accept`, { token: member.token })
  if (acc.status >= 300) throw new Error(`the acceptance (${acc.status}): ${JSON.stringify(acc.body).slice(0, 160)}`)
  const team = await api.json('POST', `/api/v1/organizations/${orgId}/teams`, { token: owner.token, body: { name: uniqueName('deepteam'), description: 'the suite\'s team' } })
  if (team.status >= 300) throw new Error(`the team (${team.status}): ${JSON.stringify(team.body).slice(0, 160)}`)
  const agent = await createAgentApi(api, owner, 'org-deep')
  const asg = await api.json('POST', `/api/v1/organizations/${orgId}/agents/${encodeURIComponent(agent.did)}/assign`, { token: owner.token })
  if (asg.status >= 300) throw new Error(`the assignment (${asg.status}): ${JSON.stringify(asg.body).slice(0, 160)}`)
  return { orgId, name, agentDid: agent.did }
}

const tabButton = (page: Page, id: string) => page.locator(`[data-tour="org-tab-${id}"]`)
const tabCount = async (page: Page, id: string) => {
  const m = (await tabButton(page, id).innerText()).match(/(\d+)\s*$/)
  return m ? Number(m[1]) : null
}

test('organization_dashboard_deep', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(8 * 60_000)
  const owner = await registerDeveloper(api, 'orgdeepowner')
  const member = await registerDeveloper(api, 'orgdeepmember')
  const { orgId, name, agentDid } = await makeOrg(api, owner, member)
  await seedSession(context, owner.token)
  const get = async (path: string) => (await api.json('GET', `/api/v1/organizations/${orgId}${path}`, { token: owner.token })).body
  const members = async () => ((await get('/members')) || []) as any[]
  const memberRow = page.locator('tr').filter({ hasText: member.email })
  const memberId = String((await members()).find((m) => String(m.developer_email).toLowerCase() === member.email.toLowerCase())?.developer_id || '')
  let saved: Record<string, any> | null = null

  try {
    await steps.run('the-tab-counts-are-the-registrys', 'ui:developer', async () => {
      expect(await openRoute(page, '/organization')).toBe('/organization')
      // the page's heading (the organization picker's <option> carries the name too, and is never visible)
      await expect(page.getByRole('heading', { name, level: 1 }), 'the organization').toBeVisible({ timeout: 20_000 })
      const teams = ((await get('/teams')) || []) as any[]
      const mem = await members()
      const ag = await get('/agents')
      const agents = (Array.isArray(ag) ? ag : ag?.agents || ag?.items || []) as any[]
      await expect.poll(() => tabCount(page, 'teams'), { timeout: 15_000, message: 'the teams count' }).toBe(teams.length)
      await expect.poll(() => tabCount(page, 'members'), { timeout: 15_000, message: 'the members count' }).toBe(mem.filter((m) => m.is_active !== false).length)
      await expect.poll(() => tabCount(page, 'agents'), { timeout: 15_000, message: 'the agents count' }).toBe(agents.length)
      await a11y(page, 'org-dashboard')
      return `teams ${teams.length}, members ${mem.length}, agents ${agents.length} (${agentDid.slice(-8)})`
    })

    await steps.run('a-role-change-reaches-the-registry-and-goes-back', 'ui:developer', async () => {
      if (!memberId) return new NotMeasuredHere('the member is not in the registry\'s list')
      await tabButton(page, 'members').click()
      await expect(memberRow, 'the member\'s row').toHaveCount(1, { timeout: 15_000 })
      const change = async (to: 'ADMIN' | 'MEMBER') => {
        await memberRow.locator('button').filter({ hasText: /change role/i }).click()
        const modal = page.locator('.tp-overlay[role="dialog"]')
        await expect(modal, 'the role door').toBeVisible()
        // by the role's own name ("ADMIN" describes itself as managing "members")
        await modal.locator('label.tp-role-item').filter({ has: page.locator('.tp-role-name', { hasText: new RegExp(`^${to}$`) }) }).click()
        await modal.locator('.tp-btn--primary').click()
        await expect(modal, 'it closes').toHaveCount(0, { timeout: 15_000 })
        await expect.poll(async () => String((await members()).find((m) => String(m.developer_id) === memberId)?.role || ''),
          { timeout: 15_000, message: `the registry holds ${to}` }).toBe(to.toLowerCase())
        await expect(memberRow.locator('.role-badge'), `the row reads ${to}`).toHaveText(to, { timeout: 15_000 })
      }
      await change('ADMIN')
      await change('MEMBER')
      return 'member -> admin -> member, each read back'
    })

    await steps.run('a-procurement-cap-is-the-organizations-setting', 'ui:developer', async () => {
      if (!memberId) return new NotMeasuredHere('the member is not in the registry\'s list')
      const cell = memberRow.locator('[data-testid="member-procurement"]')
      const edit = cell.locator('[data-testid="proc-edit"]')
      if (!await edit.count()) return new NotMeasuredHere('the owner is offered no procurement editor here')
      // the organization's own settings route (the organization read carries no settings)
      const capOf = async () => ((await get('/settings'))?.settings?.procurement_limits || {})[memberId]
      await edit.click()
      await cell.locator('[data-testid="proc-input"]').fill('25')
      await cell.locator('[data-testid="proc-save"]').click()
      await expect.poll(async () => String(await capOf() ?? ''), { timeout: 15_000, message: 'the registry holds the cap' }).toBe('25')
      await expect(cell, 'the row shows it').toContainText('25')
      await cell.locator('[data-testid="proc-edit"]').click()
      await cell.locator('[data-testid="proc-input"]').fill('')
      await cell.locator('[data-testid="proc-save"]').click()
      await expect.poll(async () => await capOf() ?? null, { timeout: 15_000, message: 'emptied, the override is gone' }).toBeNull()
      return 'cap 25 set for the member, read back, then removed'
    })

    await steps.run('the-settings-save-and-go-back', 'ui:developer', async () => {
      const before = (await get('')) || {}
      saved = { name: before.name, description: before.description ?? '', website: before.website ?? '' }
      await tabButton(page, 'settings').click()
      const body = page.locator('.tab-body').filter({ has: page.locator('.settings-section-title') })
      const nameBox = body.locator('input.form-input[type="text"]').first()
      const descBox = body.locator('textarea.form-input').first()
      const webBox = body.locator('input.form-input[type="url"]').first()
      await expect(nameBox, 'the form read the organization').toHaveValue(String(before.name), { timeout: 15_000 })
      const save = body.locator('button').filter({ hasText: /save/i }).first()
      const next = { name: `${before.name} ${PREFIX.slice(-4)}`, description: `${PREFIX} description`, website: 'https://example.org/fesuite' }
      await nameBox.fill(next.name)
      await descBox.fill(next.description)
      await webBox.fill(next.website)
      await save.click()
      await expect.poll(async () => { const o = await get(''); return { name: o?.name, description: o?.description, website: o?.website } },
        { timeout: 15_000, message: 'the registry holds the edit' }).toEqual(next)
      await nameBox.fill(saved.name)
      await descBox.fill(saved.description)
      await webBox.fill(saved.website)
      await save.click()
      await expect.poll(async () => { const o = await get(''); return { name: o?.name, description: o?.description ?? '', website: o?.website ?? '' } },
        { timeout: 15_000, message: 'and holds it as it was' }).toEqual(saved)
      saved = null
      return 'name, description and website saved and read back, then put back'
    })

    await steps.check('the-registry-refuses-a-website-that-is-not-http', 'ui:developer', async () => {
      // the refusal this step asks for: since V0617 (AgentVault fix/web-address-scheme) the registry answers 422 to a
      // website that is not http(s); on an older registry it is stored, this step is red, and the allowance goes unused
      capture.allow(/^PUT \/api\/v1\/organizations\/[^/]+$/, 422, 'the website refusal this step asks for (a javascript: website)')
      // ... and the console's own log of it (organizationService.updateOrganization logs every failure it rethrows)
      capture.allowConsole(/^Update organization error: AxiosError: Request failed with status code 422\b/,
        "the console's own log of the website refusal this step asks for")
      // ... and the view's own (V0691: the store has raised the one notice, the view only logs what it caught)
      capture.allowConsole(/^Failed to save organization settings: AxiosError: Request failed with status code 422\b/,
        "the view's own log of the website refusal this step asks for")
      const body = page.locator('.tab-body').filter({ has: page.locator('.settings-section-title') })
      const webBox = body.locator('input.form-input[type="url"]').first()
      const before = String((await get(''))?.website ?? '')
      await webBox.fill('javascript:alert(1)')
      await body.locator('button').filter({ hasText: /save/i }).first().click()
      await page.waitForTimeout(2_000)
      const after = String((await get(''))?.website ?? '')
      if (after !== before) saved = { website: before }
      expect(after, 'the registry kept the website it had').toBe(before)
      await webBox.fill(before)
      await closeNotices(page)   // the refusal's own notices stay (V0691) and lie over the tab row the next steps press
      return 'refused: the website is unchanged'
    })

    await steps.check('a-javascript-website-is-never-a-link', 'ui:developer', async () => {
      const before = String((await get(''))?.website ?? '')
      const put = await api.json('PUT', `/api/v1/organizations/${orgId}`, { token: owner.token, body: { website: 'javascript:alert(document.domain)' } })
      const held = String((await get(''))?.website ?? '')
      if (put.status >= 300 || !held.startsWith('javascript:')) return new NotMeasuredHere(`the registry refused it (${put.status}): nothing to render`)
      saved = { website: before }
      await page.reload({ waitUntil: 'domcontentloaded' })
      await expect(page.getByRole('heading', { name, level: 1 }), 'the organization').toBeVisible({ timeout: 20_000 })
      const hrefs = await page.locator('a.identity-website').evaluateAll((els) => els.map((e) => e.getAttribute('href') || ''))
      expect(hrefs.filter((h) => /^\s*javascript:/i.test(h)), 'no link in the header runs script').toEqual([])
      await api.json('PUT', `/api/v1/organizations/${orgId}`, { token: owner.token, body: { website: before } })
      saved = null
      return `the registry holds a javascript: website; the header renders ${hrefs.length ? 'it as text, with no such link' : 'no link'}`
    })

    await steps.run('every-tab-reads', 'ui:developer', async () => {
      const read: string[] = []
      for (const id of TABS) {
        const b = tabButton(page, id)
        if (!await b.count()) continue
        await b.click()
        await settle(page)
        await expect(page.locator(READ_FAILED), `the ${id} tab read`).toHaveCount(0)
        read.push(id)
      }
      await a11y(page, 'org-dashboard-tabs')
      return `read: ${read.join(', ')}`
    })
  } finally {
    if (saved) await api.json('PUT', `/api/v1/organizations/${orgId}`, { token: owner.token, body: saved })
    await api.json('POST', `/api/v1/organizations/${orgId}/agents/${encodeURIComponent(agentDid)}/unassign`, { token: owner.token })
    await api.json('DELETE', `/api/v1/organizations/${orgId}`, { token: owner.token })
  }
  steps.assertChecks()
})

test('organization_dashboard_on_a_phone @phone-only', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(4 * 60_000)
  const owner = await registerDeveloper(api, 'orgphoneowner')
  const member = await registerDeveloper(api, 'orgphonemember')
  const { orgId, name, agentDid } = await makeOrg(api, owner, member)
  await seedSession(context, owner.token)
  try {
    await steps.run('the-dashboard-fits-a-phone', 'ui:developer', async () => {
      expect(await openRoute(page, '/organization')).toBe('/organization')
      await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible({ timeout: 20_000 })
      expect(await sideScroll(page), 'nothing wider than the screen (the tab bar scrolls inside itself)').toBeLessThanOrEqual(1)
      const reached: string[] = []
      for (const id of TABS) {
        const b = tabButton(page, id)
        if (!await b.count()) continue
        await b.scrollIntoViewIfNeeded()
        await expectReachable(page, b, `the ${id} tab`)
        reached.push(id)
      }
      await a11y(page, 'org-dashboard')
      return `fits; reachable: ${reached.join(', ')}`
    })
  } finally {
    await api.json('POST', `/api/v1/organizations/${orgId}/agents/${encodeURIComponent(agentDid)}/unassign`, { token: owner.token })
    await api.json('DELETE', `/api/v1/organizations/${orgId}`, { token: owner.token })
  }
})
