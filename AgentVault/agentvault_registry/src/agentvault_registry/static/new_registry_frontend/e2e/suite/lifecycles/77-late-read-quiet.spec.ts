/**
 * A read whose page is gone does not speak on the next page (§FESUITE, 2026-10-09; agentvault2-b2 named the class
 * 2026-10-05). The API client raised its global error toast ("Server Error", "Connection Error") for any failed call, so
 * a read a page started and the person left before it failed put its toast over a page that had asked nothing.
 * As a visitor: the contact page alone first (the reference: it raises no error toast by itself); then the AGORA listings
 * page opens with its AGORA reads held 2.5 s and answered 502 (the client's own retry 2 s later too), and the person
 * moves back to the contact page before they answer. No error toast may appear there.
 * Red on V0588 by design (two "Server Error" toasts); green on an image that carries fe/late-read-no-toast.
 */
import type { Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { BASE_URL } from '../support/env'
import { currentRoute, hashTo, openRoute, pageNow, recordToasts, toastsSince } from '../support/ui'

/** the AGORA listings page's own reads (the contact page asks none of them) */
const HELD = /^\/api\/v1\/(agora|exchange)\//
const HOLD_MS = 2500
/** a held read, its answer, the client's retry 2 s later and that answer: all inside this */
const AFTER_MS = HOLD_MS + 2000 + HOLD_MS + 2000
const ERROR_TOAST = /server error|connection error|went wrong|could not|failed/i

test('late_read_failure_stays_quiet_on_the_next_page', async ({ page, steps, capture }) => {
  test.setTimeout(3 * 60_000)
  capture.allowConsole(/[\s\S]*/, 'this lifecycle fails the AGORA reads on purpose')
  await recordToasts(page)
  const origin = new URL(BASE_URL).origin
  const answered: number[] = []
  let asked = 0
  await page.route((u) => u.origin === origin && HELD.test(u.pathname), async (route: Route) => {
    asked += 1
    await new Promise((r) => setTimeout(r, HOLD_MS))
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' },
      body: '<html><body>502 Bad Gateway</body></html>' }).catch(() => { /* the page is gone: nothing to answer */ })
    answered.push(Date.now())
  })

  await steps.check('the-quiet-page-raises-none-by-itself', 'ui:public', async () => {
    await openRoute(page, '/contact')
    const since = await pageNow(page)
    await page.waitForTimeout(3000)
    const own = (await toastsSince(page, since)).filter((t) => ERROR_TOAST.test(t))
    expect(own, 'the contact page raised an error toast with nothing failing').toEqual([])
    return 'the contact page alone: no error toast in 3 s'
  })

  let leftAt = 0
  await steps.check('the-listings-reads-are-in-flight-when-the-person-leaves', 'ui:public', async () => {
    await hashTo(page, '/agora/listings')
    await expect.poll(() => asked, { timeout: 15_000, message: 'the listings page asked its AGORA reads' }).toBeGreaterThan(0)
    await hashTo(page, '/contact')
    leftAt = Date.now()
    expect(await currentRoute(page)).toBe('/contact')
    return `${asked} AGORA read(s) held when the person moved back to the contact page`
  })

  const since = await pageNow(page)
  await page.waitForTimeout(AFTER_MS)
  await steps.check('no-toast-for-a-page-that-is-gone', 'ui:public', async () => {
    expect(answered.filter((t) => t > leftAt).length, 'the held reads were answered after the person left').toBeGreaterThan(0)
    expect(await currentRoute(page), 'the person stayed on the contact page').toBe('/contact')
    const late = (await toastsSince(page, since)).filter((t) => ERROR_TOAST.test(t))
    expect(late, `the contact page showed the listings page's failure: "${late[0]?.slice(0, 120)}"`).toEqual([])
    return `${answered.filter((t) => t > leftAt).length} read(s) of the listings page failed after it was left; the contact page said nothing`
  })
  steps.assertChecks()
})
