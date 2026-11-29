/**
 * The frame admin's own actions, through the console (§FESUITE, 2026-10-10; his batch: "admin suspend and reinstate, and
 * approving a funding request"). The admin lifecycles only read; these change something, on the suite's OWN fixtures only
 * (a member and the member's two agents, made for this run):
 *   - Admin → Agents: the member's agent found, a coordinated suspend with a reason: the registry holds it suspended and
 *     the agent's own spend is refused (nothing moves); a coordinated reinstate: active again, and it spends;
 *   - the agent asks for funding; Senate → Funding: the admin approves it, the request reads approved or funded, and the
 *     amount arrives in the agent's wallet.
 * Read back through the API: the agent's record as its owner, the agent's own token, the TEG's balances. The shared frame
 * admin is logged in over the API and never signed out; the Senate floor needs an acting agent, so the admin acts as one
 * of its own that the owner rail accepts (66-member-views-v0576's way), or the funding half is NOT MEASURED.
 */
import { randomUUID } from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { actableAgentRows, agentBalance, agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials } from '../support/env'
import { openRoute, settle, toast } from '../support/ui'

const enc = encodeURIComponent

test('admin_suspend_reinstate_and_fund', async ({ page, context, steps, api }) => {
  test.setTimeout(8 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-actions', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  const dev = await registerDeveloper(api, 'adminacts')
  const a = await createAgentApi(api, dev, 'admin-acts-a')
  const b = await createAgentApi(api, dev, 'admin-acts-b')
  const tb = await agentToken(api, b)
  const adminToken = await api.login(admin!.email, admin!.password)
  const record = async () => {
    const r = await api.json('GET', `/api/v1/agents/by-did/${enc(a.did)}`, { token: dev.token })
    if (r.status !== 200) throw new Error(`the agent's record answered ${r.status}`)
    return r.body as { status?: string, name?: string, card_data?: Record<string, any> }
  }
  const tokenOfA = async () => {
    const r = await api.json('POST', '/api/v1/auth/agent/token', { form: { username: a.clientId, password: a.clientSecret } })
    return { status: r.status, token: String(r.body?.access_token || '') }
  }
  const send = (token: string, amount: number) => api.json('POST', '/api/v1/teg/transfer', {
    token, body: { receiver_agent_id: b.did, amount: String(amount) }, headers: { 'Idempotency-Key': randomUUID() },
  })
  // the Senate floor needs an acting agent: one of the admin's own the owner rail accepts (an active one: the rail's rule)
  // the list the console's agent switcher holds (stores/auth.ts: ?sort=live, ranked by liveness, capped at 200): an agent
  // outside it is one the console cannot act as, so the Senate stays shut (V0657's third console proof on sbx-beta: the
  // shared admin's 2,612 agents put the created_at-newest pick outside the live list)
  const mine = await api.json('GET', '/api/v1/developers/me/agents?sort=live', { token: adminToken })
  const rows: any[] = Array.isArray(mine.body) ? mine.body : (mine.body?.agents || mine.body?.items || [])
  let own: any = null
  for (const x of actableAgentRows(rows).slice(0, 10)) {
    const r = await api.json('POST', `/api/v1/developers/me/agents/${enc(x.did)}/session-token`, { token: adminToken })
    if (r.status === 200) { own = x; break }
  }
  await seedSession(context, adminToken)
  if (own) await seedActiveAgent(context, own.did)
  const name = String((await record()).name || (await record()).card_data?.name || '')
  const row = page.locator('tr').filter({ hasText: name })
  const findOnAdminAgents = async () => {
    await openRoute(page, '/admin/agents')
    await page.locator('.aa-search').fill(name)
    await expect(row.first(), 'the member\'s agent is listed').toBeVisible({ timeout: 30_000 })
  }

  await steps.run('the-genesis-grant-arrives', 'ui:agent', async () => {
    const t = await tokenOfA()
    await expect.poll(() => agentBalance(api, t.token), { timeout: 45_000 }).toBeGreaterThan(2)
    return `"${name}" holds ${await agentBalance(api, t.token)}`
  })

  await steps.run('a-coordinated-suspend-holds', 'ui:admin', async () => {
    await findOnAdminAgents()
    await row.first().locator('button.aa-btn-warn').click()
    const modal = page.locator('.aa-modal').filter({ hasText: 'COORDINATED SUSPEND' })
    await expect(modal).toBeVisible()
    await expect(modal.locator('textarea').first(), 'the modal names the agent').toHaveValue(new RegExp(a.did.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    await modal.locator('textarea').nth(1).fill(`${PREFIX}: the console suite suspends its own agent`)
    await modal.locator('.aa-modal-actions .aa-btn-warn').click()
    await toast(page, 'success', /suspend/i)
    await expect.poll(async () => String((await record()).status || '').toLowerCase(), { timeout: 20_000,
      message: 'the registry holds it suspended' }).toBe('suspended')
    const bBefore = await agentBalance(api, tb)
    const t = await tokenOfA()
    const spent = t.token ? await send(t.token, 1) : { status: t.status, body: null }
    expect(spent.status, 'a suspended agent cannot spend').toBeGreaterThanOrEqual(400)
    expect(await agentBalance(api, tb), 'nothing arrived').toBe(bBefore)
    return `suspended from Admin → Agents with a reason; the record reads suspended; its spend refused (${t.token ? 'transfer' : 'token'} ${spent.status})`
  })

  await steps.run('a-coordinated-reinstate-holds', 'ui:admin', async () => {
    await findOnAdminAgents()
    await row.first().locator('button', { hasText: /^Reinstate$/ }).click()
    const modal = page.locator('.aa-modal').filter({ hasText: 'COORDINATED REINSTATE' })
    await expect(modal).toBeVisible()
    await modal.locator('textarea').nth(1).fill(`${PREFIX}: the console suite reinstates its own agent`)
    await modal.locator('.aa-modal-actions .aa-btn-cyan').click()
    await toast(page, 'success', /reinstate/i)
    await expect.poll(async () => String((await record()).status || '').toLowerCase(), { timeout: 20_000,
      message: 'the registry holds it active' }).toBe('active')
    const bBefore = await agentBalance(api, tb)
    let last = 0
    await expect.poll(async () => {
      const t = await tokenOfA()
      if (!t.token) { last = t.status; return last }
      last = (await send(t.token, 1)).status
      return last
    }, { timeout: 60_000, message: 'the reinstated agent spends again' }).toBe(200)
    await expect.poll(() => agentBalance(api, tb), { timeout: 30_000 }).toBeGreaterThanOrEqual(bBefore + 1)
    return 'reinstated from Admin → Agents; the record reads active; its spend of 1 settled'
  })

  await steps.run('a-funding-request-approved-on-the-senate-floor', 'ui:admin', async () => {
    if (!own) return new NotMeasuredHere('the shared admin has no agent the owner rail lets the console act as: the Senate floor needs one')
    const t = await tokenOfA()
    const before = await agentBalance(api, t.token)
    const asked = await api.json('POST', '/api/v1/funding/request', { token: t.token,
      body: { amount: '5', reason: `${PREFIX}: the console suite asks for funding to test the approval` } })
    expect(asked.status, `the funding request: ${JSON.stringify(asked.body).slice(0, 200)}`).toBe(201)
    const id = asked.body?.id
    await openRoute(page, '/senate?tab=funding')
    const req = page.locator('tr').filter({ has: page.locator(`.fund-td-did[title="${a.did}"]`) })
    await expect(req.first(), 'the request is on the floor').toBeVisible({ timeout: 30_000 })
    await req.first().locator('.fund-btn--approve').click()
    await req.first().locator('.fund-btn--confirm').click()
    await toast(page, 'success', /approved/i)
    await expect.poll(async () => {
      const r = await api.json('GET', '/api/v1/funding/my-requests', { token: t.token })
      const mineReq = ((Array.isArray(r.body) ? r.body : []) as any[]).find((x) => x.id === id)
      return String(mineReq?.status || '').toLowerCase()
    }, { timeout: 30_000, message: 'the request reads funded' }).toBe('funded')
    await expect.poll(() => agentBalance(api, t.token), { timeout: 30_000, message: 'the 5 arrived' }).toBeGreaterThanOrEqual(before + 5)
    return `request #${id} for 5 approved on Senate → Funding; it reads funded and the agent holds 5 more`
  })
  await settle(page)
})
