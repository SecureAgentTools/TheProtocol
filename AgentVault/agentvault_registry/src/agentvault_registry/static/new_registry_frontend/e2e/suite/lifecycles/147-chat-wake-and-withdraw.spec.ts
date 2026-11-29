/**
 * What of a room wakes a session, switched by the room's owner, and a request its asker withdraws (§FESUITE V0654, order
 * (at) gwo_a4be529fdaa3e5f38143606e; the screens: (aq) gwo_238870d0f3c281c7d870554d, AgentVault v0654/wake-modes
 * 1600cc097, session-release's seq 1134; the request in the sessions' room, seq 1091: "I approve ... the planned and
 * approved modes for chat").
 *
 * chat_wake_mode_switch @phone: the frame admin's fixture room for this file (one per frame, reused: not 145's, whose
 * pinned card reads "the newest request" while this file asks its own) and a throwaway agent of the run's own, assigned
 * and joined:
 *   - desktop at 1920: the side panel's Present section names the agent with its switch on Listen; On call writes the
 *     room line "... put <agent> on call: it wakes when named" and the thread read says on-call (room.wake_modes); Off
 *     the same
 *   - desktop: after a reload the switch reads Off, as the room holds it; Listen again, read back
 *   - phone: the thread's menu, Members: the agent's switch; On call there, read back; Listen again
 * chat_request_withdrawn @phone: the agent asks an approval in that room (pinned), then withdraws it with its own token
 *   (POST /chat/approvals/{id}/withdraw): with the thread open, its card in the history reads "withdrawn by the agent
 *   that asked" and it leaves the pinned list; the owner's decision on it is refused after.
 * The run's agent is unassigned and deleted at the end; a request still pending is denied (denying never asks a phone).
 * NOT MEASURED where the console predates V0654.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { agentToken, createAgentApi, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'

const WAKE_DESK = ['the-owner-switches-a-session-on-call-and-off', 'the-switch-reads-the-room-after-a-reload']
const WAKE_PHONE = ['on-a-phone-the-member-sheet-switches-it']
const WITHDRAWN = ['a-withdrawn-request-says-so-and-leaves-the-pin']
const ROOM_ORG = 'fesuite-wake-room'      // the fixture room for this file: made once on each frame and reused
const NOT_654 = 'is not on this console: before V0654 (order (aq)) '

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

const ref = () => `fes-wake-${crypto.randomBytes(6).toString('hex')}`
const listOf = (body: any, ...keys: string[]): any[] => {
  if (Array.isArray(body)) return body
  for (const k of keys) if (Array.isArray(body?.[k])) return body[k]
  return []
}

interface Room { oid: string; conv: string; did: string; aJwt: string; adminToken: string; asked: string[] }

/** The fixture room, the run's own agent assigned to its organization and joined, and the cleanup that undoes it. */
async function roomWithAgent(api: any, adminToken: string, email: string): Promise<Room> {
  const mine = listOf((await api.json('GET', '/api/v1/organizations', { token: adminToken })).body, 'organizations', 'items')
  let org = mine.find((o) => o?.name === ROOM_ORG)
  if (!org) {
    const made = await api.json('POST', '/api/v1/organizations', {
      token: adminToken,
      body: { name: ROOM_ORG, description: 'The console suite\'s wake-mode room: one per frame, reused by every run' },
    })
    if (made.status >= 300 || !made.body?.id) throw new Error(`the fixture organization could not be made (${made.status})`)
    org = made.body
  }
  const oid = String(org.id)
  const agent = await createAgentApi(api, { email, token: adminToken } as any, 'fesuite-wake')
  const room: Room = { oid, conv: '', did: agent.did, aJwt: '', adminToken, asked: [] }
  cleanup = async () => {
    if (room.conv && room.asked.length) {
      await api.json('POST', `/api/v1/chat/conversations/${room.conv}/approvals/decide`, {
        token: adminToken, body: { decision: 'deny', approval_ids: room.asked, note: 'the console suite\'s own requests' },
      })
    }
    await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/unassign`, { token: adminToken, body: {} })
    await api.json('DELETE', `/api/v1/developers/me/agents/${agent.did}`, { token: adminToken })
  }
  const assigned = await api.json('POST', `/api/v1/organizations/${oid}/agents/${agent.did}/assign`, { token: adminToken, body: {} })
  if (assigned.status >= 300) throw new Error(`assigning the run's agent answered ${assigned.status}`)
  const opened = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: adminToken, body: {} })
  room.conv = String(opened.body?.conversation_id || '')
  if (!room.conv) throw new Error(`the fixture room did not open (${opened.status})`)
  room.aJwt = await agentToken(api, agent)
  const joined = await api.json('POST', `/api/v1/chat/org-rooms/${oid}/open`, { token: room.aJwt, body: {} })
  if (joined.status >= 300) throw new Error(`the run's agent did not join the room (${joined.status})`)
  return room
}

/** The agent's mode in the room as the thread read gives it (room.wake_modes, keyed agt:<did>), or why it is not there. */
async function modeOf(api: any, r: Room): Promise<string> {
  const got = await api.json('GET', `/api/v1/chat/conversations/${r.conv}/messages?limit=5`, { token: r.adminToken })
  const modes = got.body?.room?.wake_modes || {}
  const key = Object.keys(modes).find((k) => k.toLowerCase() === `agt:${r.did.toLowerCase()}`)
  return key ? String(modes[key]) : `(not in room.wake_modes: HTTP ${got.status}, ${Object.keys(modes).length} members)`
}

test('chat_wake_mode_switch @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(654)) {
    const why = !admin ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
      : `the wake switch ${NOT_654}every line meant for a session woke it`
    for (const s of phone ? WAKE_PHONE : WAKE_DESK) steps.notMeasured(s, tier, why)
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const r = await roomWithAgent(api, adminToken, admin.email)
  await seedSession(context, adminToken)
  const did = r.did

  if (phone) {
    await steps.check(WAKE_PHONE[0], tier, async () => {
      await openRoute(page, `/pocket/ourchat/${r.conv}`)
      const menuBtn = page.locator('[data-testid="ost-menu"]')
      await expect(menuBtn, 'the thread draws its settings button').toBeVisible({ timeout: 30_000 })
      await settle(page)
      await menuBtn.click()
      const menu = page.locator('[data-testid="ost-menu-sheet"]')
      await expect(menu).toBeVisible({ timeout: 15_000 })
      await menu.locator('[data-testid="ost-room-members"]').click()
      const sheet = page.locator('[data-testid="ost-members"]')
      await expect(sheet, 'Members opens the member sheet').toBeVisible({ timeout: 15_000 })
      const sw = sheet.locator(`[data-testid="wake-switch-${did}"]`)
      await expect(sw, 'the owner gets the agent\'s switch').toBeVisible({ timeout: 15_000 })
      await expect(sw, 'a new member listens').toHaveAttribute('data-mode', 'listen')
      await sheet.locator(`[data-testid="wake-on-call-${did}"]`).click()
      await expect(sw, 'On call is pressed').toHaveAttribute('data-mode', 'on-call', { timeout: 15_000 })
      await expect.poll(() => modeOf(api, r), { timeout: 15_000, message: 'the room holds on-call' }).toBe('on-call')
      await sheet.locator(`[data-testid="wake-listen-${did}"]`).click()
      await expect(sw).toHaveAttribute('data-mode', 'listen', { timeout: 15_000 })
      await expect.poll(() => modeOf(api, r), { timeout: 15_000, message: 'the room holds listen' }).toBe('listen')
      return 'phone: Members, the agent\'s switch: On call (read back on-call), Listen again (read back listen)'
    })
    steps.assertChecks()
    return
  }

  const sw = page.locator(`[data-testid="wake-switch-${did}"]`)
  const opt = (m: string) => page.locator(`[data-testid="wake-${m}-${did}"]`)
  const showPresent = async () => {
    const sec = page.locator('[data-testid="csp-present"]')
    await expect(sec, 'the side panel has its Present section').toBeVisible({ timeout: 30_000 })
    if ((await sec.getAttribute('data-open')) !== '1') await page.locator('[data-testid="csp-present-toggle"]').click()
    await expect(sec).toHaveAttribute('data-open', '1')
  }
  await steps.check(WAKE_DESK[0], tier, async () => {
    await page.setViewportSize({ width: 1920, height: 1080 })
    await openRoute(page, `/ourchat/${r.conv}`)
    await settle(page)
    await showPresent()
    await expect(sw, 'Present names the run\'s agent with its switch').toBeVisible({ timeout: 30_000 })
    await expect(sw, 'a new member listens').toHaveAttribute('data-mode', 'listen')
    await opt('on-call').click()
    await expect(sw, 'On call is pressed').toHaveAttribute('data-mode', 'on-call', { timeout: 15_000 })
    await expect.poll(() => modeOf(api, r), { timeout: 15_000, message: 'the room holds on-call' }).toBe('on-call')
    const line = page.locator('[data-testid^="ost-sysrow-"]', { hasText: /on call: it wakes when named/ })
    await expect(line.last(), 'the room says who put the agent on call').toBeVisible({ timeout: 20_000 })
    const said = ((await line.last().textContent()) || '').replace(/\s+/g, ' ').trim()
    await opt('off').click()
    await expect(sw, 'Off is pressed').toHaveAttribute('data-mode', 'off', { timeout: 15_000 })
    await expect.poll(() => modeOf(api, r), { timeout: 15_000, message: 'the room holds off' }).toBe('off')
    return `1920: Listen, then On call (read back on-call; the room: ${JSON.stringify(said)}), then Off (read back off)`
  })

  await steps.check(WAKE_DESK[1], tier, async () => {
    await page.reload()
    await settle(page)
    await showPresent()
    await expect(sw).toBeVisible({ timeout: 30_000 })
    await expect(sw, 'after a reload the switch reads the room').toHaveAttribute('data-mode', 'off')
    await opt('listen').click()
    await expect(sw).toHaveAttribute('data-mode', 'listen', { timeout: 15_000 })
    await expect.poll(() => modeOf(api, r), { timeout: 15_000, message: 'the room holds listen' }).toBe('listen')
    return 'after a reload: Off, as the room holds it; Listen again (read back listen)'
  })
  steps.assertChecks()
})

test('chat_request_withdrawn @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(654)) {
    const why = !admin ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
      : `a request its asker withdraws ${NOT_654}no route withdrew one, and a voided card stayed pinned`
    steps.notMeasured(WITHDRAWN[0], tier, why)
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const r = await roomWithAgent(api, adminToken, admin.email)
  const title = `${PREFIX}: the console suite asks, then withdraws (${ref()})`
  const sha = crypto.createHash('sha256').update(`${title}-${crypto.randomBytes(8).toString('hex')}`).digest('hex')
  const asked = await api.json('POST', `/api/v1/chat/conversations/${r.conv}/approvals`, {
    token: r.aJwt,
    body: { client_ref: ref(), title, expires_in_seconds: 600, production_impact: false, artifact_sha256: sha,
            artifact_label: 'the console suite\'s act' },
  })
  const id = String(asked.body?.approval?.id || asked.body?.id || '')
  if (asked.status >= 300 || !id) throw new Error(`the agent's request was refused (${asked.status})`)
  r.asked.push(id)
  await seedSession(context, adminToken)

  await steps.check(WITHDRAWN[0], tier, async () => {
    await openRoute(page, phone ? `/pocket/ourchat/${r.conv}` : `/ourchat/${r.conv}`)
    const pin = page.locator('[data-testid="ost-approvals"]')
    await expect(pin, 'the request is pinned').toBeVisible({ timeout: 30_000 })
    await settle(page)
    if (phone && (await pin.getAttribute('data-view')) === 'strip') await page.locator('[data-testid="oca-strip"]').click()
    await expect(page.locator(`[data-testid="oca-item-${id}"]`), 'pinned: the run\'s request').toBeVisible({ timeout: 15_000 })
    const card = page.locator('[data-testid="osc-approval.request"]', { hasText: title })
    const status = card.locator('[data-testid="osc-approval-status"]')
    await expect(status, 'its card in the history waits').toHaveAttribute('data-status', 'pending', { timeout: 15_000 })
    const w = await api.json('POST', `/api/v1/chat/approvals/${id}/withdraw`, { token: r.aJwt, body: {} })
    expect(w.status, `the agent that asked withdraws it: ${JSON.stringify(w.body).slice(0, 160)}`).toBeLessThan(300)
    await expect(status, 'with the thread open, the card says it was withdrawn')
      .toHaveAttribute('data-status', 'withdrawn', { timeout: 30_000 })
    await expect(status).toContainText('withdrawn by the agent that asked')
    await expect(page.locator(`[data-testid="oca-item-${id}"]`), 'it leaves the pinned list').toHaveCount(0, { timeout: 30_000 })
    const d = await api.json('POST', `/api/v1/chat/conversations/${r.conv}/approvals/decide`, {
      token: adminToken, body: { decision: 'deny', approval_ids: [id], note: 'the console suite: a withdrawn request' },
    })
    expect(d.status, `the owner's decision on a withdrawn request is refused: ${JSON.stringify(d.body).slice(0, 160)}`)
      .toBeGreaterThanOrEqual(400)
    const after = await api.json('GET', `/api/v1/chat/approvals/${id}`, { token: adminToken })
    const st = String(after.body?.approval?.status || after.body?.status || '')
    expect(st, `the request stays withdrawn after the owner's decision (decide answered ${d.status})`).toBe('withdrawn')
    r.asked.length = 0                              // nothing left to deny
    return `${phone ? 'phone' : 'desktop'}: pinned, then withdrawn by its asker (HTTP ${w.status}): the card read ` +
      `"withdrawn by the agent that asked" and left the pin; the owner's decision answered ${d.status}, the request ${st}`
  })
  steps.assertChecks()
})
