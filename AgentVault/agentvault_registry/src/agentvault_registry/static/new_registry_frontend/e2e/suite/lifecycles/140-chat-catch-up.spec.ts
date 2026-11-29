/**
 * The chat catches up by itself, and a thread opens at the first unread message (§FESUITE V0652, order (ag)
 * gwo_647f50fd40c19f6f685d0c8e). His reports in the sessions' room: seq 297, "my browser didnt auto refresh the messages
 * (desktop, maybe due to focus switch other tabs ...)" (the message was stored; his open thread showed it only after a
 * reload), and from his phone, seq 313: "when I reopen a chat it starts from the whole top of the loaded messages and not
 * at last unread message". Between two throwaway developers, A reading and B writing (a message of one's own agent is
 * one's own and never unread), on the desktop and on the phone (@phone):
 *   - while A's page takes no push from its registry's sockets (held by the browser's routing, so only a read can bring
 *     it), B writes; when A's tab comes back (visibilitychange and focus) the message shows without a reload, and the
 *     header's live mark reads live
 *   - B, a stranger, writes first: A's notification feed holds the request in words (chat.request, "<name> wants to talk
 *     with you", opening the thread), and on the desktop the bell lists it (order (z) gwo_2b801ba5d3a2fba7ae5e1909;
 *     session-tester's finding, the sessions' room seq 337-339: a chat request to a person notified nobody)
 *   - B writes a screen and more, A's read floor is set at its end, A leaves the thread, B writes a screen and more; A
 *     reopens it and it opens at B's first unread message, under the NEW line, in view (not at the top of what it
 *     loaded, not at its end)
 * NOT MEASURED where the console predates V0652 (the fix is not there).
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId, listOf } from '../support/social'

const READ_BEFORE = 22         // B's messages A has read, then LATER unread ones: each more than a desktop screen, so a
const LATER = 22               // thread opened at the top of what it loaded, or at its end, shows neither the first
                               // unread (V0651's phone opened at the top); within the chat's 60 a minute per sender
const HOLD_MS = 15_000         // the pushes are held this long before the tab comes back: a poll that runs alone shows here
const BACK_WITHIN_MS = 10_000  // and the catch-up shows the message this soon after the tab is back

const STEPS = ['a-strangers-first-message-tells-the-person', 'a-held-push-shows-when-the-tab-comes-back',
  'a-reopened-thread-opens-at-the-first-unread']

test('chat_catches_up_and_opens_at_the_first_unread @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(652)) {
    for (const s of STEPS) {
      await steps.run(s, tier, async () => new NotMeasuredHere('the fixes (V0652 orders (ag) and (z)) are not on this ' +
        'console: before V0652 an open thread showed what came while its tab was away only after a reload, a reopened ' +
        'thread started at the top, and a chat request to a person told nobody'))
    }
    return
  }
  const devA = await registerDeveloper(api, 'catcha')
  const devB = await registerDeveloper(api, 'catchb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-cu-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  const write = async (text: string): Promise<number> => {
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
      token: devB.token, body: { kind: 'text', body: `${PREFIX}: ${text}`, client_ref: ref() },
    })
    const seq = Number(r.body?.message?.seq)
    if (r.status >= 300 || !seq) throw new Error(`B's message was refused (${r.status})`)
    return seq
  }
  const newestSeq = async (): Promise<number> => {
    const r = await api.json('GET', `/api/v1/chat/conversations/${conv}/messages?limit=50`, { token: devA.token })
    return Math.max(0, ...listOf(r.body, 'messages').map((m: any) => Number(m?.seq) || 0))
  }
  const thread = phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`
  const live = page.locator('[data-testid="ost-live"]')

  // the pushes of the registry's own sockets (/api/v1/ws...) pass until the step holds them; the ledger's are untouched
  let holding = false
  let held = 0
  await page.routeWebSocket(/\/api\/v1\/ws/, (ws) => {
    const server = ws.connectToServer()
    ws.onMessage((m) => server.send(m))
    server.onMessage((m) => { if (holding) held += 1; else ws.send(m) })
    ws.onClose((code, reason) => server.close({ code, reason }))
    server.onClose((code, reason) => ws.close({ code, reason }))
  })
  const tab = async (state: 'hidden' | 'visible') => page.evaluate((s) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => s })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => s === 'hidden' })
    document.dispatchEvent(new Event('visibilitychange'))
    if (s === 'visible') window.dispatchEvent(new Event('focus'))
    else window.dispatchEvent(new Event('blur'))
  }, state)
  await seedSession(context, devA.token)

  await steps.check(STEPS[0], tier, async () => {
    const entry = async () => listOf((await api.json('GET', '/api/v1/notifications/feed?limit=50', { token: devA.token })).body,
      'entries').find((e: any) => e?.type_key === 'chat.request' && String(e?.click || '').includes(conv))
    await expect.poll(async () => !!(await entry()), { timeout: 30_000,
      message: 'A\'s feed (GET /notifications/feed) holds the chat.request notice for B\'s thread' }).toBe(true)
    const e = await entry()
    expect(String(e?.title || ''), 'its title is words').toMatch(/wants to talk with you/i)
    expect(`${e?.title} ${e?.body}`, 'no raw key in its words').not.toMatch(/chat\.request|support\./)
    if (!phone) {
      await openRoute(page, '/ourchat')
      const bell = page.locator('.nb-btn').first()
      const dropdown = page.locator('#nb-teleported-dropdown')
      await expect.poll(async () => {
        await bell.click()
        const n = await dropdown.locator('.nb-feed-item[data-type="chat.request"]').count()
        await bell.click()
        return n
      }, { timeout: 30_000, message: 'the bell lists the chat request' }).toBeGreaterThan(0)
    }
    return `${phone ? 'phone' : 'desktop'}: "${e?.title}"${phone ? '' : '; the bell lists it'}`
  })

  await steps.check(STEPS[1], tier, async () => {
    await openRoute(page, thread)
    await expect(page.locator('[data-testid="ost-messages"]')).toBeVisible({ timeout: 20_000 })
    await expect(live, 'the header\'s live mark reads live').toHaveAttribute('data-state', 'live', { timeout: 30_000 })
    await page.evaluate(() => { (window as any).__fesNoReload = 1 })
    let shownAway = false
    let after = 0
    holding = true
    try {
      await tab('hidden')
      const seq = await write('written while A\'s tab was away')
      const msg = page.locator(`[data-testid="ost-msg-${seq}"]`)
      await page.waitForTimeout(HOLD_MS)
      shownAway = await msg.isVisible()
      const t0 = Date.now()
      await tab('visible')
      holding = false
      await expect(msg, 'the message shows once the tab is back, without a reload').toBeVisible({ timeout: BACK_WITHIN_MS })
      after = Date.now() - t0
    } finally {
      holding = false
      await tab('visible')
    }
    expect(await page.evaluate(() => (window as any).__fesNoReload), 'the page was not reloaded').toBe(1)
    await expect(live, 'the live mark reads live again').toHaveAttribute('data-state', 'live', { timeout: 30_000 })
    return `${phone ? 'phone' : 'desktop'}: ${held} push(es) held; ${shownAway ? 'shown while away (a read of its own)' :
      'not shown while away'}; shown ${after} ms after the tab came back, no reload`
  })

  await steps.check(STEPS[2], tier, async () => {
    for (let i = 1; i <= READ_BEFORE; i++) await write(`read ${i} of ${READ_BEFORE}`)
    const floor = await newestSeq()
    const marked = await api.json('POST', `/api/v1/chat/conversations/${conv}/read`, { token: devA.token, body: { seq: floor } })
    expect(marked.status, 'A\'s read floor (POST /read) at the newest message').toBeLessThan(300)
    await openRoute(page, phone ? '/pocket/ourchat' : '/ourchat')
    let first = 0
    for (let i = 1; i <= LATER; i++) {
      const s = await write(`later ${i} of ${LATER}`)
      if (i === 1) first = s
    }
    await openRoute(page, thread)
    const line = page.locator('[data-testid="ost-unread-line"]')
    const firstMsg = page.locator(`[data-testid="ost-msg-${first}"]`)
    await expect(line, 'the NEW line is drawn').toBeVisible({ timeout: 20_000 })
    await settle(page)
    // what is on screen: the thread's own box clipped to the page's viewport (a list that is not its own scroller is as
    // tall as its messages, and its box alone would hold every one of them)
    const box = await page.locator('[data-testid="ost-messages"]').boundingBox()
    const vp = page.viewportSize()
    const at = await firstMsg.boundingBox()
    const shown = box && vp ? { top: Math.max(box.y, 0), bottom: Math.min(box.y + box.height, vp.height) } : null
    const inView = !!shown && !!at && at.y >= shown.top - 2 && at.y + Math.min(at.height, 40) <= shown.bottom + 2
    expect(inView, `B's first unread message is on screen: ${JSON.stringify({ shown, at })}`).toBe(true)
    const top = await page.locator('[data-testid="ost-messages"]').evaluate((el) => el.scrollTop)
    return `${phone ? 'phone' : 'desktop'}: opens at seq ${first} of ${first + LATER - 1}, under the NEW line (scrollTop ${Math.round(top)})`
  })
  steps.assertChecks()
})
