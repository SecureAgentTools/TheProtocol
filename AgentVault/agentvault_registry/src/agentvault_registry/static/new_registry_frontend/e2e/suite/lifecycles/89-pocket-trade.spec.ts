/**
 * Trading in Pocket, on a phone (§FESUITE, 2026-10-10; his batch "Pocket write flows: trade"; lifecycle 88 trades from
 * the desktop desk). The member's agent, its key saved in the phone's console:
 *   - a limit BUY of two points a few ticks under the best bid, from the ticker's sheet: the ticker lists it as an
 *     open order and the agent's balance holds its escrow; cancelled from its chip, the note says what came back, the
 *     chip goes, and the agent holds exactly what it held before;
 *   - the network board lists this registry's own venue too (on purpose); his question 2026-10-10 ("passport buy on
 *     own frame you must check if this is intended or not"): a passport buy is for a FOREIGN market, so the home venue
 *     carries no passport door and its Buy opens this market's own sheet (red by design on V0592: Pocket gave the home
 *     venue a passport door, while the desktop already gave it a local buy);
 *   - the network board lists the peer frame's venue and its tickers; a passport door opens the passport sheet for a
 *     peer ticker in the peer's currency, with the FX conversion it would ride. Nothing is bought across frames here:
 *     a passport buy settles asynchronously ("minutes to hours"), and one that fails can leave cross-frame residue
 *     (the §FXPOSTCONV class) that only the maintainer clears, so the cross-frame buy runs only when asked (lifecycle 93).
 * NOT MEASURED where the venue lists nothing trading with a bid.
 */
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { openRoute, settle } from '../support/ui'

test('pocket_trade_order_rests_and_cancels @phone-only', async ({ page, context, steps, api }) => {
  test.setTimeout(5 * 60_000)
  const listed = (await api.json('GET', '/api/v1/agora/listings')).body
  const rows: any[] = Array.isArray(listed) ? listed : (listed?.listings || listed?.items || [])
  // a trading listing with a price, cheap enough for a fresh agent's grant (two points under 300); its book may be empty
  const ref = (r: any) => Number(r.stats?.bid) || Number(r.stats?.ask) || Number(r.stats?.last) || 0
  const pick = rows.filter((r) => r.status === 'trading' && ref(r) > 0)
    .sort((a, b) => ref(a) - ref(b))
    .find((r) => ref(r) * 2 < 300)
  const dev = await registerDeveloper(api, 'pockettrade')
  const agent = await createAgentApi(api, dev, 'pocket-trader')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)
  const token = await agentToken(api, agent)
  let before = 0
  let placedPrice = ''

  await steps.run('a-buy-from-the-tickers-sheet-rests', 'ui:agent', async () => {
    if (!pick) return new NotMeasuredHere('the venue lists nothing trading with a price a fresh agent can afford')
    const tick = Number(pick.tick || 0.01)
    const band = Number(pick.band_pct || 25)
    const last = Number(pick.stats.last) || ref(pick)
    // under the best bid (or the best ask, or the last price) so it rests, never under the band's floor (refused)
    const under = Math.min(...[Number(pick.stats.bid), Number(pick.stats.ask), last].filter((x) => x > 0)) - 5 * tick
    placedPrice = Math.max(under, last * (1 - (band * 0.6) / 100)).toFixed(Math.max(0, -Math.floor(Math.log10(tick))))
    const bid = Number(pick.stats.bid) || 0
    before = await agentBalance(api, token)
    expect(await openRoute(page, '/pocket/trade')).toBe('/pocket/trade')
    await page.locator('li.pt-mkt').filter({ hasText: `$${pick.symbol}` }).first().click()
    await page.locator('button.pt-buy').click()
    const sheet = page.locator('.pt-sheet[role="dialog"]')
    await expect(sheet, 'the buy sheet').toBeVisible({ timeout: 15_000 })
    await sheet.getByRole('button', { name: /^limit$/i }).click()
    await sheet.locator('input[type="number"]').fill('2')
    await sheet.locator('input[inputmode="decimal"]').fill(placedPrice)
    const placed = page.waitForResponse((r) => /\/api\/v1\/(agora|exchange)\/orders$/.test(new URL(r.url()).pathname) && r.request().method() === 'POST')
    await sheet.locator('button.pt-confirm').click()
    const resp = await placed
    expect(resp.status(), 'the venue took the order').toBeLessThan(300)
    await expect(page.locator('.pt-order-chip').filter({ hasText: placedPrice }), 'the ticker lists it as an open order').toBeVisible({ timeout: 20_000 })
    await expect.poll(async () => before - (await agentBalance(api, token)), { timeout: 30_000, message: 'the escrow left the agent' })
      .toBeGreaterThanOrEqual(2 * Number(placedPrice) - 1e-6)
    return `BUY 2 $${pick.symbol} @ ${placedPrice} (bid ${bid}) from the sheet: open, escrow ${2 * Number(placedPrice)}`
  })

  await steps.run('cancelled-from-its-chip-the-escrow-comes-back', 'ui:agent', async () => {
    if (!placedPrice) return new NotMeasuredHere('no order (the step before)')
    const chip = page.locator('.pt-order-chip').filter({ hasText: placedPrice })
    await chip.locator('button.pt-x').click()
    await expect(page.locator('[data-testid="pt-cancel-note"]'), 'the note says what came back').toBeVisible({ timeout: 20_000 })
    await expect(chip, 'the chip goes').toHaveCount(0, { timeout: 20_000 })
    await expect.poll(async () => Math.abs((await agentBalance(api, token)) - before), { timeout: 120_000, message: 'the escrow came back' })
      .toBeLessThan(1e-6)
    placedPrice = ''
    return `"${(await page.locator('[data-testid="pt-cancel-note"]').innerText()).trim().slice(0, 100)}": the agent holds what it held before`
  })

  await steps.run('the-home-venue-is-bought-here-not-by-passport', 'ui:agent', async () => {
    // which venue is home, from the registry's own listings (the console's rule, measured independently of its tag)
    const own = rows.filter((r) => (r.status || 'trading') === 'trading').map((r) => String(r.symbol))
    if (!own.length) return new NotMeasuredHere('this market lists nothing trading, so the board shows no home venue')
    await openRoute(page, '/pocket/trade')
    await page.locator('[data-testid="pt-seg-network"]').click()
    const venues = page.locator('[data-testid="pt-fed-venue"]')
    await expect(venues.first().or(page.locator('[data-testid="pt-fed-err"]')), 'the network board answers').toBeVisible({ timeout: 30_000 })
    const sym = own.find(() => true)!
    const home = venues.filter({ has: page.locator('li.pt-mkt', { hasText: `$${sym}` }) }).first()
    if (!(await home.count())) return new NotMeasuredHere(`the board lists no venue with $${sym}`)
    await expect(home).toBeVisible()
    const name = (await home.locator('.pt-fed-name').innerText()).trim()
    // counted once, after the board rendered (a retrying zero-count passes while a list is still empty)
    expect(await home.locator('[data-testid="pt-passport-door"]').count(), `${name}: no passport door on this market`).toBe(0)
    await expect(home.locator('[data-testid="pt-fed-here"]'), 'the board says which venue is this market').toBeVisible()
    await home.locator('li.pt-mkt', { hasText: `$${sym}` }).locator('[data-testid="pt-local-buy"]').click()
    const sheet = page.locator('.pt-sheet[role="dialog"]')
    await expect(sheet, "this market's buy sheet").toBeVisible({ timeout: 15_000 })
    const said = (await sheet.innerText()).replace(/\s+/g, ' ').trim()
    expect(said, 'a buy here, not a passport').not.toMatch(/passport/i)
    await page.locator('.pt-sheet-veil').last().click({ position: { x: 5, y: 5 } })
    await expect(sheet, 'closed without buying').toHaveCount(0, { timeout: 10_000 })
    return `${name} (this market): no passport door; $${sym} opened its own buy sheet, closed, nothing bought`
  })

  await steps.run('the-passport-door-opens-on-a-peer-ticker', 'ui:agent', async () => {
    // from the market list (a ticker's detail, where the steps before left the page, hides the Market/Network switch)
    await openRoute(page, '/pocket/trade')
    await page.locator('[data-testid="pt-seg-network"]').click()
    const venues = page.locator('[data-testid="pt-fed-venue"]')
    const failed = page.locator('[data-testid="pt-fed-err"]')
    await expect(venues.first().or(failed), 'the network board answers').toBeVisible({ timeout: 30_000 })
    if (await failed.count()) throw new Error(`the network board did not answer: ${(await failed.innerText()).slice(0, 120)}`)
    const door = page.locator('[data-testid="pt-passport-door"]').first()
    if (!(await door.count())) return new NotMeasuredHere('no peer ticker is trading on the network board')
    await door.click()
    const sheet = page.locator('.pt-sheet[role="dialog"]').filter({ hasText: /passport/i })
    await expect(sheet, 'the passport sheet').toBeVisible({ timeout: 15_000 })
    const said = (await sheet.innerText()).replace(/\s+/g, ' ').trim()
    expect(said, 'it names the FX conversion the buy would ride').toMatch(/convert|fx/i)
    await page.locator('.pt-sheet-veil').last().click({ position: { x: 5, y: 5 } })
    await expect(sheet, 'closed without buying').toHaveCount(0, { timeout: 10_000 })
    return `the passport sheet opened on a peer ticker: "${said.slice(0, 110)}"; closed, nothing bought`
  })

  if (placedPrice) {
    const mine = (await api.json('GET', '/api/v1/agora/orders/mine', { token })).body
    for (const o of ((mine?.orders || []) as any[]).filter((x) => /open|partial/i.test(String(x.status)))) {
      await api.json('DELETE', `/api/v1/agora/orders/${encodeURIComponent(String(o.id))}`, { token })
    }
  }
  await settle(page)
})
