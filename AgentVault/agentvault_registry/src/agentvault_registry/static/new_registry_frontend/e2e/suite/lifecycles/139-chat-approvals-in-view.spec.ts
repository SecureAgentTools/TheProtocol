/**
 * Approvals in the chat where he reads them (§FESUITE V0651, order (y); his bug report 2026-10-31, room seq 234-235: "I am
 * on phone and I don't have approval popup in chat ... and under approvals in pocket it's also not there"). On a phone
 * the thread grew with its history and the page scrolled, so the pinned panel sat about 2,800 px above the newest message,
 * and Pocket's Approvals listed no chat approval. (y) bounds the thread's own scroll and lists them (GET
 * /api/v1/chat/approvals). On the desktop and on the phone (@phone):
 *   - the run's request is in view, pinned, at the newest message of a room with a long history (from V0653, order (al),
 *     a phone's pinned requests start as the one-line strip under the header: a tap on it opens the card, session-release
 *     in the sessions' room, seq 749)
 *   - phone: Pocket > Approvals lists it, and a tap opens the room with it in view
 *   - approved from the panel: the API reads it approved, and the waiting list no longer names it
 * The fixture is ONE organization room the frame admin owns, made once and reused by every run (a room outlives its
 * organization, so a room per run would be litter on a standing frame): the run makes an agent of the admin's, assigns it,
 * tops the room's history up to HISTORY lines, and the agent asks one approval of the run's own. The agent is unassigned
 * and deleted afterwards. NOT MEASURED where the console predates V0651 (the fix is not there) or no admin is configured.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentToken, createAgentApi, seedSession } from '../support/accounts'
import { PREFIX, adminCredentials, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'

const ORG_NAME = 'fesuite-approvals-room'   // the one fixture room, made once on each frame and reused
const HISTORY = 40                         // lines before the request: about 2,800 px of thread on a phone

let cleanup: (() => Promise<void>) | null = null
test.afterEach(async () => {
  const c = cleanup
  cleanup = null
  if (c) await c()
})

const listOf = (body: any, ...keys: string[]): any[] => {
  if (Array.isArray(body)) return body
  for (const k of keys) if (Array.isArray(body?.[k])) return body[k]
  return []
}

test('chat_approval_in_view_listed_and_decided @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:admin'
  const admin = adminCredentials()
  if (!admin || !deployedConsoleAtLeast(651)) {
    await steps.run('the-request-is-in-view-at-the-newest-message', tier, async () => new NotMeasuredHere(!admin
      ? 'no frame admin is configured (FESUITE_ADMIN_EMAIL): the fixture room is the admin\'s'
      : 'the fix (V0651 order (y)) is not on this console: before V0651 the pinned panel scrolled out of view on a phone'))
    return
  }
  const adminToken = await api.login(admin.email, admin.password)
  const owner = { email: admin.email, token: adminToken } as any

  // the fixture room: found by its name among the admin's organizations, or made once
  const mine = listOf((await api.json('GET', '/api/v1/organizations', { token: adminToken })).body, 'organizations', 'items')
  let org = mine.find((o) => o?.name === ORG_NAME)
  if (!org) {
    const made = await api.json('POST', '/api/v1/organizations', {
      token: adminToken,
      body: { name: ORG_NAME, description: 'The console suite\'s approvals room: one per frame, reused by every run' },
    })
    if (made.status >= 300 || !made.body?.id) throw new Error(`the fixture organization could not be made (${made.status})`)
    org = made.body
  }
  const oid = String(org.id)
  const agent = await createAgentApi(api, owner, 'fesuite-approvals')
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

  // a long history: top the room up to HISTORY lines (a reused room keeps what earlier runs wrote)
  // the room's list takes at most 50 a page (routers/chat.py: le=chat_service.PAGE_MAX; HISTORY fits in one): 100 was a 422
  // that counted nothing, so every run wrote the whole history again
  const listed = await api.json('GET', `/api/v1/chat/conversations/${conv}/messages?limit=50`, { token: adminToken })
  if (listed.status !== 200) throw new Error(`the room's list of lines answered ${listed.status}`)
  const have = listOf(listed.body, 'messages').length
  for (let i = have; i < HISTORY; i++) {
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
      token: aJwt,
      body: { kind: 'text', body: `${PREFIX}: history line ${i + 1}`, client_ref: `fes-hist-${crypto.randomBytes(6).toString('hex')}` },
    })
    if (r.status >= 300) throw new Error(`a history line was refused (${r.status})`)
  }
  const sha = crypto.createHash('sha256').update(`${PREFIX}-${crypto.randomBytes(8).toString('hex')}`).digest('hex')
  const asked = await api.json('POST', `/api/v1/chat/conversations/${conv}/approvals`, {
    token: aJwt,
    body: {
      client_ref: `fes-apr-${crypto.randomBytes(6).toString('hex')}`, title: `${PREFIX}: the console suite asks`,
      expires_in_seconds: 600, production_impact: true, artifact_sha256: sha, artifact_label: 'the console suite\'s act',
    },
  })
  const aid = String(asked.body?.approval?.id || asked.body?.id || '')
  if (asked.status >= 300 || !aid) throw new Error(`the agent's request was refused (${asked.status})`)

  const item = page.locator(`[data-testid="oca-item-${aid}"]`)
  const box = async () => ({ box: await item.boundingBox(), viewport: page.viewportSize() })
  const inView = async () => {
    const { box: b, viewport: v } = await box()
    return !!b && !!v && b.y >= 0 && b.y + b.height <= v.height
  }
  const statusOf = async () => {
    const b = (await api.json('GET', `/api/v1/chat/approvals/${aid}`, { token: aJwt })).body
    return String(b?.approval?.status ?? b?.status ?? '')
  }
  await seedSession(context, adminToken)

  await steps.run('the-request-is-in-view-at-the-newest-message', tier, async () => {
    await openRoute(page, phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
    await expect(page.locator('[data-testid="ost-approvals"]')).toBeVisible({ timeout: 20_000 })
    let via = ''
    if (phone && deployedConsoleAtLeast(653)) {
      const strip = page.locator('[data-testid="oca-strip"]')
      await expect(strip, 'on a phone the pinned requests start as the one-line strip').toBeVisible()
      await strip.click()
      via = ', opened from its one-line strip'
    }
    await expect(item).toBeVisible()
    await settle(page)
    expect(await inView(), `the pinned request is in view: ${JSON.stringify(await box())}`).toBe(true)
    return `${phone ? 'phone' : 'desktop'}: in view over ${Math.max(have, HISTORY)} lines of history${via}`
  })

  if (phone) {
    await steps.run('pocket-approvals-lists-it-and-a-tap-opens-it', tier, async () => {
      await openRoute(page, '/pocket/approvals')
      const row = page.locator(`[data-testid="pca-item-${aid}"]`)
      await expect(row, 'Pocket > Approvals lists the run\'s request').toBeVisible({ timeout: 20_000 })
      await row.click()
      await page.waitForFunction((c) => location.hash.includes(`/pocket/ourchat/${c}`), conv, { timeout: 20_000 })
      await expect(item).toBeVisible()
      await settle(page)
      expect(await inView(), `the tapped request opens in view: ${JSON.stringify(await box())}`).toBe(true)
      return 'listed in Pocket; the tap opens the room with it in view'
    })
  }

  await steps.run('approved-from-the-panel', tier, async () => {
    await page.locator(`[data-testid="oca-approve-${aid}"]`).click()
    await expect.poll(statusOf, { message: 'the API reads the request approved', timeout: 30_000 }).toBe('approved')
    const read = await api.json('GET', '/api/v1/chat/approvals', { token: adminToken })
    expect(read.status, 'the waiting list (GET /api/v1/chat/approvals) answers').toBe(200)
    const waiting = listOf(read.body, 'items')
    expect(waiting.some((x) => String(x?.id) === aid), 'the waiting list no longer names a decided request').toBe(false)
    return 'approved from the panel; the waiting list no longer names it'
  })
})
