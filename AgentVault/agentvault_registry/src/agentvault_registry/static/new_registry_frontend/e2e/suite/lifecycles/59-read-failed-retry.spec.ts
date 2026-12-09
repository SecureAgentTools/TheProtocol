/**
 * A failed read's notice reads again when asked (§FESUITE, 2026-10-04). fe/failed-read-not-none put a read-failed notice
 * (components/common/ReadFailedNotice.vue: role alert, "could not be read", Try again) where pages said "none" with
 * every read failed (the census on V0569). The failing-reads sweep sees a notice appear and never clicks. Here each of
 * those pages is opened while every call the registry answers (support/pages.ts REGISTRY_CALL) is answered 502 in the
 * browser; its notice must appear; then the answers are let through and its Try again pressed: the notice must leave,
 * because the read ran again and answered. A page that shows no notice (an image before the branch, or a page that
 * claims nothing because it never asked: no agent known) reads NOT MEASURED, and says which.
 *
 * A page case may name an `open` step (a notice behind a click: /leaderboard's Evals tab, an agent profile's Evals tab)
 * and a narrower failing scope (`failOnly`): an agent profile draws its tabs from reads that must answer, so only the read
 * under test fails there. The swallow census (2026-10-04) added AdminFx (parked routes, swaps, routes) and the evals tabs.
 */
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import type { Steps, Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { READ_FAILED, currentRoute, hashTo, openRoute } from '../support/ui'
import { REGISTRY_CALL, type Audience } from '../support/pages'

/** One page to open while its reads fail: a path, or a path with a step that reaches the notice and a narrower scope. */
interface PageCase {
  path: string
  /** the row's name when the path carries an id */
  label?: string
  /** reaches the notice once the page is open (a tab behind a click) */
  open?: (page: Page) => Promise<void>
  /** fail only these calls (default: every call the registry answers) */
  failOnly?: RegExp
  /** a claim the page must not draw while its notice says the read failed (counted once, after the notice's wait):
   *  /agora/listings drew "0 MARKETS LIVE" above "The markets could not be read just now." (fe/agora-listings-live-count) */
  mustNotSay?: RegExp
}
type PageEntry = string | PageCase

const openLeaderboardEvals = async (page: Page) => { await page.locator('.lb-modetab', { hasText: 'Evals' }).click() }
const openProfileEvals = async (page: Page) => { await page.getByRole('tab', { name: 'Evals' }).click() }
const EVALS_CALL = /^\/api\/v1\/evals\//
/** an agent's attestation list (the page's agent comes from the agent list, which must answer) */
const ATTESTATIONS_CALL = /^\/api\/v1\/agents\/by-did\/[^/]+\/attestations/

/** The pages the census and its fixes name, per audience (fe/failed-read-not-none 8ff277ec .. fc2e3b2f, fe/failed-read-2). */
const PAGES: Record<Audience, PageEntry[]> = {
  visitor: [{ path: '/agora/listings', mustNotSay: /^\s*0 MARKETS? LIVE\s*$/ }, { path: '/leaderboard', label: '/leaderboard (Evals)', open: openLeaderboardEvals }],
  member: ['/agora', { path: '/attestations', label: '/attestations (its list)', failOnly: ATTESTATIONS_CALL }, '/bundles', '/cockpit', '/disputes', '/flare-manager', '/organization', '/pocket-frame',
    '/senate', '/support', '/webhooks'],
  admin: ['/admin/chatdesk', '/admin/fiat-ops', '/admin/forensics', '/admin/fx', '/admin/mcp-tester',
    // V0577 (09): the AGORA command header, the jurisdiction sections, the pending enforcement queue, the moderation queue, CI/CD
    '/admin/agora', '/admin/jurisdiction', '/admin/enforcement', '/admin/marketplace', '/admin/cicd'],
}
const QUIET: Record<Audience, string> = { visitor: '/contact', member: '/api-keys', admin: '/api-keys' }
const CRASH = /^(Global error|Vue error)\b|\b(TypeError|ReferenceError|RangeError|SyntaxError)\b/
const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and its one retry (2 s later) failed; the organizations read waits 5 s for the profile */
const NOTICE_MS = 12_000

async function retrySweep(page: Page, steps: Steps, capture: Capture, audience: Audience, tier: Tier,
  extra: PageCase[] = []): Promise<void> {
  const origin = new URL(BASE_URL).origin
  let failing: RegExp | null = null   // while set, the calls it matches are answered 502
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const handler = async (route: Route) => {
    if (!failing || !failing.test(new URL(route.request().url()).pathname)) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  // what a page logs of a failure it handles is expected while every read fails; a crash is read per page below
  capture.allowConsole(/[\s\S]*/, 'this lifecycle fails every read on purpose; it reads crashes per page')
  await page.route(match, handler)
  const quiet = QUIET[audience]
  try {
    await openRoute(page, quiet)
    for (const entry of [...PAGES[audience], ...extra]) {
      const c: PageCase = typeof entry === 'string' ? { path: entry } : entry
      const path = c.path
      const name = c.label || path
      let shown = 0
      let at = ''
      let err = ''
      let claimed = 0
      const cp = capture.checkpoint()
      try {
        if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
        failing = c.failOnly || REGISTRY_CALL
        await hashTo(page, path)
        if (c.open) {
          // the primary reads of a narrowed page answer: let them land before reaching for the tab
          if (c.failOnly) await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => { /* a busy page still opens */ })
          await c.open(page)
        }
        const notice = page.locator(READ_FAILED)
        await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* counted below */ })
        shown = await notice.count()
        at = await currentRoute(page)
        // once, after the notice's bounded wait: a claim drawn over the failed read (never a retrying absence)
        if (c.mustNotSay && shown) claimed = await page.getByText(c.mustNotSay).count()
      } catch (e) {
        err = String((e as Error)?.message || e).slice(0, 200)
      } finally {
        failing = null
      }
      const crashes = [...capture.pageErrors.slice(cp.pageErrors).map((e) => `uncaught ${e.text}`),
        ...capture.consoleErrors.slice(cp.consoleErrors).map((c) => c.text).filter((t) => CRASH.test(t))]
      if (err || crashes.length) {
        await steps.check(`retry${name}`, tier, async () => { throw new Error(err || `it crashed while its reads failed: ${crashes.slice(0, 2).join(' | ')}`) })
        continue
      }
      if (at !== path) {
        steps.notMeasured(`retry${name}`, tier, `the console showed ${at || 'nothing'} while the reads failed (a guard): no notice to press here`)
        continue
      }
      if (!shown) {
        steps.notMeasured(`retry${name}`, tier, 'no read-failed notice here: a console before fe/failed-read-not-none (or fe/failed-read-2 for AdminFx and the evals tabs), or a page that never asked (no agent known) and so claims nothing')
        continue
      }
      await steps.check(`retry${name}`, tier, async () => {
        if (c.mustNotSay) expect(claimed, `it drew ${c.mustNotSay} over the read that failed`).toBe(0)
        // the answers let through: every Try again on the page reads again (a page can carry two notices of one read,
        // and the FX desk up to six panels that each read their own)
        const retry = page.locator('[data-testid="read-failed-retry"]:visible')
        let pressed = 0
        for (let i = 0; i < 8 && (await retry.count()) > 0; i++) {
          await retry.first().click()
          pressed += 1
          await page.waitForTimeout(1500)
        }
        expect(pressed, 'the notice offers Try again').toBeGreaterThan(0)
        await expect(page.locator(READ_FAILED), 'Try again read again and the read answered: the notice left')
          .toHaveCount(0, { timeout: 20_000 })
        return `${shown} notice(s) while every read failed; ${pressed} Try again pressed with the answers let through: the notice left`
      })
    }
  } finally {
    failing = null
    await page.unroute(match, handler)
  }
}

test('read_failed_retry_visitor', async ({ page, steps, capture }) => {
  test.setTimeout(5 * 60_000)
  await retrySweep(page, steps, capture, 'visitor', 'ui:public')
  steps.assertChecks()
})

test('read_failed_retry_member', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(10 * 60_000)
  const dev = await registerDeveloper(api, 'retrymember')
  const agent = await createAgentApi(api, dev, 'retry-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  // the agent's own profile: its tabs come from reads that answer; only the evals read fails
  const profile: PageCase = { path: `/agent-profile/${agent.did}`, label: '/agent-profile/:did (Evals)', open: openProfileEvals, failOnly: EVALS_CALL }
  await retrySweep(page, steps, capture, 'member', 'ui:developer', [profile])
  steps.assertChecks()
})

test('read_failed_retry_admin', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // the shared frame admin: logged in over the API, never signed out (a sign-out a failing page asks for never leaves
  // the browser: it is answered 502 like every other call)
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  await retrySweep(page, steps, capture, 'admin', 'ui:admin')
  steps.assertChecks()
})
