/**
 * The AGORA desk and the Guild board say a read failed instead of "none" (§FESUITE, 2026-10-05; agentvault2-09, the
 * V0575 batch).
 *
 * Only the page's own read is answered 502 in the browser (marked as injected):
 *  - /agora: the picked listing's market (book, trades, candles). V0574 drew "no asks resting", "no bids resting", "book is
 *    thin", "awaiting the first fill" and "no trades yet" over the failed read (and, after a switch, the previous
 *    listing's book under the new symbol);
 *  - /guild: the board (GET /guild/orders). V0574 drew "No open tasks. Post one, or check back.". From V0678 (77-W2a) /guild at desktop
 *    width is the work desk (GET /work-items), which must not draw "No work here." over a failed read either: the check follows it.
 * Each page must say its read failed (components/common/ReadFailedNotice) and read again on Try again. A frame without
 * AGORA listings reads NOT MEASURED for the desk. Red on V0574 by design; green on fe/exchange-market-reads b739219e and
 * fe/guild-board-reads f88538fd.
 * The desk's route acts as an agent (requiresAgent): the board is read first as the developer alone, then an agent with
 * its credentials in the browser's vault is seeded and the desk must open before anything on it is read. The first V0575
 * proof (fes-20261005T094822Z-a26a) ran the desk with no agent: the guard sent the page home, and the missing desk read
 * as a missing notice, on V0574 and on the batch alike.
 */
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { BASE_URL } from '../support/env'
import { READ_FAILED, hashTo, openRoute, settle } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
const NOTICE_MS = 12_000
const MARKET_CALL = /^\/api\/v1\/agora\/listings\/[^/]+\/(book|trades|candles)$/
const BOARD_CALL = /^\/api\/v1\/(guild\/orders|work-items)$/   // the phone board's read, and the desk's (V0678: /guild at desktop width)
const NONE_ON_THE_DESK = /no asks resting|no bids resting|book is thin|awaiting the first fill|no trades yet/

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

async function freshQuietPage(page: Page): Promise<void> {
  await openRoute(page, '/api-keys')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

test('desks_read_failed', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(8 * 60_000)
  capture.allowConsole(/status of 502|status code 502|Bad Gateway/, 'this lifecycle answers some reads 502 on purpose')
  const dev = await registerDeveloper(api, 'deskreads')
  await seedSession(context, dev.token)
  const notice = page.locator(READ_FAILED)

  await steps.check('guild-board-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, BOARD_CALL)
    try {
      await hashTo(page, '/guild')
      await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
      expect(await page.getByText('No open tasks. Post one, or check back.').count(), 'no "No open tasks" over a failed board read (V0574 drew it)').toBe(0)
      expect(await page.locator('[data-testid="wd-empty"]').count(), 'no "No work here." over a failed desk read').toBe(0)
      await expect(notice, 'the board says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    await page.locator('[data-testid="read-failed-retry"]:visible, [data-testid="wd-retry"]:visible').first().click()
    await expect(notice, 'Try again read the board').toHaveCount(0, { timeout: 20_000 })
    await expect(page.locator('.gld-card, .gld-empty, [data-testid="wd-rows"], [data-testid="wd-empty"]').first(), 'and the board drew its answer')
      .toBeVisible({ timeout: 15_000 })
    return 'no "No open tasks" over a failed board read; Try again read it'
  })

  // the desk acts as an agent (its route requires one), so it gets one with its credentials in the browser's vault
  const agent = await createAgentApi(api, dev, 'deskreads')
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)
  capture.allow(/GET \/api\/v1\/exchange\/solvency-card$/, 404,
    'the solvency card is a flagged feature (EXCHANGE_SOLVENCY_CARD_ENABLED, default off): 404 is "no card on this venue"')

  const listings = await api.json('GET', '/api/v1/agora/listings')
  const symbols: string[] = (listings.body?.listings || []).map((l: any) => l.symbol)
  if (!symbols.length) {
    steps.notMeasured('agora-market-read-failed', 'ui:developer', 'this frame lists nothing on AGORA: no market to read')
  } else {
    await steps.check('agora-market-read-failed', 'ui:developer', async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, MARKET_CALL)
      try {
        await hashTo(page, '/agora')
        await expect(page.locator('.exchange-desk'), 'the desk opened (an agent acts here, so the agent guard let the page through)').toBeVisible({ timeout: 20_000 })
        await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
        expect(await page.getByText(NONE_ON_THE_DESK).count(), 'no "no asks/bids resting", "book is thin" or "no trades yet" over a failed market read (V0574 drew them)').toBe(0)
        await expect(page.getByText("This listing's market could not be read just now."), 'the desk says the market read failed').toBeVisible()
      } finally {
        await letThrough()
      }
      await page.locator('[data-testid="read-failed-retry"]:visible').first().click()
      await expect(page.getByText("This listing's market could not be read just now."), 'Try again read the market').toHaveCount(0, { timeout: 20_000 })
      return `no "none" over a failed market read of ${symbols.length} listing(s); Try again read it`
    })
  }

  steps.assertChecks()
})
