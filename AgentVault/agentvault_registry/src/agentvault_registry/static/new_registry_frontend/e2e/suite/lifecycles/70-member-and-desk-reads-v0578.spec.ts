/**
 * The registration form, Pocket's My agents, and the admin settlements and treasury desks say a failed read failed
 * (§FESUITE, 2026-10-05; agentvault2-b2, the V0578 batch). A few browser-visible cases of b2's 19 V0578 branches; the
 * rest are held by their component tests.
 *
 * Only the page's own reads are answered 502 (marked injected). The claims V0577 drew:
 *  - /register: the invite field said "(required for beta access)" over a registration-config read that failed (and
 *    before it answered), on frames that register without an invite;
 *  - Pocket → My agents: a fleet search the registry did not answer said 'No agents match "…"' (the error line never
 *    showed);
 *  - the settlements desk (admin): after a filter change whose read failed, the earlier filter's rows (or its "No
 *    settlements match this filter.") under the new filter's chip;
 *  - the treasury desk (admin): after a period change whose read failed, the earlier period's figures under the new
 *    period's button (the frame switch has the same fix; it needs a connected sibling frame, so the period is driven).
 * Each case collects what it saw and asserts once, so a red run names every claim. A run with no admin reads the admin
 * cases NOT MEASURED. Red on V0577 by design; green on the V0578 batch (agentvault2-b2's fe/register-invite-rule,
 * fe/pocket-agents-search-read, fe/settlements-filter-read, fe/treasury-frame-read).
 */
import type { Locator, Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { registerDeveloper, seedSession, passReconsentWhenever } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { hashTo, openRoute, settle } from '../support/ui'
import { guardOverlays } from '../support/overlays'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000

/** Answer the GETs `pick` names 502 (marked as injected) until the returned function lets them through. */
async function failWhen(page: Page, pick: (u: URL) => boolean): Promise<() => Promise<void>> {
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (req.method() === 'GET' && u.origin === origin && pick(u)) {
      return route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
    }
    return route.fallback()
  }
  await page.route('**/api/v1/**', handler)
  return async () => { await page.unroute('**/api/v1/**', handler) }
}

async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

test('member_and_desk_reads_v0578', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to fetch|registry-config/, 'this lifecycle answers some reads 502 on purpose')

  // ── public: the registration form, in a context that never held a session ──
  await steps.check('register-invite-rule-unread', 'ui:public', async () => {
    const pub = await context.browser()!.newContext({ locale: 'en' }).then((c) => c.newPage())
    await routeLocalBuild(pub.context())   // a context of its own serves the build under test too
    const seen: string[] = []
    const letThrough = await failWhen(pub, (u) => u.pathname === '/api/v1/auth/registration-config')
    try {
      await openRoute(pub, '/register')
      await pub.locator('form.nc-form').waitFor({ state: 'visible', timeout: 20_000 })
      await pub.waitForTimeout(2_000)   // the config read has failed by now (a plain fetch: no retry)
      if (await pub.getByText('(required for beta access)').count()) seen.push('"(required for beta access)" over a registration-config read that failed')
    } finally {
      await letThrough()
      await pub.context().close()
    }
    expect(seen, 'V0577 drew this over a failed read').toEqual([])
    return 'the invite field is not called required over a registration-config read that failed'
  })

  // ── developer: Pocket's My agents ──
  const dev = await registerDeveloper(api, 'v0578b2')
  await seedSession(context, dev.token)
  await steps.check('pocket-agents-search-failed', 'ui:developer', async () => {
    await openRoute(page, '/contact')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await settle(page)
    await hashTo(page, '/pocket/agents')
    await page.locator('.pg-search input').waitFor({ state: 'visible', timeout: 20_000 })
    await page.locator('.pg-skel').first().waitFor({ state: 'detached', timeout: 20_000 }).catch(() => {})
    const seen: string[] = []
    const term = `zeta-${Date.now().toString(36)}`
    const letThrough = await failWhen(page, (u) => u.pathname === '/api/v1/developers/me/agents' && u.searchParams.get('q') === term)
    try {
      await page.locator('.pg-search input').fill(term)
      await noticeOrTimeout(page.locator('[data-testid="pg-err"]'))
      if (await page.getByText(/No agents match/).count()) seen.push('"No agents match" over a fleet search that failed')
      if (!(await page.locator('[data-testid="pg-err"]').count())) seen.push('no word that the search failed')
    } finally {
      await letThrough()
    }
    expect(seen, 'V0577 drew this over a failed search').toEqual([])
    return 'a fleet search the registry did not answer says so, never "No agents match"'
  })

  // ── admin: the settlements and treasury desks ──
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('settlements-filter-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    steps.notMeasured('treasury-period-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
  } else {
    // the shared frame admin: logged in over the API, never signed out; one document, no reload
    const token = await api.login(admin.email, admin.password)
    // V0670 70-V3: an admin context made here (browser.newContext) is not the fixture's, so it did not carry the suite's overlay guard and the Contributor
    // track's unlock celebration (the shared admin holds 44 unlocks) covered the page and took the next click: three 20 s timeouts (fes-20261120T032006Z-5364).
    // The guard is the product-honest one (it presses Close, a person's own path) and says so in the run's page-clean row.
    const admContext = await context.browser()!.newContext({ locale: 'en' })
    await guardOverlays(admContext, (what) => { test.info().annotations.push({ type: 'overlay-dismissed', description: what }) })
    const admPage = await admContext.newPage()
    await routeLocalBuild(admPage.context())   // a context of its own serves the build under test too
    await seedReturningVisitor(admPage.context())   // the admin's device has seen its unlocks (V0665's celebration covers an unseen device)
    await seedSession(admPage.context(), token)
    await passReconsentWhenever(admPage)
    await openRoute(admPage, '/api-keys')

    await steps.check('settlements-filter-failed', 'ui:admin', async () => {
      await hashTo(admPage, '/admin/settlements')
      await admPage.locator('.as-stat-card, .as-center').first().waitFor({ state: 'visible', timeout: 20_000 })
      await admPage.locator('.as-stat-card').first().waitFor({ state: 'visible', timeout: 20_000 })
      const seen: string[] = []
      const letThrough = await failWhen(admPage, (u) =>
        u.pathname === '/api/v1/federation/disputes/settlements' && u.searchParams.get('status_filter') === 'EXPIRED')
      try {
        await admPage.locator('.as-chip-btn', { hasText: 'Expired' }).click()
        await noticeOrTimeout(admPage.locator('.as-error-text'))
        if (await admPage.locator('.as-feed-row').count()) seen.push('the "All" rows under the "Expired" chip after its read failed')
        if (await admPage.getByText('No settlements match this filter.').count()) seen.push('"No settlements match this filter." for "Expired" over a read that failed')
        if (!(await admPage.locator('.as-error-text').count())) seen.push('no word that the "Expired" read failed')
      } finally {
        await letThrough()
      }
      expect(seen, 'V0577 drew these after a failed filter change').toEqual([])
      return "a filter change whose read failed shows the error, never the earlier filter's list"
    })

    await steps.check('treasury-period-failed', 'ui:admin', async () => {
      await hashTo(admPage, '/admin/treasury')
      const stats = admPage.locator('[data-tour="treasury-stats"]')
      await stats.waitFor({ state: 'visible', timeout: 30_000 })
      const seen: string[] = []
      const letThrough = await failWhen(admPage, (u) =>
        u.pathname === '/api/v1/admin/treasury/aggregate' && u.searchParams.get('period') === '30d')
      try {
        await admPage.locator('.at-period-btn').nth(2).click()   // 24h · 7d · 30d · all
        await noticeOrTimeout(admPage.locator('.at-error-text'))
        if (await stats.count()) seen.push("the earlier period's treasury figures under the 30-day button after its read failed")
        if (!(await admPage.locator('.at-error-text').count())) seen.push('no word that the 30-day read failed')
      } finally {
        await letThrough()
      }
      expect(seen, 'V0577 drew these after a failed period change').toEqual([])
      return "a period change whose read failed shows the error, never the earlier period's figures"
    })
    await admPage.context().close()
  }

  steps.assertChecks()
})
