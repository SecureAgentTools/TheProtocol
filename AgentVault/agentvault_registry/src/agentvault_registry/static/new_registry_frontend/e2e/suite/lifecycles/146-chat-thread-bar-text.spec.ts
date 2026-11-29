/**
 * A thread's bar reads its parts apart (§FESUITE V0653; session-lead's review in the sessions' room, seq 685: "the thread
 * bar's parts join in the text run ('1 newlast:'), so a screen reader hears them as one word"; V0652 order (ac)'s bar,
 * session-release's fix in V0653, its ask to pin it in seq 747). Between two throwaway developers, B writing and A reading,
 * on the desktop and on the phone (@phone): B posts a message and a reply to it (reply_to), so A's room folds the reply
 * under the message with a bar (its count, what is new, the latest, Show). In the bar's text run every part after the
 * first opens with a separator, and a screen reader hears "last:" as its own word.
 * And his report (seq 665: a request "showed timestamp 6:37 but the previous messages says 8:31pm"): a thread is drawn
 * where its latest message is, so its head sat among later messages wearing its own earlier time. From V0653 the head
 * also says when its latest reply came (ost-time-last-<seq>, session-release's 67171720a, seq 753): the reply is sent in
 * the minute after the head, so that time is the bar's and not the head's own, and no message outside a thread says one.
 * NOT MEASURED where the console predates V0653: V0652 draws the parts joined ("1 newlast:") and no such time.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const STEP = 'the-thread-bar-reads-its-parts-apart'
const STEP_TIME = 'a-thread-drawn-at-its-latest-reply-says-when-it-came'
const CLOCK = /\d{1,2}[:.]\d{2}(\s?[AP]M)?/i

test('chat_thread_bar_parts_read_apart @phone', async ({ page, context, steps, api }, testInfo) => {
  test.setTimeout(5 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(653)) {
    steps.notMeasured(STEP, tier, 'the thread bar read apart (V0653, session-lead\'s seq 685) is not on this console: ' +
      'V0652 joins its parts in the text run ("1 newlast:")')
    steps.notMeasured(STEP_TIME, tier, 'a thread\'s head saying when its latest reply came (V0653, his seq 665) is not on ' +
      'this console: V0652 shows the head\'s own time only')
    return
  }
  const devA = await registerDeveloper(api, 'bara')
  const devB = await registerDeveloper(api, 'barb')
  const aId = Number(await developerId(api, devA))
  const ref = () => `fes-bar-${crypto.randomBytes(6).toString('hex')}`
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: devB.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: aId },
            first_message: { kind: 'text', body: `${PREFIX}: B starts the thread`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`B's thread to A was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: devA.token, body: {} })
  if (accepted.status >= 300) throw new Error(`A's accept answered ${accepted.status}`)
  const say = async (body: string, replyTo?: string) => {
    const r = await api.json('POST', `/api/v1/chat/conversations/${conv}/messages`, {
      token: devB.token, body: { kind: 'text', body, client_ref: ref(), ...(replyTo ? { reply_to: replyTo } : {}) },
    })
    const m = r.body?.message || {}
    if (r.status >= 300 || !m.id || !m.seq) throw new Error(`B's message was refused (${r.status})`)
    return { id: String(m.id), seq: Number(m.seq) }
  }
  const head = await say(`${PREFIX}: a message with a reply`)
  // the reply in the next minute, so the time it came and the head's own time read apart
  await page.waitForTimeout(60_000 - (Date.now() % 60_000) + 1_500)
  await say(`${PREFIX}: the reply`, head.id)
  await seedSession(context, devA.token)
  await openRoute(page, phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`)
  const bar = page.locator(`[data-testid="ost-thread-${head.seq}"]`)

  await steps.check(STEP, tier, async () => {
    await expect(bar, 'the reply folds under its message, with a bar').toBeVisible({ timeout: 30_000 })
    await settle(page)
    const read = await bar.evaluate((el) => ({
      text: (el.textContent || '').replace(/\s+/g, ' ').trim(),
      parts: Array.from(el.children).map((c) => c.textContent || ''),
    }))
    expect(read.parts.length, `the bar holds its parts: ${JSON.stringify(read)}`).toBeGreaterThanOrEqual(3)
    expect(read.parts.some((p) => /last: /.test(p)), `the bar names the latest: ${JSON.stringify(read)}`).toBe(true)
    const glued = read.parts.slice(1).filter((p) => !/^[\s,;·]/.test(p))
    expect(glued, `every part after the first opens with a separator in the text run: ${JSON.stringify(read)}`).toEqual([])
    await expect(bar, 'a screen reader hears "last:" as its own word').toHaveAccessibleName(/(^|[^\p{L}\p{N}])last: /u)
    return `${phone ? 'phone' : 'desktop'}: ${JSON.stringify(read.text)}`
  })

  await steps.check(STEP_TIME, tier, async () => {
    const last = page.locator(`[data-testid="ost-time-last-${head.seq}"]`)
    await expect(last, 'the message drawn at its latest reply says when that reply came').toBeVisible({ timeout: 15_000 })
    const txt = async (l: any) => (((await l.textContent()) || '') as string).replace(/\s+/g, ' ').trim()
    const said = { last: await txt(last), own: await txt(page.locator(`[data-testid="ost-time-${head.seq}"]`)),
                   bar: await txt(bar.locator('.ost-thread-last')) }
    expect(said.last, `it reads "last reply <time>": ${JSON.stringify(said)}`).toMatch(/last reply /)
    const t = { last: said.last.match(CLOCK)?.[0] || '', own: said.own.match(CLOCK)?.[0] || '', bar: said.bar.match(CLOCK)?.[0] || '' }
    expect(!!(t.last && t.own && t.bar), `three times read: ${JSON.stringify(said)}`).toBe(true)
    expect(t.last, `the reply's time, as the bar says it: ${JSON.stringify(said)}`).toBe(t.bar)
    expect(t.last, `not the message's own, a minute earlier: ${JSON.stringify(said)}`).not.toBe(t.own)
    await expect(page.locator('[data-testid^="ost-time-last-"]'), 'a message outside a thread says none').toHaveCount(1)
    return `${phone ? 'phone' : 'desktop'}: the message (${t.own}) says ${JSON.stringify(said.last)}; the bar ${JSON.stringify(said.bar)}`
  })
  steps.assertChecks()
})
