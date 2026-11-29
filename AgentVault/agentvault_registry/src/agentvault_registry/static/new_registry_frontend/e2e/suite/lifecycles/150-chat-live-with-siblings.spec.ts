/**
 * Another member's message appears in an open room within 3 s, without a reload, while the reader holds other sockets
 * too (§FESUITE V0658, order (n) gwo_2a1a2a21af4e9a6f45f97e23). His report, the sessions' room seq 1838: in the desktop
 * console, while he writes, other members' new messages do not appear; only F5 shows them ("again. i think this was
 * fixed but its not anymore or wasnt"); seq 1833: a test for what matters.
 *
 * Measured on sbx-beta 2026-11-08 (V0659): the registry's socket manager kept ONE socket per person per worker, so a
 * second socket of the same person on the same worker (his phone, a second tab) silenced the first, which stayed open
 * and got nothing until a reload; one account with 6 sockets got 20 of 20 messages on 3 of them and none on the other 3.
 *
 * Between two throwaway developers, A reading and B writing: A opens the thread (desktop, and the phone under @phone);
 * then A holds SIBLINGS more sockets on the same registry, as A's phone and other tabs would, opened after the page's
 * own (over 8 workers, 32 later sockets reach the page's worker about 98.6 times in 100, which is where the defect lived);
 * B writes WRITES messages a second apart; each must show in A's open thread within LIVE_MS, with no reload.
 * A registry that keeps one socket per person fails this; one that keeps every socket passes it. Measured red on the
 * old manager (sbx-beta, V0659 recut 26ecada293d5, 24 siblings): desktop 3 of 3, phone 2 of 3.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { API_URL, PREFIX } from '../support/env'
import { openRoute } from '../support/ui'
import { developerId } from '../support/social'

const SIBLINGS = 32
const WRITES = 5
const LIVE_MS = 3_000
const STEP = 'another-members-message-appears-live-in-an-open-room'

/** One more socket of `token`'s person on the registry, open and greeted (its "connected" frame), or an error. */
function sibling(token: string): Promise<WebSocket> {
  const url = API_URL.replace(/\/+$/, '').replace(/^http/, 'ws') + '/api/v1/ws'
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url, ['theprotocol.v1', `theprotocol.bearer.${token}`])
    const timer = setTimeout(() => { try { ws.close() } catch { /* already */ } reject(new Error('a sibling socket did not open in 15 s')) }, 15_000)
    ws.addEventListener('message', (e) => {
      try {
        if (JSON.parse(String(e.data))?.type === 'connected') { clearTimeout(timer); resolve(ws) }
      } catch { /* not ours */ }
    })
    ws.addEventListener('error', () => { clearTimeout(timer); reject(new Error('a sibling socket was refused')) })
  })
}

test('chat_shows_another_members_message_live_with_siblings_open @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(4 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const devA = await registerDeveloper(api, 'livea')
  const devB = await registerDeveloper(api, 'liveb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-lv-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  await seedSession(context, devA.token)

  const siblings: WebSocket[] = []
  try {
    await steps.check(STEP, 'ui:developer', async () => {
      await openRoute(page, phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
      await expect(page.locator('[data-testid="ost-messages"]')).toBeVisible({ timeout: 20_000 })
      await expect(page.locator('[data-testid="ost-live"]'), 'the header\'s live mark reads live')
        .toHaveAttribute('data-state', 'live', { timeout: 30_000 })
      await page.evaluate(() => { (window as any).__fesNoReload = 1 })
      // the page's socket first, then A's other sockets: a registry that keeps one per person silences the page's
      for (let i = 0; i < SIBLINGS; i++) siblings.push(await sibling(devA.token))
      const late: string[] = []
      const took: number[] = []
      for (let i = 0; i < WRITES; i++) {
        const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
          token: devB.token, body: { kind: 'text', body: `${PREFIX}: live ${i}`, client_ref: ref() },
        })
        const seq = Number(r.body?.message?.seq)
        if (r.status >= 300 || !seq) throw new Error(`B's message ${i} was refused (${r.status})`)
        const t0 = Date.now()
        const shown = await page.locator(`[data-testid="ost-msg-${seq}"]`).waitFor({ state: 'visible', timeout: LIVE_MS })
          .then(() => true, () => false)
        if (shown) took.push(Date.now() - t0)
        else late.push(`message ${i} (seq ${seq})`)
        await page.waitForTimeout(1_000)
      }
      expect(await page.evaluate(() => (window as any).__fesNoReload), 'the page was not reloaded').toBe(1)
      expect(late, `B's messages that did not show in A's open thread within ${LIVE_MS / 1000} s while A held ` +
        `${SIBLINGS} other sockets (the registry kept one socket per person per worker)`).toEqual([])
      return `${phone ? 'phone' : 'desktop'}: ${WRITES} of ${WRITES} within ${LIVE_MS / 1000} s with ${SIBLINGS} sibling ` +
        `sockets open; slowest ${Math.max(...took)} ms`
    })
  } finally {
    for (const ws of siblings) { try { ws.close() } catch { /* already */ } }
  }
})
