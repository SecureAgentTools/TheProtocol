/**
 * Pocket says what it does not know (§FESUITE, 2026-10-05; agentvault2-09, the V0576 batch).
 *
 * A send that got no answer, or a 5xx, may have gone through: the sheet must say so (never "Send failed", which invites a
 * second payment), and pressing send again must ask once more with the SAME Idempotency-Key, which /teg/send answers from
 * its claim instead of paying twice. Nothing moves in this lifecycle: the browser answers /teg/send itself (the preview with
 * a plain local route, the first real send with a 503, the case that started this: a late TEG answer, the second with a
 * receipt), so the page's own handling is what is read. The 503 is marked injected, so the capture does not count it;
 * a transport abort would read as an unexplained failed call (the first V0576 proof, fes-20261005T112356Z-8566). And the alerts sheet must not say "All caught up" over an announcements read that failed.
 * Red on V0574 by design ("Send failed: Network Error" and a new key on the second press; "All caught up"); green on
 * fe/send-unknown-outcome 53967b8c and fe/pocket-alerts-reads 98dd6993.
 */
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { openRoute } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
const NOTICE_MS = 12_000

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

test('pocket_send_outcome_and_alerts', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(6 * 60_000)
  capture.allowConsole(/status of 50[23]|status code 50[23]|Bad Gateway|Service Unavailable/, 'this lifecycle answers some requests itself on purpose (a 502 read, a 503 send)')
  const dev = await registerDeveloper(api, 'pocketoutcome')
  const a = await createAgentApi(api, dev, 'outcome-payer')
  const b = await createAgentApi(api, dev, 'outcome-payee')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a, b])
  await seedActiveAgent(context, a.did)

  await steps.check('pocket-alerts-read-failed', 'ui:developer', async () => {
    // V0685 85-PM: the notices are a view of Needs you (the bell and its sheet are gone); the read and its Try again are the same
    await openRoute(page, '/pocket/needs-you?view=notices')
    const letThrough = await failReads(page, /^\/api\/v1\/notifications\/unread$/)
    const sheet = page.locator('.pa2-inline')
    try {
      await page.reload()
      await expect(sheet, 'the notices view is open').toBeVisible({ timeout: 10_000 })
      await sheet.locator('[data-testid="read-failed"]').waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
      expect(await sheet.getByText(/All caught up/).count(), 'no "All caught up" over a failed read (V0574 drew it)').toBe(0)
      await expect(sheet.locator('[data-testid="read-failed"]'), 'the view says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await sheet.locator('[data-testid="read-failed-retry"]').click()
    await expect(sheet.locator('[data-testid="read-failed"]'), 'Try again read the announcements').toHaveCount(0, { timeout: 15_000 })
    return 'no "All caught up" over a failed announcements read; Try again read it'
  })

  await steps.check('pocket-send-unknown-outcome', 'ui:agent', async () => {
    // the browser answers /teg/send: a preview, then a 503, then a receipt; nothing reaches the registry
    const keys: string[] = []
    let realSends = 0
    const origin = new URL(BASE_URL).origin
    const handler = async (route: Route) => {
      const req = route.request()
      const u = new URL(req.url())
      if (req.method() !== 'POST' || u.origin !== origin || u.pathname !== '/api/v1/teg/send') return route.fallback()
      const body = JSON.parse(req.postData() || '{}')
      if (body.dry_run) {
        return route.fulfill({ status: 200, contentType: 'application/json',
          body: JSON.stringify({ dry_run: true, method: 'local', amount: String(body.amount), receiver_did: body.receiver_did }) })
      }
      realSends += 1
      keys.push(String((await req.allHeaders())['idempotency-key'] || ''))
      if (realSends === 1) {   // a late TEG answer: the send may have gone through
        return route.fulfill({ status: 503, contentType: 'application/json', headers: { 'x-fesuite-injected': '503' }, body: '{}' })
      }
      return route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ transaction_id: 'fesuite-unknown-outcome-0001', method: 'local' }) })
    }
    await page.route('**/api/v1/teg/send', handler)
    try {
      await openRoute(page, `/pocket/pay?to=${encodeURIComponent(b.did)}`)
      await expect(page.locator('[data-testid="ps-from"]'), 'the sheet pays as the seeded agent').toHaveValue(a.did, { timeout: 20_000 })
      await page.locator('.ps-sheet input.ps-amt').fill('1')
      await page.locator('.ps-sheet .ps-actions .ps-primary').click()
      await expect(page.locator('[data-testid="ps-assert"]'), 'the preview answered').toBeVisible({ timeout: 30_000 })
      await page.locator('.ps-sheet .ps-actions .ps-send').click()
      await expect(page.locator('.ps-sheet .ps-result'), 'the sheet said what happened').toBeVisible({ timeout: 30_000 })
      expect(await page.locator('.ps-sheet .ps-result').getByText(/Send failed|Network Error|Request failed/).count(), 'no "Send failed" over a send answered 503 (V0575 said "Request failed with status code 503")').toBe(0)
      await expect(page.locator('[data-testid="ps-unknown-outcome"]'), 'the sheet says the send may have gone through').toBeVisible()
      await page.locator('.ps-sheet .ps-actions .ps-send').click()
      await expect(page.locator('.ps-sheet .ps-result.ok'), 'asked again: the receipt').toBeVisible({ timeout: 30_000 })
      expect(keys.length, 'two real sends left the page').toBe(2)
      expect(keys[0], 'the first send carried a key').toMatch(/^[0-9a-f-]{36}$/)
      expect(keys[1], 'asked again with the SAME key (V0574 minted a new one)').toBe(keys[0])
    } finally {
      await page.unroute('**/api/v1/teg/send', handler)
    }
    return 'a send answered 503 said it may have gone through; the second press carried the same key and got its receipt'
  })

  steps.assertChecks()
})
