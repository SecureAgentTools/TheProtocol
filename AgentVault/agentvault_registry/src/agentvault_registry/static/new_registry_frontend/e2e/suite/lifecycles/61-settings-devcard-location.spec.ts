/**
 * Settings' Developer Card and Location tabs say what the registry answered (§FESUITE, 2026-10-05; agentvault2-09).
 *
 * The happy path: the disclosure consent toggles, the API holds the new choice (GET /dev-card/consent), it survives a
 * reload, and goes back; a location pinned through the form is read back from the API (GET /developers/me) and shown again
 * after a reload.
 *
 * The failed reads: with only the tab's own read answered 502 in the browser, the Developer Card must claim no consent at
 * all (neither "Disclosure allowed" nor "Disclosure refused") and say the read failed (components/common/ReadFailedNotice),
 * and its Try again must read again once the answers are let through; the same for the disclosure log (never "No
 * disclosures yet" over a failed read) and for the Location tab's coordinates (never an empty form, which reads as "no
 * location set"). Red on V0574 by design (the consent defaulted to "allowed", the log to "never left this registry", the
 * form to empty); green on fe/settings-read-states ad25f072.
 */
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { READ_FAILED, openRoute, settle } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
const CONSENT_CALL = /^\/api\/v1\/dev-card\/consent$/
const LOG_CALL = /^\/api\/v1\/dev-card\/disclosures$/
const ME_CALL = /^\/api\/v1\/developers\/me$/
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000
const IN = /(^|\s)in(\s|$)/
const OUT = /(^|\s)out(\s|$)/

/** Answer only the GETs `pattern` names 502 (marked as injected) until the returned function lets them through. */
async function failReads(page: Page, pattern: RegExp): Promise<() => Promise<void>> {
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (req.method() === 'GET' && u.origin === origin && pattern.test(u.pathname)) {
      return route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
    }
    return route.fallback()
  }
  await page.route('**/api/v1/**', handler)
  return async () => { await page.unroute('**/api/v1/**', handler) }
}

test('settings_devcard_and_location', async ({ page, context, steps, api, capture, a11y }) => {
  test.setTimeout(6 * 60_000)
  // the browser reports each injected 502; the pages' own handling of them is what this lifecycle reads
  capture.allowConsole(/status of 502|Bad Gateway/, 'this lifecycle answers some reads 502 on purpose')
  const dev = await registerDeveloper(api, 'settingsreads')
  await seedSession(context, dev.token)

  await steps.run('devcard-consent-round-trip', 'ui:developer', async () => {
    await openRoute(page, '/settings?tab=devcard')
    const state = page.locator('.st-dc-consent-state')
    await expect(state, 'the consent is drawn once read').toBeVisible({ timeout: 15_000 })
    const before = await api.json('GET', '/api/v1/dev-card/consent', { token: dev.token })
    const wasOut = !!before.body?.passport_opt_out
    await expect(state, 'the page shows the consent the API holds').toHaveClass(wasOut ? OUT : IN)
    await page.locator('.st-dc-consent .st-btn-primary').click()
    await expect(state, 'the toggle answered').toHaveClass(wasOut ? IN : OUT)
    const after = await api.json('GET', '/api/v1/dev-card/consent', { token: dev.token })
    expect(!!after.body?.passport_opt_out, 'the API holds the new choice').toBe(!wasOut)
    await page.reload()
    await settle(page)
    await expect(page.locator('.st-dc-consent-state'), 'the choice survives a reload').toHaveClass(wasOut ? IN : OUT, { timeout: 15_000 })
    await page.locator('.st-dc-consent .st-btn-primary').click()
    await expect(page.locator('.st-dc-consent-state'), 'and goes back').toHaveClass(wasOut ? OUT : IN)
    await a11y(page, 'settings-devcard')
    return `consent toggled, read back from the API, kept over a reload and restored (${wasOut ? 'refused' : 'allowed'} at the start)`
  })

  await steps.check('devcard-consent-read-failed', 'ui:developer', async () => {
    await openRoute(page, '/api-keys')
    const letThrough = await failReads(page, CONSENT_CALL)
    try {
      await openRoute(page, '/settings?tab=devcard')
      const consentCard = page.locator('.st-card-accent').filter({ has: page.locator('.st-dc-explain') }).first()
      await consentCard.locator('[data-testid="read-failed"]').waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
      const claimed = await page.locator('.st-dc-consent-state:visible').count()
      expect(claimed, 'no consent is claimed while its read failed (V0574 drew "Disclosure allowed")').toBe(0)
      await expect(consentCard.locator('[data-testid="read-failed"]'), 'the consent card says its read failed').toBeVisible()
    } finally {
      await letThrough()
    }
    await page.locator('.st-card-accent [data-testid="read-failed-retry"]').first().click()
    await expect(page.locator('.st-dc-consent-state'), 'Try again read the consent').toBeVisible({ timeout: 15_000 })
    return 'no consent claimed while the read failed; Try again read it once the answer was let through'
  })

  await steps.check('devcard-log-read-failed', 'ui:developer', async () => {
    await openRoute(page, '/api-keys')
    const letThrough = await failReads(page, LOG_CALL)
    try {
      await openRoute(page, '/settings?tab=devcard')
      const notice = page.locator(READ_FAILED)
      await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
      expect(await page.getByText(/No disclosures yet/).count(), 'no empty log is claimed over a failed read').toBe(0)
      await expect(notice, 'the log says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await page.locator('[data-testid="read-failed-retry"]:visible').first().click()
    await expect(page.locator(READ_FAILED), 'Try again read the log').toHaveCount(0, { timeout: 15_000 })
    return 'no "No disclosures yet" over a failed read; Try again read the log'
  })

  await steps.run('location-round-trip', 'ui:developer', async () => {
    await openRoute(page, '/settings?tab=location')
    const lat = page.locator('input[type="number"][min="-90"]')
    const lng = page.locator('input[type="number"][min="-180"]')
    await expect(lat, 'the coordinates form is drawn once read').toBeVisible({ timeout: 15_000 })
    await lat.fill('50.1109')
    await lng.fill('8.6821')
    await page.locator('input.st-input[placeholder="Frankfurt, Germany"]').fill('fesuite, Frankfurt')
    await page.locator('.st-save-bar .st-btn-primary').click()
    await expect(page.locator('.st-saved-pill'), 'the page says it pinned the location').toBeVisible({ timeout: 15_000 })
    const me = await api.json('GET', '/api/v1/developers/me', { token: dev.token })
    expect(Number(me.body?.latitude), 'the API holds the latitude').toBeCloseTo(50.1109, 3)
    expect(Number(me.body?.longitude), 'the API holds the longitude').toBeCloseTo(8.6821, 3)
    await page.reload()
    await settle(page)
    await expect(page.locator('input[type="number"][min="-90"]'), 'the form shows it after a reload').toHaveValue(/^50\.11/, { timeout: 15_000 })
    await a11y(page, 'settings-location')
    return 'a location pinned through the form, read back from the API and shown after a reload'
  })

  await steps.check('location-read-failed', 'ui:developer', async () => {
    // the shell reads /developers/me at boot: open Settings on another tab first, then fail only the tab's own read
    await openRoute(page, '/settings?tab=profile')
    // a fresh mount: the tab reads its coordinates only while it holds none
    await openRoute(page, '/api-keys')
    await openRoute(page, '/settings?tab=profile')
    const letThrough = await failReads(page, ME_CALL)
    try {
      await page.locator('.st-tab', { hasText: /location/i }).first().click()
      const notice = page.locator(READ_FAILED)
      await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
      expect(await page.locator('input[type="number"][min="-90"]').count(), 'no empty form over a failed read (V0574 drew one)').toBe(0)
      await expect(notice, 'the coordinates card says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await page.locator('[data-testid="read-failed-retry"]:visible').first().click()
    await expect(page.locator('input[type="number"][min="-90"]'), 'Try again read the coordinates').toHaveValue(/^50\.11/, { timeout: 15_000 })
    return 'no empty form while the read failed; Try again read the saved coordinates'
  })

  steps.assertChecks()
})
