/**
 * The assistant in OurChat, per identity (§FESUITE V0654, order (at) gwo_a4be529fdaa3e5f38143606e; the screens: (ap)
 * gwo_03a846cb91b37628c3c6710a, AgentVault v0654/chat-assistant fe86eff40, 052a844c0 and f2a236b56; the request in the
 * sessions' room, seq 1091: "I want to activate the assistant in our chat. So it is pickable ... I want the button to
 * maybe turn yellow ... It should create a little thing that states my prompt visible for myself ... and then when
 * Claude assistant is ready sending the answer it appears below").
 *
 * chat_assistant_switch @phone: a throwaway developer A in a thread with B.
 *   - as it is: GET /assistant/status says no personal assistant for A (the bridge is his account's on EU alone, until
 *     Anthropic's yes, and it is never a throwaway's), and the "Speak as" sheet offers no switch
 *   - DOCTORED, the page handed a status where the assistant is there (the real answer, bridge.enabled true): the sheet
 *     offers "AI assistant for you"; switched on, the chip says so (data-assist on, the amber class, the mark) and keeps
 *     it over a reload (this device keeps the switch)
 *   - DOCTORED, the suite answering POST .../assist itself: what A asks shows to A alone ("only you see this"), "writing"
 *     while it waits, and is never posted to the room (the real thread read holds no line with it); a refusal says why,
 *     with Ask again, Edit and Remove; asked again (the same client_ref), the answer the registry would post (a copy of
 *     A's own line, sent_with "assistant") comes below, marked "written by your assistant"
 * The registry's half (the route, its refusals, the mark it stores, the prompt kept nowhere) is
 * tests/test_chat_assistant_v0654.py's and his own test on EU; "written by the assistant" for another reader is
 * PocketOurStateThread.assistant.test.ts's.
 * NOT MEASURED where the console predates V0654.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { PREFIX, deployedConsoleAtLeast } from '../support/env'
import { openRoute, settle } from '../support/ui'
import { developerId } from '../support/social'

const AP = ['no-switch-where-no-assistant-is-there', 'with-an-assistant-the-switch-turns-the-chip-and-stays',
  'a-request-shows-to-you-alone-and-a-refusal-says-why', 'the-answer-comes-below-marked-written-by-your-assistant']
const NOT_654 = 'is not on this console: before V0654 (order (ap)) '
const STATUS = /\/api\/v1\/assistant\/status(\?.*)?$/
const ASSIST = /\/api\/v1\/chat\/conversations\/[^/?]+\/assist(\?.*)?$/
const REFUSAL = 'the console suite answers this call itself: no assistant answered'

const ref = () => `fes-assist-${crypto.randomBytes(6).toString('hex')}`

/** `from` starts a thread with developer `toId`, `to` accepts it; its conversation id (145's). */
async function thread(api: any, from: { token: string }, toId: number, to: { token: string }): Promise<string> {
  const started = await api.json('POST', '/api/v1/chat/conversations', {
    token: from.token,
    body: { kind: 'dm', target: { ptype: 'developer', developer_id: toId },
            first_message: { kind: 'text', body: `${PREFIX}: a thread starts`, client_ref: ref() } },
  })
  const conv = String(started.body?.conversation_id || '')
  if (started.status >= 300 || !conv) throw new Error(`a thread to developer ${toId} was refused (${started.status})`)
  const accepted = await api.json('POST', `/api/v1/chat/conversations/${conv}/accept`, { token: to.token, body: {} })
  if (accepted.status >= 300) throw new Error(`the thread's accept answered ${accepted.status}`)
  return conv
}

test('chat_assistant_switch @phone', async ({ page, context, steps, api, capture }, testInfo) => {
  test.setTimeout(6 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(654)) {
    for (const s of AP) steps.notMeasured(s, tier, `the assistant in OurChat ${NOT_654}no identity handed its writing to one`)
    return
  }
  const devA = await registerDeveloper(api, 'assista')
  const devB = await registerDeveloper(api, 'assistb')
  const aId = String(await developerId(api, devA))
  const conv = await thread(api, devA, Number(await developerId(api, devB)), devB)
  await seedSession(context, devA.token)
  const where = phone ? `/pocket/ourchat/${conv}` : `/ourchat/${conv}`
  const chip = page.locator('[data-testid="ost-speaker"]')
  const sheet = page.locator('[data-testid="ost-speaker-picker"]')
  const sw = sheet.locator('[data-testid="ost-assist-switch"]')
  const closeSheet = async () => {
    await sheet.locator('button.ost-btn', { hasText: /close/i }).click()
    await expect(sheet).toHaveCount(0)
  }
  const real = await api.json('GET', '/api/v1/assistant/status', { token: devA.token })

  await steps.check(AP[0], tier, async () => {
    expect(real.status, 'the status read answers').toBe(200)
    expect(real.body?.bridge?.enabled, 'no personal assistant for a throwaway developer here').not.toBe(true)
    await openRoute(page, where)
    await expect(chip, 'the thread draws its speaker chip').toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(chip).toHaveAttribute('data-assist', 'off')
    await chip.click()
    await expect(sheet, '"Speak as" opens').toBeVisible({ timeout: 15_000 })
    await expect(sheet.locator('[data-testid="ost-assist-row"]'), 'no assistant switch where none is there').toHaveCount(0)
    await closeSheet()
    return `GET /assistant/status: bridge.enabled ${JSON.stringify(real.body?.bridge?.enabled ?? null)}; the "Speak as" ` +
      'sheet offers no assistant switch'
  })

  // DOCTORED from here: the page is told the assistant is there (the real answer, with bridge.enabled true)
  const doctored = JSON.parse(JSON.stringify(real.body || {}))
  doctored.bridge = { ...(doctored.bridge || {}), enabled: true }
  await page.route(STATUS, (r) => r.fulfill({ json: doctored }))
  const sent: any[] = []
  let answer: any = null                            // null: the refusal; then the answer the registry would post
  let release: () => void = () => {}
  const held = new Promise<void>((res) => { release = res })
  // a 409, never a 5xx: capture.ts applies an allowance only below 500 (by design, a 5xx is never an expected refusal),
  // so the 503 this stand-in first answered could not be allowed and V0654's console proof read it as a red
  // (2026-11-02 21:52Z, sbx-beta's phone pass). 409 is a refusal the route itself gives (a thread it does not answer in).
  capture.allow(/^POST \/api\/v1\/chat\/conversations\/[^/]+\/assist$/, 409, 'the suite answers the assist call itself')
  await page.route(ASSIST, async (r) => {
    sent.push(r.request().postDataJSON())
    await held
    if (!answer) return r.fulfill({ status: 409, json: { detail: REFUSAL } })
    return r.fulfill({ json: { message: answer, my_state: 'active' } })
  })
  try {
    await steps.check(AP[1], tier, async () => {
      await page.reload()
      await expect(chip).toBeVisible({ timeout: 30_000 })
      await settle(page)
      await chip.click()
      await expect(sheet).toBeVisible({ timeout: 15_000 })
      await expect(sw, 'with an assistant there, the sheet offers its switch').toBeVisible({ timeout: 15_000 })
      await expect(sw).toHaveAttribute('aria-checked', 'false')
      await expect(sw).toContainText(/AI assistant for you/)
      await sw.click()
      await expect(sw, 'switched on').toHaveAttribute('aria-checked', 'true')
      await closeSheet()
      await expect(chip, 'the chip says the assistant writes').toHaveAttribute('data-assist', 'on')
      await expect(chip, 'in its amber').toHaveClass(/(^|\s)assist(\s|$)/)
      await expect(page.locator('[data-testid="ost-speaker-assist"]'), 'with the assistant\'s mark').toBeVisible()
      await page.reload()
      await expect(chip).toBeVisible({ timeout: 30_000 })
      await settle(page)
      await expect(chip, 'this device keeps the switch over a reload').toHaveAttribute('data-assist', 'on')
      return 'DOCTORED (the page told the assistant is there): "AI assistant for you" switched on; the chip data-assist on, ' +
        'the amber class and the mark; still on after a reload'
    })

    const prompt = `${PREFIX}: the console suite asks its assistant (${ref()})`
    const ask = page.locator('[data-testid^="ost-assist-ask-"]').last()
    await steps.check(AP[2], tier, async () => {
      await page.locator('[data-testid="ost-input"]').fill(prompt)
      await page.locator('[data-testid="ost-send"]').click()
      await expect(ask, 'what A asked shows').toBeVisible({ timeout: 15_000 })
      await expect(ask.locator('[data-testid="ost-assist-prompt"]')).toHaveText(prompt)
      await expect(ask, 'to A alone').toContainText(/only you see this/)
      await expect(ask.locator('[data-testid="ost-assist-waiting"]'), 'while it writes, it says so').toBeVisible()
      await expect.poll(() => sent.length, { timeout: 15_000, message: 'the assist call went out' }).toBe(1)
      expect(sent[0]?.prompt, 'the call carries the prompt').toBe(prompt)
      expect(String(sent[0]?.client_ref || ''), 'and a client_ref').not.toBe('')
      release()
      await expect(ask, 'a refusal').toHaveAttribute('data-state', 'failed', { timeout: 15_000 })
      await expect(ask.locator('[data-testid="ost-assist-error"]'), 'says why').toContainText(REFUSAL)
      for (const b of ['ost-assist-retry', 'ost-assist-edit', 'ost-assist-dismiss']) {
        await expect(ask.locator(`[data-testid="${b}"]`), `the refusal offers ${b.replace('ost-assist-', '')}`).toBeVisible()
      }
      const read = await api.json('GET', `/api/v1/chat/conversations/${conv}/messages?limit=50`, { token: devA.token })
      const posted = (read.body?.messages || []).filter((m: any) => String(m?.body || '').includes(prompt))
      expect(posted.length, 'what A asked is never posted to the room').toBe(0)
      return 'DOCTORED (the suite answers POST .../assist): A\'s request showed to A alone, "writing" while it waited; the ' +
        'call carried the prompt and a client_ref; a 409 said why, with Ask again, Edit and Remove; the room\'s thread ' +
        `(HTTP ${read.status}) holds no line with it`
    })

    await steps.check(AP[3], tier, async () => {
      const read = await api.json('GET', `/api/v1/chat/conversations/${conv}/messages?limit=50`, { token: devA.token })
      const msgs: any[] = read.body?.messages || []
      const base = [...msgs].reverse().find((m) => m?.sender_ptype === 'developer' && String(m?.sender_id) === aId)
      if (!base) throw new Error(`no line of A's own to copy (HTTP ${read.status}, ${msgs.length} lines)`)
      const seq = Math.max(0, ...msgs.map((m) => Number(m?.seq || 0))) + 1
      answer = { ...JSON.parse(JSON.stringify(base)), id: crypto.randomUUID(), seq, sent_with: 'assistant',
                 body: `${PREFIX}: the answer the registry would post (doctored)`, client_ref: String(sent[0]?.client_ref),
                 created_at: new Date().toISOString() }
      await ask.locator('[data-testid="ost-assist-retry"]').click()
      await expect.poll(() => sent.length, { timeout: 15_000, message: 'asked again' }).toBe(2)
      expect(sent[1]?.client_ref, 'asked again with the same client_ref').toBe(sent[0]?.client_ref)
      const mark = page.locator(`[data-testid="ost-by-assistant-${seq}"]`)
      await expect(mark, 'the answer comes below, marked').toBeVisible({ timeout: 15_000 })
      await expect(mark).toContainText('written by your assistant')
      return `DOCTORED: asked again with the same client_ref; the answer (seq ${seq}, a copy of A's own line with sent_with ` +
        '"assistant") came below, marked "written by your assistant"'
    })
  } finally {
    release()
    await page.unroute(STATUS)
    await page.unroute(ASSIST)
  }
  steps.assertChecks()
})
