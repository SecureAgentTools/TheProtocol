/**
 * A request decided on another device leaves the panel, and a late press says when (§FESUITE V0652, order (y)
 * gwo_6f197b1815662c025e8a8eb0; his report in the sessions' room, seq 477: he approved on the desktop, then his phone still
 * offered Approve on the same request; the server was right, the phone's panel never read the room again). On the
 * desktop and on the phone (@phone), the run's request in a fixture room, the page's socket pushes held by the browser's
 * routing (so only the page's own reads can show a decision), the decision made through the API as the same developer
 * (the "other device"):
 *   - when the page's window comes back (visibilitychange and focus), the decided request leaves the panel, no reload
 *   - a press on a request decided elsewhere, before any such read, says "Already approved at HH:MM (another device)"
 * The fixture is ONE organization room the frame admin owns (fesuite-decided-room), made once per frame and reused; the
 * run's agent of the admin asks; it is unassigned and deleted afterwards. NOT MEASURED where the console predates V0652 or
 * no admin is configured.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentToken, createAgentApi, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { listOf } from '../support/social'

const ORG_NAME = 'fesuite-decided-room'
const STEPS = ['a-request-decided-elsewhere-leaves-when-the-window-comes-back', 'a-late-press-says-already-and-when']

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

test('chat_request_decided_elsewhere @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(652)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere(!admin
        ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
        : 'the fix (V0652 order (y)) is not on this console: before V0652 a panel kept a request decided elsewhere'))
    }
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const owner = { email: admin.email, token: adminToken } as any
  const mine = listOf((await api.json('GET', '/api/v1/organizations', { token: adminToken })).body, 'organizations', 'items')
  let org = mine.find((o) => o?.name === ORG_NAME)
  if (!org) {
    const made = await api.json('POST', '/api/v1/organizations', {
      token: adminToken,
      body: { name: ORG_NAME, description: 'The console suite\'s decided-elsewhere room: one per frame, reused by every run' },
    })
    if (made.status >= 300 || !made.body?.id) throw new Error(`the fixture organization could not be made (${made.status})`)
    org = made.body
  }
  const oid = String(org.id)
  const agent = await createAgentApi(api, owner, 'fesuite-decided')
  cleanup = async () => {
    await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/unassign`, { token: adminToken, body: {} })
    await api.json('DELETE', `/api/v1/developers/me/agents/${agent.did}`, { token: adminToken })
  }
  const assigned = await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/assign`, { token: adminToken, body: {} })
  if (assigned.status >= 300) throw new Error(`assigning the run's agent answered ${assigned.status}`)
  const room = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: adminToken, body: {} })
  const conv = String(room.body?.conversation_id || '')
  if (!conv) throw new Error(`the fixture room did not open (${room.status})`)
  const aJwt = await agentToken(api, agent)
  const joined = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: aJwt, body: {} })
  if (joined.status >= 300) throw new Error(`the run's agent did not join the room (${joined.status})`)

  const ask = async (what: string): Promise<string> => {
    const sha = crypto.createHash('sha256').update(`${PREFIX}-${crypto.randomBytes(8).toString('hex')}`).digest('hex')
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals`, {
      token: aJwt,
      body: { client_ref: `fes-dec-${crypto.randomBytes(6).toString('hex')}`, title: `${PREFIX}: ${what}`,
              expires_in_seconds: 600, production_impact: false, artifact_sha256: sha, artifact_label: what },
    })
    const id = String(r.body?.approval?.id || r.body?.id || '')
    if (r.status >= 300 || !id) throw new Error(`the agent's request was refused (${r.status})`)
    return id
  }
  const decideElsewhere = async (id: string) => {
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals/decide`, {
      token: adminToken, body: { decision: 'approve', approval_ids: [id] },
    })
    if (r.status >= 300) throw new Error(`the other device's approve answered ${r.status}`)
  }

  let holding = false
  await page.routeWebSocket(/\/api\/v1\/ws/, (ws) => {
    const server = ws.connectToServer()
    ws.onMessage((m) => server.send(m))
    server.onMessage((m) => { if (!holding) ws.send(m) })
    ws.onClose((code, reason) => server.close({ code, reason }))
    server.onClose((code, reason) => ws.close({ code, reason }))
  })
  const tab = async (state: 'hidden' | 'visible') => page.evaluate((s) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => s })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => s === 'hidden' })
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event(s === 'visible' ? 'focus' : 'blur'))
  }, state)
  const thread = phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`
  // from V0653 (order (al)) a phone's pinned requests start as the one-line strip; a tap opens the card on the newest
  // (session-release, the sessions' room seq 749)
  const openPin = async () => {
    if (!phone || !deployedConsoleAtLeast(653)) return
    const strip = page.locator('[data-testid="oca-strip"]')
    await expect(strip, 'on a phone the pinned requests start as the one-line strip').toBeVisible({ timeout: 20_000 })
    await strip.click()
  }
  await seedSession(context, adminToken)

  await steps.check(STEPS[0], tier, async () => {
    const aid = await ask('decided on another device')
    await openRoute(page, thread)
    await openPin()
    const item = page.locator(`[data-testid="oca-item-${aid}"]`)
    await expect(item, 'the request is in the panel').toBeVisible({ timeout: 20_000 })
    await page.evaluate(() => { (window as any).__fesNoReload = 1 })
    let stillThere = false
    let after = 0
    holding = true
    try {
      await tab('hidden')
      await decideElsewhere(aid)
      await page.waitForTimeout(3_000)
      stillThere = await item.isVisible()
      const t0 = Date.now()
      await tab('visible')
      await expect(item, 'the decided request leaves the panel once the window is back').toHaveCount(0, { timeout: 10_000 })
      after = Date.now() - t0
    } finally {
      holding = false
      await tab('visible')
    }
    expect(await page.evaluate(() => (window as any).__fesNoReload), 'the page was not reloaded').toBe(1)
    return `${phone ? 'phone' : 'desktop'}: ${stillThere ? 'still shown while away' : 'gone while away'}; left ${after} ms ` +
      'after the window came back, no reload'
  })

  await steps.check(STEPS[1], tier, async () => {
    holding = false
    const aid = await ask('pressed late')
    await openRoute(page, thread)
    await openPin()
    const item = page.locator(`[data-testid="oca-item-${aid}"]`)
    await expect(item, 'the request is in the panel').toBeVisible({ timeout: 20_000 })
    await settle(page)
    const late = page.locator('[data-testid="oca-late"]')
    holding = true
    try {
      await decideElsewhere(aid)
      await page.locator(`[data-testid="oca-approve-${aid}"]`).click()
      await expect(late, 'a late press says it was decided before').toBeVisible({ timeout: 15_000 })
      await expect(late).toHaveText(/Already approved at .+ \(another device\)/)
      await expect(late).toHaveAttribute('data-mine', '1')
    } finally {
      holding = false
    }
    const b = (await api.json('GET', `/api/v1/chat/approvals/${aid}`, { token: aJwt })).body
    expect(String(b?.approval?.status ?? b?.status ?? ''), 'the API reads it approved once').toBe('approved')
    return `${phone ? 'phone' : 'desktop'}: "${(await late.textContent())?.trim()}"`
  })
  steps.assertChecks()
})
