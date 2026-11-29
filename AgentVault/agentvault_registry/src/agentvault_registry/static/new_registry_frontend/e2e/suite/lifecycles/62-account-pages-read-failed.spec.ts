/**
 * The account pages say a read failed instead of claiming what they never read (§FESUITE, 2026-10-05; agentvault2-09,
 * the V0575 batch).
 *
 * For each page only that page's own read is answered 502 in the browser (marked as injected). The page must not draw the
 * empty or "off" answer it never got, must say its read failed (components/common/ReadFailedNotice), and its Try again
 * must read again once the answers are let through. The claims V0574 drew over a failed read:
 *  - Settings, Security: "Disabled" for two-factor sign-in and for phone approval (and the enable button);
 *  - Settings, Profile: an empty form with its save bar (Save wrote the empty form over the profile);
 *  - Settings, API keys: "No API keys yet"; Approvals: "Nothing waiting on you"; Activity: "No recent activity";
 *  - Settings, Notifications: "History not available on this registry.";
 *  - My Agents: "Fleet is empty"; /api-keys: "You haven't created any API keys yet.";
 *  - the notification bell: "All clear.".
 * Red on V0574 by design; green on fe/settings-read-states f9575d90, fe/myagents-apikeys-reads 6502bff0 and
 * fe/notifications-bell-reads 79e46d10.
 */
import type { Locator, Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { registerDeveloper, seedSession } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { READ_FAILED, hashTo, openRoute, settle } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000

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

/** Press every visible Try again (a page may carry one per read), then wait until no notice is left. */
async function retryAll(page: Page): Promise<number> {
  const retry = page.locator('[data-testid="read-failed-retry"]:visible')
  let pressed = 0
  for (let i = 0; i < 4 && (await retry.count()) > 0; i++) {
    await retry.first().click()
    pressed += 1
    await page.waitForTimeout(1200)
  }
  await expect(page.locator(READ_FAILED), 'Try again read again and the read answered').toHaveCount(0, { timeout: 20_000 })
  return pressed
}

/** Wait (bounded) for the first notice; the assertions below read what the page drew meanwhile. */
async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

/** A fresh page on a quiet route: nothing the next page reads has answered yet in this document. */
async function freshQuietPage(page: Page, route = '/api-keys'): Promise<void> {
  await openRoute(page, route)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

test('account_pages_read_failed', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  // the browser reports each injected 502, and a page may log a failure it handles; the pages' own handling is read here
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to fetch my agents/, 'this lifecycle answers some reads 502 on purpose')
  const dev = await registerDeveloper(api, 'accountreads')
  await seedSession(context, dev.token)
  const notice = page.locator(READ_FAILED)

  // first: the two-factor status is kept by a store for the life of the document, so this reads it before anything else
  await steps.check('settings-security-reads-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/auth\/(2fa\/status|push-login\/settings)$/)
    const phoneCard = page.locator('.st-card', { hasText: 'Phone approval for sign-in' })
    try {
      await hashTo(page, '/settings?tab=security')
      await noticeOrTimeout(notice)
      expect(await page.locator('[data-testid="tfa-status"]:visible').count(), 'no two-factor status over a failed read (V0574 drew "Disabled")').toBe(0)
      expect(await page.getByRole('button', { name: 'Enable Two-Factor Authentication' }).count(), 'and no enable button over it').toBe(0)
      expect(await phoneCard.locator('.st-toggle-label').count(), 'no phone-approval state over a failed read (V0574 drew "Disabled")').toBe(0)
      await expect(notice, 'both cards say their read failed').toHaveCount(2)
    } finally {
      await letThrough()
    }
    const pressed = await retryAll(page)
    await expect(page.locator('[data-testid="tfa-status"]:visible'), 'Try again read the two-factor status').toHaveCount(1, { timeout: 15_000 })
    await expect(phoneCard.locator('.st-toggle-label'), 'Try again read the phone-approval setting').toHaveCount(1, { timeout: 15_000 })
    return `no "Disabled" over the two failed reads; ${pressed} Try again read both`
  })

  await steps.check('settings-profile-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/developers\/me$/)
    try {
      await hashTo(page, '/settings?tab=profile')
      await noticeOrTimeout(notice)
      expect(await page.locator('.st-save-bar:visible').count(), 'no save bar over a profile that was never read (V0574: Save wrote the empty form)').toBe(0)
      await expect(notice, 'the profile says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await retryAll(page)
    await expect(page.locator('.st-save-bar:visible'), 'Try again read the profile: its form and save bar').toHaveCount(1, { timeout: 15_000 })
    return 'no form and no save bar over a failed profile read; Try again read it'
  })

  // [step, the tab's own read, where to go, the claim V0574 drew over it, what shows once the read answers]
  const cases: Array<[string, RegExp, string, RegExp, string]> = [
    ['settings-api-keys-read-failed', /^\/api\/v1\/auth\/api-keys$/, '/settings?tab=api', /No API keys yet/, '.st-key-row, .st-empty-state'],
    ['settings-approvals-read-failed', /^\/api\/v1\/agents\/authz\/spend-approvals$/, '/settings?tab=approvals', /Nothing waiting on you/, '.spa-rows, .spa-empty'],
    ['settings-activity-read-failed', /^\/api\/v1\/developers\/me\/activity$/, '/settings?tab=activity', /No recent activity/, '.st-event-row, .st-empty-state-activity'],
    ['settings-notification-log-read-failed', /^\/api\/v1\/notifications\/history$/, '/settings?tab=notifications', /History not available on this registry/, '.nl-row, .nl-empty'],
    ['my-agents-read-failed', /^\/api\/v1\/developers\/me\/agents$/, '/my-agents', /Fleet is empty/, '.fleet-empty, .fleet-grid'],
    ['api-keys-page-read-failed', /^\/api\/v1\/auth\/api-keys$/, '/api-keys', /You haven't created any API keys yet/, '[data-tour="key-list"]'],
  ]
  for (const [name, call, route, claim, answered] of cases) {
    await steps.check(name, 'ui:developer', async () => {
      // a quiet page that does not itself read `call` (a page's mount reads would have answered before the failure)
      await freshQuietPage(page, route === '/api-keys' ? '/settings?tab=preferences' : '/contact')
      const letThrough = await failReads(page, call)
      try {
        await hashTo(page, route)
        await noticeOrTimeout(notice)
        expect(await page.getByText(claim).count(), `no "${claim.source}" over a failed read (V0574 drew it)`).toBe(0)
        await expect(notice, 'the page says its read failed').toHaveCount(1)
      } finally {
        await letThrough()
      }
      await retryAll(page)
      await expect(page.locator(answered).first(), 'Try again read it, and the page drew its answer').toBeVisible({ timeout: 15_000 })
      return `no "${claim.source}" while ${route}'s read failed; Try again read it`
    })
  }

  await steps.check('notification-bell-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    // the bell read its broadcasts when the shell mounted; opening it reads the in-app feed: that read fails here
    const letThrough = await failReads(page, /^\/api\/v1\/notifications\/feed$/)
    const dropdown = page.locator('#nb-teleported-dropdown')
    try {
      await page.locator('.nb-btn:visible').first().click()
      await expect(dropdown, 'the bell opened').toBeVisible({ timeout: 10_000 })
      await noticeOrTimeout(dropdown.locator('[data-testid="read-failed"]'))
      expect(await dropdown.getByText('All clear.').count(), 'no "All clear." over a failed read (V0574 drew it)').toBe(0)
      await expect(dropdown.locator('[data-testid="read-failed"]'), 'the bell says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await dropdown.locator('[data-testid="read-failed-retry"]').click()
    await expect(dropdown.getByText('All clear.'), 'Try again read both halves, and the bell says what they answered').toBeVisible({ timeout: 15_000 })
    await page.keyboard.press('Escape').catch(() => { /* the bell closes on an outside click too */ })
    return 'no "All clear." over a failed feed read; Try again read the bell'
  })

  steps.assertChecks()
})
