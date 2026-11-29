/**
 * An AGORA order placed from the desk rests and is cancelled, and the escrow comes back (§FESUITE, 2026-10-10; his
 * batch "the trade"; no lifecycle had placed an order at all). The member's agent places a post-only limit BUY a few
 * ticks under the best bid of a trading listing (post-only: it rests or is refused, it never crosses), two points:
 *   - the desk lists it under My open orders, the agent's balance falls by the escrow the ticket showed;
 *   - cancelled from its row, it leaves the list, the registry reads it cancelled, and the escrow comes back to the
 *     agent (the refund rides the settlement worker: V0589's fix keeps it from waiting behind trades).
 * NOT MEASURED where the venue lists nothing trading. The order moves no money between parties; Δ stays the auditor's.
 */
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { openRoute, settle, toast } from '../support/ui'

test('an_agora_order_rests_and_is_cancelled', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(5 * 60_000)
  // the desk asks for the venue's solvency card and reads a 404 as "this venue serves none" (EXCHANGE_SOLVENCY_CARD_ENABLED
  // is off by default; exchangeService.solvencyCard)
  capture.allow(/GET \/api\/v1\/exchange\/solvency-card$/, 404, 'the venue serves no solvency card; the desk reads the 404 as none')
  const listed = (await api.json('GET', '/api/v1/agora/listings')).body
  const rows: any[] = Array.isArray(listed) ? listed : (listed?.listings || listed?.items || [])
  // a trading listing with a bid, cheap enough for a fresh agent's grant (two points under 300)
  const pick = rows.filter((r) => r.status === 'trading' && Number(r.stats?.bid || r.stats?.best_bid) > 0)
    .sort((a, b) => Number(a.stats?.bid || a.stats?.best_bid) - Number(b.stats?.bid || b.stats?.best_bid))
    .find((r) => Number(r.stats?.bid || r.stats?.best_bid) * 2 < 300)
  const dev = await registerDeveloper(api, 'agoraorder')
  const agent = await createAgentApi(api, dev, 'agora-trader')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)
  let orderId = ''
  let before = 0
  let escrow = 0
  const token = await agentToken(api, agent)

  await steps.run('a-post-only-buy-rests-under-the-bid', 'ui:agent', async () => {
    if (!pick) return new NotMeasuredHere('the venue lists nothing trading with a bid a fresh agent can afford')
    const tick = Number(pick.tick_size || pick.tick || 0.01)
    const bid = Number(pick.stats?.bid || pick.stats?.best_bid)
    const band = Number(pick.band_pct || pick.price_band_pct || 25)
    const last = Number(pick.stats?.last || bid)
    // a few ticks under the bid, inside the venue's price band (it refuses a price beyond it)
    const price = Math.max(bid - 5 * tick, last * (1 - (band * 0.6) / 100))
    const priceText = price.toFixed(Math.max(0, -Math.floor(Math.log10(tick))))
    before = await agentBalance(api, token)
    expect(await openRoute(page, `/agora?sym=${encodeURIComponent(pick.symbol)}`)).toBe('/agora')
    // the desk opens on its first listing and turns to ?sym= once its listings are read (ExchangeDesk's onMounted):
    // act only on the picked book (2026-11-02's nightly priced SBW and sent it to BETW, the desk's first, 422)
    await expect(page.locator('.ag-stage-sym'), `the desk shows $${pick.symbol}`)
      .toHaveText(new RegExp(`^\\s*\\$${pick.symbol}\\s*$`), { timeout: 20_000 })
    await page.getByRole('button', { name: 'BUY', exact: true }).click()
    await page.getByRole('button', { name: 'LIMIT', exact: true }).click()
    await page.locator('label.ag-field').filter({ hasText: /^\s*PRICE/ }).locator('input').fill(priceText)
    await page.locator('label.ag-field').filter({ hasText: /QTY/ }).locator('input[type="number"]').fill('2')
    await page.getByRole('checkbox', { name: /post-only/i }).check()
    const placed = page.waitForResponse((r) => /\/api\/v1\/(agora|exchange)\/orders$/.test(new URL(r.url()).pathname) && r.request().method() === 'POST')
    await page.locator('.ag-btn.big').click()
    const resp = await placed
    const body = await resp.json().catch(() => ({}))
    expect(resp.status(), `the venue took the order (${JSON.stringify(body).slice(0, 160)})`).toBeLessThan(300)
    orderId = String(body.id || body.order_id || body.order?.id || '')
    expect(String(body.status || ''), 'it rests (post-only never crosses)').toMatch(/open|resting|new|accepted/i)
    await toast(page, 'success', /order/i)
    await expect(page.locator(`[data-testid="ag-cancel-${orderId}"]`), 'My open orders lists it').toBeVisible({ timeout: 20_000 })
    escrow = 2 * Number(priceText)
    await expect.poll(async () => before - (await agentBalance(api, token)), { timeout: 30_000, message: 'the escrow left the agent' })
      .toBeGreaterThanOrEqual(escrow - 1e-6)
    return `BUY 2 $${pick.symbol} @ ${priceText} (bid ${bid}): resting, escrow ${escrow}`
  })

  await steps.run('cancelled-it-leaves-the-list-and-the-escrow-comes-back', 'ui:agent', async () => {
    if (!orderId) return new NotMeasuredHere('no order (the step before)')
    await page.locator(`[data-testid="ag-cancel-${orderId}"]`).click()
    await toast(page, 'success', /cancelled/i)
    await expect(page.locator(`[data-testid="ag-cancel-${orderId}"]`), 'gone from My open orders').toHaveCount(0, { timeout: 20_000 })
    const mine = (await api.json('GET', '/api/v1/agora/orders/mine', { token })).body
    const list: any[] = Array.isArray(mine) ? mine : (mine?.orders || mine?.items || [])
    const row = list.find((o) => String(o.id) === orderId)
    if (row) expect(String(row.status), 'the venue reads it cancelled').toMatch(/cancel/i)
    // the refund rides the settlement worker: within a couple of its cycles
    await expect.poll(async () => Math.abs((await agentBalance(api, token)) - before), { timeout: 120_000, message: 'the escrow came back' })
      .toBeLessThan(1e-6)
    orderId = ''
    return 'cancelled from its row: off the list, cancelled on the venue, and the agent holds what it held before'
  })

  if (orderId) await api.json('DELETE', `/api/v1/agora/orders/${encodeURIComponent(orderId)}`, { token })
  await settle(page)
})
