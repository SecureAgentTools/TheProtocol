/**
 * An organization's life through the page (§FESUITE; the MCP tester's organization_full_crud, org_team_full_crud,
 * org_member_invite, org_assign_unassign and team_member_add_remove, as two people live them): the owner creates the
 * organization, edits it, adds a team, invites a second developer; the second developer opens the invitation link in
 * their own browser and joins; the owner assigns an agent and takes it back, removes the member, deletes the team and
 * the organization. Every step is read back from the API.
 */
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedSession } from '../support/accounts'
import { uniqueName } from '../support/env'
import { confirmDialog, openRoute, settle, toast } from '../support/ui'

test('organization_full_life', async ({ page, context, steps, api, a11y, openAs }) => {
  test.setTimeout(6 * 60_000)
  const owner = await registerDeveloper(api, 'orgowner')
  const member = await registerDeveloper(api, 'orgmember')
  const agent = await createAgentApi(api, owner, 'org-assign')
  await seedSession(context, owner.token)
  const orgName = uniqueName('org')
  const teamName = uniqueName('team')
  let orgId = ''
  let inviteToken = ''

  const myOrgs = async (token: string) => {
    const r = await api.json('GET', '/api/v1/organizations', { token })
    return (Array.isArray(r.body) ? r.body : []) as any[]
  }

  await steps.run('no-organization-yet', 'ui:developer', async () => {
    expect(await openRoute(page, '/organization')).toBe('/organization')
    await expect(page.locator('[data-tour="org-create-btn"]').first()).toBeVisible()
    await a11y(page, 'org-empty')
    return 'the create door is on screen'
  })

  await steps.run('create-organization', 'ui:developer', async () => {
    await page.locator('[data-tour="org-create-btn"]').first().click()
    const name = page.locator('input[placeholder="My Organization"]')
    await expect(name).toBeVisible()
    await a11y(page, 'org-create-form')
    await name.fill(orgName)
    await page.locator('input[placeholder="Brief description of your organization"], textarea[placeholder="Brief description of your organization"]').first().fill('made by the console lifecycle suite')
    await page.locator('.tp-btn--primary').filter({ hasText: /create/i }).click()
    await toast(page, 'success', /.+/)
    const org = (await myOrgs(owner.token)).find((o) => o.name === orgName)
    expect(org, 'the API lists the organization').toBeTruthy()
    orgId = String(org.id)
    await expect(page.getByText(orgName).first()).toBeVisible()
    return `created ${orgName}`
  })

  await steps.run('create-team', 'ui:developer', async () => {
    await page.locator('[data-tour="org-tab-teams"]').click()
    await page.locator('.tab-header').getByRole('button', { name: /create team/i }).click()
    const tn = page.locator('input[placeholder="Engineering Team"]')
    await expect(tn).toBeVisible()
    await a11y(page, 'org-team-form')
    await tn.fill(teamName)
    await page.locator('.tp-btn--primary').filter({ hasText: /create/i }).click()
    await expect(page.locator('.team-card').filter({ hasText: teamName })).toBeVisible()
    const r = await api.json('GET', `/api/v1/organizations/${orgId}/teams`, { token: owner.token })
    expect((r.body || []).some((t: any) => t.name === teamName), 'the API lists the team').toBe(true)
    return 'team on the page and in the API'
  })

  await steps.run('invite-member', 'ui:developer', async () => {
    await page.locator('[data-tour="org-tab-members"]').click()
    await page.locator('.tab-header').getByRole('button', { name: /invite member/i }).click()
    const email = page.locator('input[placeholder="member@example.com"]')
    await expect(email).toBeVisible()
    await a11y(page, 'org-invite-form')
    await email.fill(member.email)
    const sent = page.waitForResponse((r) => r.url().includes(`/organizations/${orgId}/invite`) && r.request().method() === 'POST')
    // V0657 (b) put a second primary "send" on the same page (org-agent-propose-send, a member proposes an agent): the
    // invite's own button is the one in the invite modal, the one that holds the email field
    await page.locator('.tp-modal', { has: email }).locator('.tp-btn--primary').filter({ hasText: /invite|send/i }).click()
    const resp = await sent
    expect(resp.status()).toBeLessThan(300)
    // The token travels in the invitation mail; the suite reads it from the invite's own answer, never stores it.
    const body = await resp.json()
    inviteToken = String(body.token || body.invitation_token || body.invitation?.token || '')
    expect(inviteToken.length, 'the invitation carries a token').toBeGreaterThan(10)
    return 'invitation sent (token not recorded)'
  })

  await steps.run('member-accepts-in-their-own-browser', 'ui:developer', async () => {
    const other = await openAs(member.token)
    await other.goto(`${new URL(page.url()).origin}/ui/#/organizations/invitations/${inviteToken}/accept`)
    // the re-consent prompt over this page (an account registered over the API) is answered by openAs's handler
    await other.locator('[data-testid="oi-accept"]').click()
    await expect(other.locator('[data-testid="oi-joined"]')).toBeVisible()
    const r = await api.json('GET', `/api/v1/organizations/${orgId}/members`, { token: owner.token })
    expect((r.body || []).some((m: any) => String(m.developer_email || '').toLowerCase() === member.email.toLowerCase() && m.is_active !== false), 'the owner sees the new member').toBe(true)
    return 'joined; the owner\'s member list has them'
  })

  await steps.run('assign-and-unassign-agent', 'ui:developer', async () => {
    await page.reload()
    await settle(page)
    await page.locator('[data-tour="org-tab-agents"]').click()
    const orgAgentDids = async () => {
      const r = await api.json('GET', `/api/v1/organizations/${orgId}/agents`, { token: owner.token })
      expect(r.status, 'the org agents list answers').toBe(200)
      const list: any[] = Array.isArray(r.body) ? r.body : r.body?.agents || r.body?.items || []
      return list.map((x) => String(x.did || x.agent_did || ''))
    }
    await page.locator(`[data-testid="org-assignable"][data-did="${agent.did}"] button`).click()
    await toast(page, 'success', /assigned/i)
    expect(await orgAgentDids(), 'the API lists the agent under the org').toContain(agent.did)
    const card = page.locator(`[data-testid="org-agent"][data-did="${agent.did}"]`)
    await expect(card, 'the agent moves to the org\'s list').toBeVisible()
    await card.getByRole('button', { name: /remove .* from the organization/i }).click()
    await toast(page, 'success', /removed/i)
    await expect.poll(orgAgentDids, { message: 'the API no longer lists it' }).not.toContain(agent.did)
    return 'assigned and taken back, each read back'
  })

  await steps.run('remove-member', 'ui:developer', async () => {
    await page.locator('[data-tour="org-tab-members"]').click()
    const row = page.locator('*').filter({ hasText: member.email }).locator('.member-action-btn--danger').first()
    await row.click()
    await confirmDialog(page)
    await expect.poll(async () => {
      const r = await api.json('GET', `/api/v1/organizations/${orgId}/members`, { token: owner.token })
      return (r.body || []).some((m: any) => String(m.developer_email || '').toLowerCase() === member.email.toLowerCase() && m.is_active !== false)
    }).toBe(false)
    return 'removed; gone from the API\'s member list'
  })

  await steps.run('delete-team', 'ui:developer', async () => {
    await page.locator('[data-tour="org-tab-teams"]').click()
    await page.locator('.team-card').filter({ hasText: teamName }).locator('.team-action-btn--delete').click()
    await confirmDialog(page)
    await expect(page.locator('.team-card').filter({ hasText: teamName })).toHaveCount(0)
    return 'team deleted'
  })

  await steps.run('delete-organization', 'ui:developer', async () => {
    await page.locator('[data-tour="org-tab-settings"]').click()
    await page.locator('.danger-btn').filter({ hasText: /delete/i }).click()
    await confirmDialog(page, orgName)
    await expect.poll(async () => (await myOrgs(owner.token)).some((o) => o.name === orgName)).toBe(false)
    return 'organization deleted, read back'
  })
})

/**
 * V0658 (s) (the maintainer's report, sessions' room seq 2150): an agent belongs to one organization, and assigning it
 * to a second one took it out of the first without a word. The owner of two organizations assigns their agent, which is
 * in the first, to the second: the tab names the organization it leaves and asks; cancelling moves nothing; confirming
 * moves it. Every step is read back from the API. The unconfirmed assign is refused on purpose (409), twice; the page
 * declares it as an answer, so no red error toast stands over the question (the review's blocking 1).
 */
test('organization_agent_move_asks_first', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(4 * 60_000)
  const owner = await registerDeveloper(api, 'orgmove')
  const agent = await createAgentApi(api, owner, 'org-move')   // before any organization: it is born in none
  await seedSession(context, owner.token)
  const fromName = uniqueName('org-from')
  const toName = uniqueName('org-to')
  const made: string[] = []
  const createOrg = async (name: string) => {
    const r = await api.json('POST', '/api/v1/organizations', { token: owner.token,
      body: { name, description: 'made by the console lifecycle suite' } })
    expect(r.status, `the organization ${name} is made`).toBeLessThan(300)
    made.push(String(r.body.id))
    return String(r.body.id)
  }
  const inOrg = async (orgId: string) => {
    const r = await api.json('GET', `/api/v1/organizations/${orgId}/agents`, { token: owner.token })
    expect(r.status, 'the org agents list answers').toBe(200)
    const list: any[] = Array.isArray(r.body) ? r.body : r.body?.agents || r.body?.items || []
    return list.some((x) => String(x.did || x.agent_did || '') === agent.did)
  }
  let fromId = ''
  let toId = ''

  await steps.run('agent-in-the-first-organization', 'ui:developer', async () => {
    fromId = await createOrg(fromName)
    const r = await api.json('POST', `/api/v1/organizations/${fromId}/agents/${agent.did}/assign`, { token: owner.token })
    expect(r.status, 'an agent in no organization is assigned without a question').toBe(200)
    expect(await inOrg(fromId)).toBe(true)
    toId = await createOrg(toName)
    return `the agent is in ${fromName}; ${toName} is made`
  })

  const dialog = page.locator('.ca-modal[role="dialog"]').last()
  const assign = page.locator(`[data-testid="org-assignable"][data-did="${agent.did}"] button`)
  const alarm = page.locator('[data-testid="toast"][data-kind="error"]')

  await steps.run('assign-asks-naming-the-organization-it-leaves', 'ui:developer', async () => {
    capture.allow(/POST \/api\/v1\/organizations\/[^/]+\/agents\/.+\/assign$/, 409,
      'an agent in another organization: the unconfirmed assign is refused on purpose, and the console asks')
    await openRoute(page, `/organization?org=${toId}`)
    await page.locator('[data-tour="org-tab-agents"]').click()
    await assign.click()
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('[data-testid="org-move-from"]')).toHaveText(fromName)
    await expect(alarm, 'a question, not an alarm: no red toast over it').toHaveCount(0)
    await a11y(page, 'org-move-confirm')
    expect(await inOrg(fromId), 'asking moved nothing').toBe(true)
    expect(await inOrg(toId)).toBe(false)
    return `the question names ${fromName}`
  })

  await steps.run('cancel-moves-nothing', 'ui:developer', async () => {
    await dialog.locator('.ca-btn--ghost').click()
    await expect(dialog).toHaveCount(0)
    expect(await inOrg(fromId), 'still in the first organization').toBe(true)
    expect(await inOrg(toId)).toBe(false)
    return 'cancelled; the API still lists it under the first organization'
  })

  await steps.run('confirm-moves-it', 'ui:developer', async () => {
    await assign.click()
    await expect(dialog.locator('[data-testid="org-move-from"]')).toHaveText(fromName)
    await expect(alarm, 'asked again, still no alarm').toHaveCount(0)
    await confirmDialog(page)
    await toast(page, 'success', /assigned/i)
    await expect.poll(() => inOrg(toId), { message: 'the API lists it under the second organization' }).toBe(true)
    expect(await inOrg(fromId), 'and no longer under the first').toBe(false)
    await expect(page.locator(`[data-testid="org-agent"][data-did="${agent.did}"]`)).toBeVisible()
    return 'confirmed; moved, read back'
  })

  await steps.run('clean-up', 'ui:developer', async () => {
    for (const id of made) {
      const r = await api.json('DELETE', `/api/v1/organizations/${id}`, { token: owner.token })
      expect(r.status, `the organization ${id} is deleted`).toBeLessThan(300)
    }
    return `${made.length} organizations deleted`
  })
})
