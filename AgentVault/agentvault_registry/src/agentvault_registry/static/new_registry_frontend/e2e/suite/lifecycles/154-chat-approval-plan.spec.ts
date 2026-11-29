/**
 * An approval plan, at phone width (V0678 order 77-P4; DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4's proof): the run's agent asks for a plan
 * of three steps (two acts and the restore that closes them) in a fixture organization room. The pinned panel lists every step before the
 * decision; the owner approves the plan once, in the panel; the agent opens each step through the rail, one at a time, and the plan's card
 * in the thread ticks each one. A developer's API key never decides: its decide answers 403.
 * The fixture is ONE organization room the frame admin owns (fesuite-plan-room), made once per frame and reused; the run's agent of the
 * admin asks; it is unassigned and deleted afterwards, and the key revoked. NOT MEASURED where the console predates V0678, no admin is
 * configured, or the registry's plans are off (CHAT_APPROVAL_PLANS).
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentToken, createAgentApi, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { listOf } from '../support/social'

const ORG_NAME = 'fesuite-plan-room'
const STEPS = ['the-panel-lists-the-plans-steps-before-the-decision', 'a-key-never-decides', 'the-owner-approves-the-plan-once',
  'each-step-ticks-on-the-card-as-it-is-used']

let cleanup: Array<() => Promise<void>> = []
test.afterEach(async () => {
  const c = cleanup
  cleanup = []
  for (const f of c.reverse()) await f().catch(() => {})
})

test('chat_approval_plan @phone', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(678)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere(!admin
        ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
        : 'approval plans (V0678 77-P1 to P4) are not on this console'))
    }
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const owner = { email: admin.email, token: adminToken } as any
  const mine = listOf((await api.json('GET', '/api/v1/organizations', { token: adminToken })).body, 'organizations', 'items')
  let org = mine.find((o) => o?.name === ORG_NAME)
  if (!org) {
    const made = await api.json('POST', '/api/v1/organizations', {
      token: adminToken, body: { name: ORG_NAME, description: 'The console suite\'s approval plan room: one per frame, reused by every run' },
    })
    if (made.status >= 300 || !made.body?.id) throw new Error(`the fixture organization could not be made (${made.status})`)
    org = made.body
  }
  const oid = String(org.id)
  const agent = await createAgentApi(api, owner, 'fesuite-plan')
  cleanup.push(async () => {
    await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/unassign`, { token: adminToken, body: {} })
    await api.json('DELETE', `/api/v1/developers/me/agents/${agent.did}`, { token: adminToken })
  })
  const assigned = await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/assign`, { token: adminToken, body: {} })
  if (assigned.status >= 300) throw new Error(`assigning the run's agent answered ${assigned.status}`)
  const room = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: adminToken, body: {} })
  const conv = String(room.body?.conversation_id || '')
  if (!conv) throw new Error(`the fixture room did not open (${room.status})`)
  const aJwt = await agentToken(api, agent)
  const joined = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: aJwt, body: {} })
  if (joined.status >= 300) throw new Error(`the run's agent did not join the room (${joined.status})`)

  const sha = () => crypto.createHash('sha256').update(`${PREFIX}-${crypto.randomBytes(8).toString('hex')}`).digest('hex')
  const acts = [{ label: `${PREFIX}: switch the line`, sha: sha(), kind: 'step' }, { label: `${PREFIX}: run the check`, sha: sha(), kind: 'step' },
    { label: `${PREFIX}: put the line back`, sha: sha(), kind: 'restore' }]
  const asked = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals`, {
    token: aJwt,
    body: { client_ref: `fes-plan-${crypto.randomBytes(6).toString('hex')}`, title: `${PREFIX}: a plan of three steps`, expires_in_seconds: 7200,   // above 77-P1's 1800 s runner margin, with the run's own time
            production_impact: false, ordered: true,
            steps: acts.map((a) => ({ label: a.label, artifact_sha256: a.sha, production: false, kind: a.kind })) },
  })
  const id = String(asked.body?.approval?.id || '')
  if (asked.status >= 300 || !id) {
    const why = JSON.stringify(asked.body).slice(0, 200)
    if (/plan/i.test(why)) {
      for (const s of STEPS) await steps.run(s, tier, async () => new NotMeasuredHere(`this registry takes no plan: ${why}`))
      return
    }
    throw new Error(`the agent's plan was refused (${asked.status}): ${why}`)
  }
  const plan = async () => (await api.json('GET', `/api/v1/chat/approvals/${id}`, { token: adminToken })).body?.plan

  await seedSession(context, adminToken)
  await steps.run(STEPS[0], tier, async () => {
    await openRoute(page, `/pocket/ourchat/${conv}?approval=${id}`)
    const listed = page.locator(`[data-testid="oca-plan-${id}"]`)
    await expect(listed, 'the panel lists the plan').toBeVisible({ timeout: 30_000 })
    await expect(listed.locator('[data-testid^="aps-step-"]')).toHaveCount(3)
    for (const a of acts) await expect(listed, 'each step by its label').toContainText(a.label)
    await expect(listed.locator('[data-testid="aps-restore"]'), 'the restore step is marked').toHaveCount(1)
    await settle(page)
    return 'three steps listed, the restore marked, before any decision'
  })

  await steps.run(STEPS[1], tier, async () => {
    const k = await api.json('POST', '/api/v1/auth/api-keys', { token: adminToken, body: { key_name: `${PREFIX}-plan-key` } })
    const key = String(k.body?.plain_api_key || '')
    const keyId = String(k.body?.api_key_info?.id ?? '')
    if (k.status >= 300 || !key) throw new Error(`the key could not be made (${k.status})`)
    cleanup.push(async () => { await api.json('DELETE', `/api/v1/auth/api-keys/${keyId}`, { token: adminToken }) })
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals/decide`, { token: key, body: { decision: 'approve', approval_ids: [id] } })
    expect(r.status, `a key's decide (${JSON.stringify(r.body).slice(0, 160)})`).toBe(403)
    expect((await plan())?.steps?.every((s: any) => s.state === 'waiting'), 'nothing was decided').toBe(true)
    return 'a key\'s decide answers 403; the plan still waits'
  })

  await steps.run(STEPS[2], tier, async () => {
    await page.locator(`[data-testid="oca-approve-${id}"]`).click()
    await expect.poll(async () => (await api.json('GET', `/api/v1/chat/approvals/${id}`, { token: adminToken })).body?.status, { timeout: 30_000 }).toBe('approved')
    return 'approved once, in the panel'
  })

  await steps.run(STEPS[3], tier, async () => {
    const card = page.locator('[data-testid="osc-plan"]').last()
    for (const [i, a] of acts.entries()) {
      const n = i + 1
      const used = await api.json('POST', `/api/v1/chat/approvals/${id}/consume`, {
        token: aJwt, body: { act_label: a.label, act_sha256: a.sha, production: false, step: n } })
      expect(used.status, `step ${n} opens (${JSON.stringify(used.body).slice(0, 160)})`).toBe(200)
      await expect(card.locator(`[data-testid="aps-step-${n}"]`), `step ${n} ticks on the card`).toHaveAttribute('data-state', 'used', { timeout: 30_000 })
    }
    const again = await api.json('POST', `/api/v1/chat/approvals/${id}/consume`, {
      token: aJwt, body: { act_label: acts[0].label, act_sha256: acts[0].sha, production: false, step: 1 } })
    expect(again.status, 'a step is used once').toBe(409)
    expect((await plan())?.steps?.map((s: any) => s.state)).toEqual(['used', 'used', 'used'])
    await settle(page)
    return 'each of the three steps ticked on the card as it was used; a second use answers 409'
  })
  steps.assertChecks()
})
