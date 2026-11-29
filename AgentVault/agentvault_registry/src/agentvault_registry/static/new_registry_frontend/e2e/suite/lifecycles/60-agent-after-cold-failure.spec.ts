/**
 * The agent a person chose comes back with the registry (§FESUITE, 2026-10-04). sweeps/recovery on V0571 and V0572
 * (fes-20261004T164348Z-ba7a, fes-20261004T184044Z-fa6d) met a member whose console booted while every registry call
 * failed: once the answers were back, Mission Control still said "Select an agent in the top-right …" and /senate (which
 * needs an agent) sent the person away, while a fresh load acted as the saved agent and opened /senate. The saved choice
 * survives (the store forgets it only when the registry REFUSES the secret); what is missing is the second try.
 * A developer with ONE agent (saved as the active one): a fresh load first, as the reference; then a cold load in a new
 * document with every call the registry answers answered 502 for 6 s; then the answers come back and the person stays:
 *   - the console acts as the saved agent again by itself (the switcher shows the agent, the hint is gone): bounded;
 *   - a page that needs the agent opens (no picker asking for an agent already chosen).
 * If the fresh load cannot act as the agent at all, the rest is NOT MEASURED (nothing to come back to).
 */
import type { Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { currentRoute, hashTo, openRoute } from '../support/ui'
import { REGISTRY_CALL } from '../support/pages'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** How long the cold load fails, and how long the console may take to come back by itself once the answers are back. */
const FAIL_MS = 6000
const BACK_MS = 25_000

test('saved_agent_returns_after_a_cold_failure', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'agentback')
  const agent = await createAgentApi(api, dev, 'agentback')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const origin = new URL(BASE_URL).origin
  let failing = false
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const handler = async (route: Route) => {
    if (!failing) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  // a cold console logs the failures it handles while every call fails; the steps read what a person sees
  capture.allowConsole(/[\s\S]*/, 'this lifecycle boots the console while every read fails, on purpose')
  await page.route(match, handler)
  const acting = page.locator('.as-trigger .as-avatar')
  const hint = page.locator('.mc-fleet-hint')
  let reference = false

  await steps.check('a-fresh-load-acts-as-the-saved-agent', 'ui:developer', async () => {
    await openRoute(page, '/mission-control')
    await expect(acting, 'the switcher shows the saved agent').toBeVisible({ timeout: 30_000 })
    await expect(hint, 'no "select an agent" hint').toHaveCount(0, { timeout: 10_000 })
    reference = true
    return `a fresh load acts as ${agent.did.slice(-12)}`
  })
  if (!reference) {
    steps.notMeasured('the-saved-agent-comes-back-in-place', 'ui:developer', 'a fresh load could not act as the agent: nothing to come back to')
    steps.notMeasured('a-page-that-needs-the-agent-opens', 'ui:developer', 'a fresh load could not act as the agent')
    steps.assertChecks()
    return
  }

  // a cold load in a new document (nothing in memory) while every call the registry answers fails
  failing = true
  try {
    await page.goto('about:blank')
    await openRoute(page, '/mission-control').catch(() => { /* the console may show little while it cannot read */ })
    await page.waitForTimeout(FAIL_MS)
  } finally {
    failing = false
  }

  await steps.check('the-saved-agent-comes-back-in-place', 'ui:developer', async () => {
    // the person stays on the page: the console must try the saved agent again by itself (a bound, never a mask: it
    // ends on either outcome)
    await expect(acting, `the switcher shows the saved agent again within ${BACK_MS / 1000} s`).toBeVisible({ timeout: BACK_MS })
    await expect(hint, 'the "select an agent" hint is gone').toHaveCount(0, { timeout: 5_000 })
    return 'the console acts as the saved agent again, without a reload'
  })

  await steps.check('a-page-that-needs-the-agent-opens', 'ui:developer', async () => {
    await hashTo(page, '/senate').catch(() => '')
    await expect.poll(() => currentRoute(page), { timeout: 15_000, message: 'the console opened /senate' }).toBe('/senate')
    return '/senate opened: no picker asked for an agent already chosen'
  })
  steps.assertChecks()
})

/**
 * The same person, the same choice, a narrower outage (§FESUITE, 2026-10-05, agentvault2-b2): the agent list answers and
 * only the agent's own sign-in does not. An agent a person owns signs in through their session (POST
 * /developers/me/agents/{did}/session-token) and needs no secret saved in the browser; on V0573 that road recorded no
 * reason when it got no answer, so the store's second try (armed only on a recorded reason) never came: one failure, the
 * API client's single 5xx retry 2 s later, then nothing until a reload. Red on V0573 by design; fe/agent-reselect-storetest
 * 5ec6cbcc records the reason. The sign-in answers 502 for FAIL_MS from its first failure, so the client's own retry
 * fails too and the console's return can only come from the store.
 */
test('saved_owned_agent_returns_after_its_sign_in_failed', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(6 * 60_000)
  const dev = await registerDeveloper(api, 'agentown')
  const agent = await createAgentApi(api, dev, 'agentown')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const origin = new URL(BASE_URL).origin
  const SIGN_IN = /\/developers\/me\/agents\/[^/]+\/session-token$/
  const isSignIn = (u: URL) => u.origin === origin && SIGN_IN.test(u.pathname)
  // every owner sign-in the page sends (ms since the cold load began), and the window the injected failures cover
  const signIns: number[] = []
  let t0 = Date.now()
  let failing = false
  let failUntil = 0
  let failed = 0
  page.on('request', (r) => {
    try { if (r.method() === 'POST' && isSignIn(new URL(r.url()))) signIns.push(Date.now() - t0) } catch { /* not a URL */ }
  })
  const handler = async (route: Route) => {
    if (!failing || route.request().method() !== 'POST') return route.fallback()
    const now = Date.now()
    if (!failUntil) failUntil = now + FAIL_MS
    if (now >= failUntil) return route.fallback()
    failed += 1
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  capture.allowConsole(/[\s\S]*/, 'this lifecycle fails the agent sign-in on purpose; the steps read what a person sees')
  await page.route(isSignIn, handler)
  const acting = page.locator('.as-trigger .as-avatar')
  const hint = page.locator('.mc-fleet-hint')
  let reference = false

  await steps.check('a-fresh-load-acts-as-the-owned-agent', 'ui:developer', async () => {
    await openRoute(page, '/mission-control')
    await expect(acting, 'the switcher shows the saved agent').toBeVisible({ timeout: 30_000 })
    await expect(hint, 'no "select an agent" hint').toHaveCount(0, { timeout: 10_000 })
    // the road this lifecycle measures: the owner sign-in (no saved secret in this browser)
    if (!signIns.length) throw new Error('the console acted as the agent without the owner sign-in: not the road measured here')
    reference = true
    return `a fresh load acts as ${agent.did.slice(-12)} through the owner sign-in`
  })
  if (!reference) {
    steps.notMeasured('the-owned-agent-comes-back-in-place', 'ui:developer', 'a fresh load could not act as the agent through the owner sign-in')
    steps.notMeasured('a-page-that-needs-the-owned-agent-opens', 'ui:developer', 'a fresh load could not act as the agent')
    steps.assertChecks()
    return
  }

  // a cold load in a new document: the list answers, the sign-in answers 502 from its first attempt for FAIL_MS
  signIns.length = 0
  t0 = Date.now()
  failing = true
  try {
    await page.goto('about:blank')
    await openRoute(page, '/mission-control').catch(() => { /* the page renders; only the sign-in fails */ })
    await expect.poll(() => failUntil > 0 && Date.now() >= failUntil, {
      timeout: 30_000, message: 'the cold load tried the owner sign-in and the failure window passed',
    }).toBe(true)
  } finally {
    failing = false
  }
  const windowEnd = failUntil - t0

  await steps.check('the-owned-agent-comes-back-in-place', 'ui:developer', async () => {
    try {
      await expect(acting, `the switcher shows the saved agent again within ${BACK_MS / 1000} s`).toBeVisible({ timeout: BACK_MS })
    } catch {
      const after = signIns.filter((ms) => ms >= windowEnd).length
      throw new Error(`the console did not act as the saved agent again within ${BACK_MS / 1000} s of the sign-in answering: `
        + `${failed} sign-in(s) answered 502 in the window, ${after} tried after it`)
    }
    await expect(hint, 'the "select an agent" hint is gone').toHaveCount(0, { timeout: 5_000 })
    const after = signIns.filter((ms) => ms >= windowEnd).length
    return `the console acts as the saved agent again, without a reload (${failed} sign-in(s) failed, ${after} after the window)`
  })

  await steps.check('a-page-that-needs-the-owned-agent-opens', 'ui:developer', async () => {
    await hashTo(page, '/senate').catch(() => '')
    await expect.poll(() => currentRoute(page), { timeout: 15_000, message: 'the console opened /senate' }).toBe('/senate')
    return '/senate opened: no picker asked for an agent already chosen'
  })
  steps.assertChecks()
})
