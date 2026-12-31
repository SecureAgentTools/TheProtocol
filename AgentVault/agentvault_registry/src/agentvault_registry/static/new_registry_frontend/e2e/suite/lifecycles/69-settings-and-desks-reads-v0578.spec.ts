/**
 * Pocket → More, the OurChat list and its Find sheet, Settings' place search, the admin FX desk and webhooks console, and
 * the public operator page say a failed read failed (§FESUITE, 2026-10-05; agentvault2-09, the V0578 batch).
 *
 * Only the page's own reads are answered 502 (marked injected), or dropped where the claim appeared only when nothing
 * answered (the handle lookup). The claims V0577 drew:
 *  - Pocket → More: the handle "not claimed — you are unreachable by name", Pulse "off — your profile shows no activity",
 *    Away "off — nobody answers for you", contact terms "open to anyone"; and the terms' Save PUT "open" over the policy
 *    nobody read (this lifecycle sets it to "contacts" first and reads it back);
 *  - the OurChat list: no Requests badge over a failed requests read, no unread count on the Protocol row over a failed
 *    count read, and "Pick one to start" over starter agents nobody read;
 *  - Find → By handle: "No account carries the handle" when the lookup got no answer at all;
 *  - Settings → Location: a failed place search drew nothing, exactly like an answered empty one;
 *  - the FX desk (admin): "Cross-frame audit not exposed on this frame" over a failed read, and Route Operations and
 *    Keepers vanished;
 *  - the webhooks console (admin): after a period switch whose read failed, the previous period's figures under the new
 *    period's button;
 *  - the public operator page: its counts at '…' for good after a failed registry-config read.
 * Each case collects what it saw and asserts once, so a red run names every claim. A run with no admin reads the admin
 * cases NOT MEASURED. Red on V0577 by design; green on the V0578 batch (agentvault2-09's fe/pocket-more-reads,
 * fe/ourchat-requests-cast-read, fe/ourchat-handle-lookup-read, fe/settings-place-search, fe/fx-desk-panels-read,
 * fe/webhooks-period-read, fe/operator-page-counts-unread).
 */
import type { Locator, Page, Request, Route } from '@playwright/test'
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
const failReads = (page: Page, pattern: RegExp) => failWhen(page, (u) => pattern.test(u.pathname))

async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

async function freshQuietPage(page: Page, route = '/contact'): Promise<void> {
  await openRoute(page, route)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

test('settings_and_desks_reads_v0578', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  capture.allow(/GET \/api\/v1\/chat\/handles\/fesuite-nobody-/, 404, 'the answered lookup of a handle nobody carries: the 404 this lifecycle reads')
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to fetch|registry-config/, 'this lifecycle answers some reads 502 on purpose and drops one lookup')

  const dev = await registerDeveloper(api, 'v0578reads')
  const set = await api.json('PUT', '/api/v1/chat/contact-policy/me', { token: dev.token, body: { policy: 'contacts' } })
  await seedSession(context, dev.token)

  if (set.status >= 300) {
    steps.notMeasured('pocket-more-reads-failed', 'ui:developer', `the contact policy could not be set first (HTTP ${set.status}): nothing to write over`)
  } else {
    await steps.check('pocket-more-reads-failed', 'ui:developer', async () => {
      await freshQuietPage(page)
      const puts: string[] = []
      const onReq = (r: Request) => {
        if (r.method() === 'PUT' && /\/api\/v1\/chat\/contact-policy\/me$/.test(new URL(r.url()).pathname)) puts.push(r.url())
      }
      page.on('request', onReq)
      const seen: string[] = []
      const letThrough = await failReads(page, /^\/api\/v1\/(chat\/(pulse|handles|contact-policy)\/me|developers\/me\/prefs\/pocket\.away)$/)
      try {
        await hashTo(page, '/pocket/ourchat')
        await page.locator('[data-testid="os-you-settings"]').click()
        await noticeOrTimeout(page.locator('[data-testid="pm-pulse-unread"]'))
        for (const claim of [/not claimed — you are unreachable by name/, /off — your profile shows no activity/,
          /off — nobody answers for you/, /open to anyone/]) {
          if (await page.getByText(claim).count()) seen.push(`drew ${claim} over a failed read`)
        }
        await page.locator('[data-testid="pm-terms"]').click()
        const save = page.locator('[data-testid="pm-terms-save"]')
        await save.waitFor({ state: 'visible', timeout: 10_000 })
        if (await save.isEnabled()) await save.click()
        await page.waitForTimeout(1_500)
      } finally {
        await letThrough()
        page.off('request', onReq)
      }
      if (puts.length) seen.push(`the terms' Save sent ${puts.length} PUT over a policy nobody read`)
      const back = await api.json('GET', '/api/v1/chat/contact-policy/me', { token: dev.token })
      if (back.body?.policy !== 'contacts') seen.push(`the stored policy is now ${JSON.stringify(back.body?.policy)}, not "contacts"`)
      expect(seen, 'V0577 drew these over failed reads and wrote over the terms').toEqual([])
      await page.locator('[data-testid="pm-terms-unread"] [data-testid="read-failed-retry"]').click()
      await expect(page.locator('[data-testid="pm-terms"] .pm-val'), 'Try again read the terms').toContainText(/contacts only/, { timeout: 15_000 })
      return 'no "not claimed", "off" or "open to anyone" over failed reads, nothing written; Try again read the terms'
    })
  }

  await steps.check('ourchat-list-side-reads-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const seen: string[] = []
    const letThrough = await failWhen(page, (u) =>
      (u.pathname === '/api/v1/chat/conversations' && u.searchParams.get('state') === 'requests')
      || u.pathname === '/api/v1/agent-cards/discover' || u.pathname === '/api/v1/notifications/unread-count'
      || u.pathname === '/api/v1/chat/unread-count')   // 91-CO: the Requests number comes from here first
    try {
      await hashTo(page, '/pocket/ourchat')
      await noticeOrTimeout(page.locator('[data-testid="os-cast-unread"]'))
      if (!(await page.locator('[data-testid="os-req-count-unread"]').count())) seen.push('the Requests badge said nothing over a failed requests read')
      if (!(await page.locator('[data-testid="os-protocol-unread-unknown"]').count())) seen.push('the Protocol row said nothing over a failed unread count')
      if (!(await page.locator('[data-testid="os-cast-unread"]').count())) seen.push('"Pick one to start" over starter agents nobody read, with no notice')
    } finally {
      await letThrough()
    }
    expect(seen, 'V0577 said nothing about these failed reads').toEqual([])
    await page.locator('[data-testid="os-cast-unread"] [data-testid="read-failed-retry"]').click()
    await expect(page.locator('[data-testid="os-cast-unread"]'), 'Try again read the starters').toHaveCount(0, { timeout: 15_000 })
    return 'the Requests badge and the Protocol count say "—" over failed reads; the starters say their read failed'
  })

  await steps.check('handle-lookup-no-answer', 'ui:developer', async () => {
    const seen: string[] = []
    const nobody = `fesuite-nobody-${Date.now().toString(36)}`
    await page.locator('[data-testid="os-find-open"]').click()
    await page.locator('[data-testid="os-find-lane-person"]').click()
    await page.locator('[data-testid="os-find-handle"]').fill(nobody)
    const drop = async (route: Route) => route.abort('aborted')
    await page.route(`**/api/v1/chat/handles/${nobody}`, drop)
    try {
      await page.locator('[data-testid="os-find-lookup"]').click()
      await noticeOrTimeout(page.locator('[data-testid="os-find-handle-unread"]'))
      if (await page.getByText(/No account carries the handle/).count()) seen.push('"No account carries the handle" when the lookup got no answer')
      if (!(await page.locator('[data-testid="os-find-handle-unread"]').count())) seen.push('no word that the lookup failed')
    } finally {
      await page.unroute(`**/api/v1/chat/handles/${nobody}`, drop)
    }
    expect(seen, 'V0577 said the account does not exist when nothing answered').toEqual([])
    await page.locator('[data-testid="os-find-handle-unread"] [data-testid="read-failed-retry"]').click()
    await expect(page.locator('[data-testid="os-find-handle-err"]'), 'the answered lookup (404) says no account carries it')
      .toContainText(/No account carries the handle/, { timeout: 15_000 })
    return 'a lookup with no answer says it failed; the answered 404 says no account'
  })

  await steps.check('settings-place-search-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/public\/geocode$/)
    const notice = page.locator('[data-testid="st-geo-failed"]')
    try {
      await hashTo(page, '/settings?tab=location')
      await page.locator('input[placeholder="e.g. Frankfurt, Germany"]').fill('Brussels')
      await page.getByRole('button', { name: 'Search', exact: true }).click()
      await noticeOrTimeout(notice)
      await expect(notice, 'the search says it failed (V0577 drew nothing, like an answered empty search)').toBeVisible()
    } finally {
      await letThrough()
    }
    return 'a failed place search says it failed'
  })

  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('fx-desk-panels-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    steps.notMeasured('webhooks-period-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
  } else {
    // the shared frame admin: logged in over the API, never signed out; one document, no reload
    const token = await api.login(admin.email, admin.password)
    // V0670 70-V3: an admin context made here (browser.newContext) is not the fixture's, so it did not carry the suite's overlay guard and the Contributor
    // track's unlock celebration (the shared admin holds 44 unlocks) covered the page and took the next click: three 20 s timeouts (fes-20261120T032006Z-5364).
    // The guard is the product-honest one (it presses Close, a person's own path) and says so in the run's page-clean row.
    const admContext = await context.browser()!.newContext()
    await guardOverlays(admContext, (what) => { test.info().annotations.push({ type: 'overlay-dismissed', description: what }) })
    const admPage = await admContext.newPage()
    await routeLocalBuild(admPage.context())   // a context of its own serves the build under test too
    await seedReturningVisitor(admPage.context())   // the admin's device has seen its unlocks (V0665's celebration covers an unseen device)
    await seedSession(admPage.context(), token)
    await passReconsentWhenever(admPage)
    await openRoute(admPage, '/api-keys')
    await steps.check('fx-desk-panels-failed', 'ui:admin', async () => {
      const seen: string[] = []
      const letThrough = await failReads(admPage,
        /^\/api\/v1\/(admin\/supply-auditor\/cross-frame-audit|teg\/fx\/route\/status|teg\/fx\/router-keeper|teg\/fx\/reserve-keeper)$/)
      try {
        await hashTo(admPage, '/admin/fx')
        const panels = [['fx-audit-unread', 'the integrity panel'], ['fx-routeops-unread', 'Route Operations'],
          ['fx-keepers-unread', 'Keepers']] as const
        // each panel reads on its own: every notice is waited for before any of them is counted
        for (const [id] of panels) await noticeOrTimeout(admPage.locator(`[data-testid="${id}"]`))
        if (await admPage.getByText(/not exposed on this frame/).count()) seen.push('"not exposed on this frame" over a failed audit read')
        for (const [id, what] of panels) {
          if (!(await admPage.locator(`[data-testid="${id}"]`).count())) seen.push(`${what} said nothing over a failed read`)
        }
      } finally {
        await letThrough()
      }
      expect(seen, 'V0577 drew these over failed reads').toEqual([])
      return 'the integrity, route and keeper panels say their reads failed'
    })
    await steps.check('webhooks-period-failed', 'ui:admin', async () => {
      await hashTo(admPage, '/admin/webhooks-cluster')
      await admPage.locator('.aw-stat-val').first().waitFor({ state: 'visible', timeout: 20_000 })
      const letThrough = await failReads(admPage, /^\/api\/v1\/admin\/webhooks\/aggregate$/)
      try {
        await admPage.locator('button.aw-period-btn', { hasText: '7 days' }).click()
        await noticeOrTimeout(admPage.locator('.aw-error-text'))
        expect(await admPage.locator('.aw-stat-val').count(), "no 24h figures under the 7-day button (V0577 kept them)").toBe(0)
        await expect(admPage.locator('.aw-error-text'), 'the failed read says so').toBeVisible()
      } finally {
        await letThrough()
      }
      return "the previous period's figures leave with a failed switch, and the read says it failed"
    })
    await admPage.context().close()
  }

  await steps.check('operator-page-counts-unread', 'ui:public', async () => {
    await openRoute(page, '/contact')
    const letThrough = await failReads(page, /^\/api\/v1\/public\/registry-config$/)
    try {
      await page.reload({ waitUntil: 'domcontentloaded' })
      await hashTo(page, '/operator')
      await page.locator('.op-proof-val').first().waitFor({ state: 'visible', timeout: 20_000 })
      await page.waitForTimeout(NOTICE_MS)
      const counts = (await page.locator('.op-proof-val').allTextContents()).slice(0, 2).map((s) => s.trim())
      expect(counts, "the counts read '—' once the read failed (V0577 kept '…' for good)").toEqual(['—', '—'])
    } finally {
      await letThrough()
    }
    return "the operator page's counts say '—' over a failed registry-config read"
  })

  steps.assertChecks()
})
