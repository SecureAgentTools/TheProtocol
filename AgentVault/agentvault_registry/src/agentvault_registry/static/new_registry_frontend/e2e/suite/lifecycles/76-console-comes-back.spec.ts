/**
 * The console comes back from a cold boot during an outage, by itself (§FESUITE, 2026-10-09, agentvault2-45).
 * sweeps/recovery on V0587 (sbx-beta, fes-20261009T163242Z-797f) found three failures the console KEPT for the session
 * once the registry answered again, each a read that failed at boot and was never asked again:
 *  - the header strip said "BROADCASTS COULD NOT BE READ // PRESS TO TRY AGAIN" for good (fe/broadcasts-read-again);
 *  - the Terms re-consent notice said "A new version of the Terms (2.5) applies from . Please read ..."
 *    (fe/legal-config-read-again);
 *  - Frame Management and OP Management sent the frame admin to Mission Control with "This view runs on sovereign
 *    mainframes only — cloud-ops federate with the mainframe" on a mainframe (fe/mainframe-unread-not-operator).
 * The frame admin (logged in over the API, never signed out): a fresh load first, as the reference; then a new document
 * with every call the registry answers answered 502 for 6 s; then the answers come back and the admin stays, bounded:
 * the notice never prints an empty date, and Frame Management opens. The strip is held for a fresh member in its own
 * test, with the broadcasts its browser kept cleared first: the admin's strip showed the broadcasts kept from the
 * reference load over the failed read (rightly: the last answer), so on V0587 it could measure nothing
 * (fes-20261009T184338Z-3e0d).
 * Red on V0587 by design; green on an image that carries the three branches.
 */
import type { Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { currentRoute, hashTo, openRoute, pageNow, recordToasts, toastsSince } from '../support/ui'
import { REGISTRY_CALL } from '../support/pages'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** How long the cold boot fails, and how long the console may take to come back by itself (the console's backoff starts
 *  at 5 s and doubles: two steps fit). */
const FAIL_MS = 6000
const BACK_MS = 30_000
const UNREAD = /COULD NOT BE READ/
const EMPTY_DATE = /applies from\s*\./
/** LegalReconsentModal's session dismissal ("Later"), cleared before the cold boot so the notice can show again */
const DISMISS_KEY = 'legal.reconsent.dismissed'
/** The broadcasts this browser kept (stores/notifications.ts LOCAL_HISTORY_KEY): the last answer, which the strip rightly
 *  shows over a failed read (services/header/headerStrip.ts broadcastStripItems), so it is cleared before a cold boot that
 *  measures the strip */
const BROADCAST_CACHE_KEY = 'theprotocol:notifications:history'
/** The notice's sentence as the page shows it now, read in the page (a read, not an action: the fixture's handler
 *  answers the prompt with "Later" before every action and assertion, and it would be gone before it was read) */
const noticeText = (page: import('@playwright/test').Page) => page.evaluate(() =>
  (document.querySelector('[data-testid="legal-reconsent"] .lrc-body')?.textContent || '').replace(/\s+/g, ' ').trim())

test('console_comes_back_after_a_cold_failing_boot', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(6 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('console-comes-back', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    return
  }
  // the shared frame admin: logged in over the API, never signed out (a sign-out ends every session of the account)
  const token = await api.login(admin.email, admin.password)
  await seedSession(context, token)
  await recordToasts(page)
  const origin = new URL(BASE_URL).origin
  let failing = false
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const handler = async (route: Route) => {
    if (!failing) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  capture.allowConsole(/[\s\S]*/, 'this lifecycle boots the console while every read fails, on purpose')
  await page.route(match, handler)
  const strip = page.locator('[data-testid="led-text"]')

  let reference = { frames: false, notice: '' }
  await steps.check('a-fresh-load-reads-everything', 'ui:admin', async () => {
    await openRoute(page, '/mission-control')
    // the notice opens once the profile answered: read it before any assertion (which would answer it)
    await page.waitForFunction(() => !!document.querySelector('[data-testid="legal-reconsent"] .lrc-body'), null, { timeout: 10_000 }).catch(() => {})
    reference.notice = await noticeText(page)
    await expect(strip, 'the strip reads its broadcasts').not.toContainText(UNREAD, { timeout: 30_000 })
    expect(await hashTo(page, '/frame-management')).toBeTruthy()
    reference.frames = await expect.poll(() => currentRoute(page), { timeout: 15_000 }).toBe('/frame-management').then(() => true, () => false)
    expect(reference.frames, 'a fresh load opens Frame Management (a mainframe, the frame admin)').toBe(true)
    return `the strip read its broadcasts; Frame Management opens; the Terms notice ${reference.notice ? 'is pending' : 'is not pending for this admin'}`
  })

  // a cold boot in a new document (nothing in memory) while every call the registry answers fails
  // the notice may show again in the new document (the fixture answered it "Later" for this session)
  await page.evaluate((k) => { try { sessionStorage.removeItem(k) } catch { /* private window */ } }, DISMISS_KEY)
  failing = true
  try {
    await page.goto('about:blank')
    await openRoute(page, '/mission-control').catch(() => { /* the console may show little while it cannot read */ })
    await page.waitForTimeout(FAIL_MS)
  } finally {
    failing = false
  }
  const since = await pageNow(page)
  // the notice, sampled in the page while the console reads again (each sample a read, not an action)
  const noticeSamples: string[] = []
  if (reference.notice) {
    const end = Date.now() + 12_000
    while (Date.now() < end) {
      const t = await noticeText(page).catch(() => '')
      if (t) noticeSamples.push(t)
      await page.waitForTimeout(500)
    }
  }


  if (!reference.notice) {
    steps.notMeasured('the-terms-notice-names-no-empty-date', 'ui:admin', 'no Terms re-consent is pending for this admin: the notice does not show')
  } else {
    await steps.check('the-terms-notice-names-no-empty-date', 'ui:admin', async () => {
      expect(noticeSamples.length, 'the notice showed after the outage (sampled for 12 s)').toBeGreaterThan(0)
      const empty = noticeSamples.filter((t) => EMPTY_DATE.test(t))
      expect(empty.length, `the notice printed an empty date in ${empty.length} of ${noticeSamples.length} samples: "${empty[0]?.slice(0, 90)}"`).toBe(0)
      return `${noticeSamples.length} samples, none with an empty date; the last: "${noticeSamples[noticeSamples.length - 1].slice(0, 90)}"`
    })
  }

  await steps.check('a-mainframe-view-opens-after-the-outage', 'ui:admin', async () => {
    await hashTo(page, '/frame-management').catch(() => '')
    await expect.poll(() => currentRoute(page), { timeout: 15_000, message: 'the console opened Frame Management' }).toBe('/frame-management')
    const cloudOp = (await toastsSince(page, since)).filter((x) => /cloud-ops? federate|mainframes only/i.test(x))
    expect(cloudOp, 'a toast named this mainframe a cloud operator').toEqual([])
    return 'Frame Management opened after the outage, with no "cloud-ops" toast'
  })
  steps.assertChecks()
})

/** The header strip, for a member whose browser kept no broadcast: over a failed read it says "BROADCASTS COULD NOT BE
 *  READ", and it must read again by itself once the registry answers (fe/broadcasts-read-again). */
test('broadcast_strip_reads_again_after_a_cold_failing_boot', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(4 * 60_000)
  const dev = await registerDeveloper(api, 'stripback')
  await seedSession(context, dev.token)
  const origin = new URL(BASE_URL).origin
  let failing = false
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  await page.route(match, async (route: Route) => {
    if (!failing) return route.fallback()
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  })
  capture.allowConsole(/[\s\S]*/, 'this lifecycle boots the console while every read fails, on purpose')
  const strip = page.locator('[data-testid="led-text"]')
  await openRoute(page, '/mission-control')
  // the reference: the LED strip is up (the default for a member, in broadcasts mode) and read what it had to read
  await expect(page.locator('[data-testid="led-ticker"]'), 'the header strip shows').toBeVisible({ timeout: 30_000 })
  await expect(strip).not.toContainText(UNREAD, { timeout: 30_000 })
  // a browser with nothing kept, as in the recovery sweep's first load: a kept list would rightly stand over the failure
  await page.evaluate((k) => { try { localStorage.removeItem(k) } catch { /* private window */ } }, BROADCAST_CACHE_KEY)
  failing = true
  let saidUnread = false
  try {
    await page.goto('about:blank')
    await openRoute(page, '/mission-control').catch(() => { /* the console may show little while it cannot read */ })
    // sampled through the whole cold phase (each sample a read, not an action), so a strip that says it once is seen
    const end = Date.now() + FAIL_MS
    while (Date.now() < end) {
      if (UNREAD.test((await strip.textContent({ timeout: 500 }).catch(() => '')) || '')) saidUnread = true
      await page.waitForTimeout(500)
    }
  } finally {
    failing = false
  }
  if (!saidUnread) {
    steps.notMeasured('the-strip-reads-again-by-itself', 'ui:developer', 'the strip did not say its read failed during the cold boot: nothing to come back from')
  } else {
    await steps.check('the-strip-reads-again-by-itself', 'ui:developer', async () => {
      // the person stays: the strip must read again by itself (a bound: it ends on either outcome)
      await expect(strip, `the strip still said its read failed ${BACK_MS / 1000} s after the registry answered`).not.toContainText(UNREAD, { timeout: BACK_MS })
      return 'the strip read its broadcasts again, without a press or a reload'
    })
  }
  steps.assertChecks()
})
