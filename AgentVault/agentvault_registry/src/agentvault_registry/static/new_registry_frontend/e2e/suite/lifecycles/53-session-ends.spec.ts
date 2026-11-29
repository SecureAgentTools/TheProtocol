/**
 * When the console ends a session, and when it must not (§FESUITE; §FEFRAME W1 and W3, V0502-V0504; §FESUITE V0531).
 * POST /auth/logout bumps the account's token_version, which ends its sessions on every device, so the console may send
 * it for the person's own Sign out and for nothing else. Two failures this guards, both measured before their fixes:
 *   - a page load during a registry restart (the profile read answering 502) signed the person out (V0531: only 401
 *     and 403 say a session is not valid; a read the server could not answer ends nothing);
 *   - an automatic end of the session (a 401 after a refused refresh) sent POST /auth/logout, and so logged the person
 *     out on their phone too (§RELEASEHARDEN D3; since V0502 an automatic end is local).
 * Legs:
 *   1. the profile read answers 502 at a page load (the suite's own answer, in this browser only): the person stays
 *      signed in, on the page, nothing is sent to /auth/logout, and the session works once the server answers again;
 *   2. the session is ended elsewhere (the same account signs in over the API and signs out there): the next page this
 *      console opens ends its session here, says so, lands on the sign-in page, keeps nothing of the session in
 *      storage, and sends nothing to /auth/logout;
 *   3. the person's own Sign out sends POST /auth/logout exactly once.
 * Leg 1 runs in a browser context of its own, off the capture: the capture never forgives a 5xx (support/capture.ts),
 * and this leg answers one on purpose. It checks that page's uncaught errors itself.
 */
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { passReconsentWhenever, registerDeveloper, seedSession, type Developer } from '../support/accounts'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { currentRoute, loginWithForm, openRoute, settle, signedIn, toast } from '../support/ui'

const LOGOUT = /\/api\/v1\/auth\/logout$/
const PROFILE = (u: URL) => u.pathname === '/api/v1/developers/me'

/** Every POST /auth/logout a page sends, as the time it was sent. */
function countLogouts(page: Page): string[] {
  const sent: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && LOGOUT.test(new URL(r.url()).pathname)) sent.push(new Date().toISOString())
  })
  return sent
}

/** The session's entries in either storage, as "<storage> <key>" (presence only, never a value). */
async function sessionEntries(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const keys = ['sovereign_auth_token', 'sovereign_refresh_token', 'sovereign_user', 'user', 'tp_hub_sessions']
    const out: string[] = []
    for (const [store, s] of [['local', localStorage], ['session', sessionStorage]] as Array<[string, Storage]>) {
      for (const k of keys) if (s.getItem(k) !== null) out.push(`${store} ${k}`)
    }
    return out
  })
}

test('session_ends_only_when_the_server_says_so', async ({ page, browser, steps, api, capture }) => {
  test.setTimeout(6 * 60_000)
  const logouts = countLogouts(page)
  const start = capture.checkpoint()

  let created = null as Developer | null
  await steps.run('setup-member', 'ui:developer', async () => {
    created = await registerDeveloper(api, 'session')
    return created.name
  })
  if (!created) throw new Error('the member was not created')
  const member: Developer = created

  await steps.run('sign-in', 'ui:developer', async () => {
    const landed = await loginWithForm(page, member.email, member.password)
    expect(await signedIn(page)).toBe(true)
    await openRoute(page, '/my-agents')
    return `landed on ${landed}, then ${await currentRoute(page)}`
  })

  await steps.run('a-page-load-the-server-could-not-answer-keeps-the-session', 'ui:developer', async () => {
    // a second browser of the same person, with a session of its own (the console restores it at boot)
    const token = await api.login(member.email, member.password)
    const ctx = await browser.newContext({ locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
    try {
      await routeLocalBuild(ctx)
      await seedReturningVisitor(ctx)
      await seedSession(ctx, token)
      const p = await ctx.newPage()
      await passReconsentWhenever(p)
      const own = countLogouts(p)
      const uncaught: string[] = []
      p.on('pageerror', (e) => uncaught.push(String(e).split('\n')[0].slice(0, 160)))
      await openRoute(p, '/my-agents')
      expect(await signedIn(p), 'the restored session (the control)').toBe(true)

      let answered502 = 0
      const restart = async (r: Route) => {
        answered502 += 1
        await r.fulfill({ status: 502, contentType: 'text/html', body: '<html><body><h1>502 Bad Gateway</h1></body></html>' })
      }
      await p.route(PROFILE, restart)
      try {
        await p.reload({ waitUntil: 'domcontentloaded' })
        await settle(p)
        // a sign-out would land on the sign-in page within moments; give it the time to show itself
        await p.waitForFunction(() => location.hash.startsWith('#/login'), undefined, { timeout: 5_000 }).catch(() => {})
      } finally {
        await p.unroute(PROFILE, restart)
      }
      expect(answered502, 'the page load asked for the profile, and met the 502 (the control)').toBeGreaterThan(0)
      expect(await currentRoute(p), 'where the page load left the person').not.toMatch(/^\/login/)
      expect(await signedIn(p), 'signed in after a profile read the server could not answer').toBe(true)
      expect(await sessionEntries(p), 'the session in storage').toContain('session sovereign_auth_token')
      expect(own, 'POST /auth/logout sent because of the 502').toEqual([])

      // the server answers again: the same session goes on
      await openRoute(p, '/settings')
      expect(await signedIn(p), 'signed in once the server answers again').toBe(true)
      expect(uncaught, 'uncaught errors on the page').toEqual([])
      return `${answered502} profile read(s) answered 502: still signed in on ${await currentRoute(p)}, nothing sent to /auth/logout`
    } finally {
      await ctx.close().catch(() => {})
    }
  })

  await steps.run('a-session-ended-elsewhere-ends-here-without-logging-out-everywhere', 'ui:developer', async () => {
    // nothing the page asked so far was refused: the 401s this leg allows are all its own
    expect(capture.since(start), 'refusals before the session was ended on the server').toEqual([])
    capture.allow(/^(GET|POST|PUT|PATCH|DELETE) \/api\/v1\//, 401, 'the session was ended on the server on purpose: its reads answer 401 until the console ends it here')
    const before = logouts.length

    // the same person signs in somewhere else and signs out there: POST /auth/logout ends every session of the account
    const elsewhere = await api.login(member.email, member.password)
    const out = await api.json('POST', '/api/v1/auth/logout', { token: elsewhere })
    expect(out.status, 'the sign-out elsewhere').toBeLessThan(300)

    await openRoute(page, '/settings').catch(() => { /* the end may redirect while the route settles */ })
    await page.waitForFunction(() => location.hash.startsWith('#/login'), undefined, { timeout: 30_000 })
    const said = await toast(page, 'error', /session expired/i)
    expect(await signedIn(page), 'signed in after the server ended the session').toBe(false)
    expect(await sessionEntries(page), 'what is left of the session in storage').toEqual([])
    expect(logouts.slice(before), 'POST /auth/logout sent by the console for an end it did not ask for').toEqual([])
    return `landed on ${await currentRoute(page)} and said "${said.slice(0, 60)}"; nothing sent to /auth/logout`
  })

  await steps.run('own-sign-out-ends-every-session-once', 'ui:developer', async () => {
    await loginWithForm(page, member.email, member.password)
    expect(await signedIn(page)).toBe(true)
    const before = logouts.length
    await page.locator('.sidebar-logout').first().click()
    await page.waitForFunction(() => location.hash.startsWith('#/login'), undefined, { timeout: 20_000 })
    await settle(page)
    expect(await signedIn(page)).toBe(false)
    expect(logouts.length - before, 'POST /auth/logout for one press of Sign out').toBe(1)
    expect(await sessionEntries(page), 'what is left of the session in storage').toEqual([])
    return 'one press, one POST /auth/logout, nothing of the session left'
  })
})
