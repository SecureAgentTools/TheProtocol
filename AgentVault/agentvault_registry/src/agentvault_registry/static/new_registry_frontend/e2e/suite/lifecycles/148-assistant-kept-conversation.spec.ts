/**
 * The assistant keeps its conversation for the browser session (§FESUITE V0654, order (at) gwo_a4be529fdaa3e5f38143606e;
 * the screens: (ar) gwo_6a3d3f679899629bf1b4542d, AgentVault v0654/chat-assistant 59d303cb6 and 3e2998780; his report in
 * the sessions' room, seq 1083: the Pocket assistant's conversation was gone when he came back; the request seq 1091: "I
 * approve session history with Claude assistant").
 *
 * assistant_keeps_its_conversation @phone, a throwaway developer signed in, on Commands (the deterministic brain every
 * console has: no model and no bridge, so this runs on any frame):
 *   - "help" is answered; the conversation is still there after a move in the app (/pocket/home and back) and after a
 *     reload, and this tab's session storage holds it (tp_assistant_conv)
 *   - Clear empties it, also over a reload; asked again, a sign-out (the auth store's logout, what Sign out runs: 53
 *     presses the button itself) removes it
 *   - desktop: the bridge's dock shares the one conversation: NOT MEASURED here, named (the dock lives in /bridge, a
 *     WebGL view the suite never opens, support/pages.ts NOT_DRIVEN); the two surfaces are useAssistantBrains'
 *     history test's ("two surfaces")
 * Personal-assistant brains (Claude through the bridge, a key of one's own) are not asked: neither is on a sandbox.
 * NOT MEASURED where the console predates V0654.
 */
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { deployedConsoleAtLeast } from '../support/env'
import { hashTo, openRoute, pinia, settle } from '../support/ui'

const KEEP = ['the-conversation-stays-across-a-move-and-a-reload', 'clear-empties-it-and-a-sign-out-removes-it']
const DOCK = 'the-desktop-dock-shares-the-one-conversation'
const NOT_654 = 'is not on this console: before V0654 (order (ar)) '

test('assistant_keeps_its_conversation @phone', async ({ page, context, steps, api, capture }, testInfo) => {
  test.setTimeout(5 * 60_000)
  const phone = testInfo.project.name === 'phone'
  const tier = 'ui:developer'
  if (!deployedConsoleAtLeast(654)) {
    const why = `the kept conversation ${NOT_654}leaving the assistant's page dropped it`
    for (const s of KEEP) steps.notMeasured(s, tier, why)
    if (!phone) steps.notMeasured(DOCK, tier, why)
    return
  }
  const dev = await registerDeveloper(api, 'assist')
  await seedSession(context, dev.token)
  const input = page.locator('[data-testid="pa-input"]')
  const lines = page.locator('[data-testid="pa-feed"] .pa-msg')
  const answers = page.locator('[data-testid="pa-feed"] .pa-msg.assistant')
  /** what this tab keeps: the stored conversation's length, -1 when nothing is stored, -2 when it is not a list */
  const stored = () => page.evaluate(() => {
    try {
      const v = JSON.parse(sessionStorage.getItem('tp_assistant_conv') || 'null')
      return Array.isArray(v) ? v.length : v === null ? -1 : -2
    } catch { return -2 }
  })
  const ask = async (text: string) => {
    const before = await answers.count()
    await input.fill(text)
    await page.locator('[data-testid="pa-send"]').click()
    await expect.poll(() => answers.count(), { message: 'Commands answered', timeout: 15_000 }).toBeGreaterThan(before)
    return ((await answers.last().innerText()) || '').replace(/\s+/g, ' ').trim()
  }

  await steps.check(KEEP[0], tier, async () => {
    await openRoute(page, '/pocket/assistant')
    await expect(input, 'the assistant opens').toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(page.locator('[data-testid="pa-brain-note"]'), 'on Commands, the default')
      .toContainText(/Deterministic commands/)
    await expect(lines, 'a fresh session starts empty').toHaveCount(0)
    const said = await ask('help')
    expect(said, 'Commands lists what it can do').toMatch(/I can:/)
    const n = await lines.count()
    await hashTo(page, '/pocket/home')                         // a move in the app, not a page load
    await settle(page)
    await hashTo(page, '/pocket/assistant')
    await expect(answers.last(), 'back on the assistant: the answer is there').toContainText(/I can:/, { timeout: 15_000 })
    expect(await lines.count(), 'every line came back after a move').toBe(n)
    await page.reload()
    await expect(input).toBeVisible({ timeout: 30_000 })
    await expect(answers.last(), 'after a reload: still there').toContainText(/I can:/, { timeout: 15_000 })
    expect(await lines.count(), 'every line came back after a reload').toBe(n)
    const kept = await stored()
    expect(kept, 'kept in this tab\'s session storage (tp_assistant_conv)').toBeGreaterThanOrEqual(2)
    return `${phone ? 'phone' : 'desktop'}: "help" answered (${JSON.stringify(said.slice(0, 50))}); ${n} lines back after ` +
      `a move to /pocket/home and after a reload; the tab keeps ${kept}`
  })

  await steps.check(KEEP[1], tier, async () => {
    await page.locator('[data-testid="pa-clear"]').click()
    await expect(lines, 'Clear empties it').toHaveCount(0, { timeout: 10_000 })
    const cleared = await stored()
    expect(cleared, 'the tab keeps nothing of it (an empty conversation or none)').toBeLessThanOrEqual(0)
    expect(cleared, 'what the tab keeps is a conversation or nothing').not.toBe(-2)
    await page.reload()
    await expect(input).toBeVisible({ timeout: 30_000 })
    await settle(page)
    await expect(lines, 'still empty after a reload').toHaveCount(0)
    await ask('help')
    const before = await stored()
    expect(before, 'asked again, the tab keeps it').toBeGreaterThanOrEqual(2)
    capture.allow(/^(GET|POST|PUT|PATCH|DELETE) \/api\/v1\//, 401,
      'signed out on purpose: the console\'s reads that were under way answer 401 once the session has ended')
    await pinia(page, 'auth', async (store: any) => { await store.logout() })
    await expect.poll(stored, { timeout: 10_000, message: 'a sign-out removes it' }).toBe(-1)
    return `Clear: no line, the tab kept ${cleared}, still empty after a reload; asked again (${before} kept), a ` +
      'sign-out removed it'
  })

  if (!phone) {
    steps.notMeasured(DOCK, tier, 'the bridge\'s dock lives in /bridge, a WebGL view the suite never opens ' +
      '(support/pages.ts NOT_DRIVEN); that Pocket and the dock share one conversation is useAssistantBrains\' history ' +
      'test\'s ("two surfaces")')
  }
  steps.assertChecks()
})
