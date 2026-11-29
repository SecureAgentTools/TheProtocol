/**
 * A passport trade round trip, dust (§FESUITE V0595; the request 2026-10-11: "cross frame passport trade tests approved.
 * residue removal approval included"). A member's agent on this frame buys ONE point of a listing on the peer frame's
 * market from the console (AGORA Listings: Passport Buy; the home relays the order to that market and funds its
 * gateway over the FX rail), priced through the market's best ask so it fills when it opens:
 *   - the market opens and fills it (its own order status, read through the home);
 *   - the point is sold back on that market through its best bid (over the API: the console offers no passport sell),
 *     and the sale fills;
 *   - the residue comes home: the funding's FX buffer, the price improvement and the sale's proceeds park on the
 *     market's gateway as the agent's credits and repatriate (refund_terminal_buys, repatriate_gateway_credits), so the
 *     agent ends with less than it started only by the spread, the fees and the FX legs, and the market holds no
 *     position of it;
 *   - both ledgers hold (the independent auditor: delta 0.0 and atomic delta 0.0 on both frames).
 * Whatever a step left (an order that did not fill, a point not sold, a credit not home in time) goes into the run's
 * ledger with its id, never silently. NOT MEASURED without a peer frame, where passport trading is off here, or where the
 * peer's market has no listing with both an ask and a bid within the dust cap. Runs only when asked
 * (FESUITE_PASSPORT_TRADE=1): the nightly's every-lifecycle pass reports it NOT MEASURED, not a dust trade every night.
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, ledger, seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { PASSPORT_TRADE, PEER_API_URL, PEER_URL } from '../support/env'
import { openRoute, settle, toast } from '../support/ui'

/** the most a dust point may cost on the peer's market, in its unit */
const DUST_CAP = 25
/** how long a cross-frame passport order may take to open and fill, and the residue to come home */
const FILL_WITHIN_MS = 12 * 60_000
const HOME_WITHIN_MS = 12 * 60_000
const AUDITOR = 'https://auditor.theprotocol.cloud/api/auditor/latest'

const norm = (s: string) => s.toLowerCase().replace(/[\s_]+/g, '-').trim()
const num = (v: unknown) => Number(v)

interface Book { bids: Array<{ price: string; qty: number }>; asks: Array<{ price: string; qty: number }> }

test('passport_trade_round_trip', async ({ page, context, steps, api }) => {
  test.setTimeout(45 * 60_000)
  if (!PASSPORT_TRADE) {
    steps.notMeasured('passport-trade', 'ui:agent', 'runs only when asked (FESUITE_PASSPORT_TRADE=1): it moves dust across frames and can take 45 min')
    return
  }
  if (!PEER_URL || !PEER_API_URL) {
    steps.notMeasured('passport-trade', 'ui:agent', 'no peer frame configured (FESUITE_PEER_URL): a passport trade needs a foreign market')
    return
  }
  const peerCtx = await pwRequest.newContext({ baseURL: PEER_API_URL })
  const peer = new Api(peerCtx)
  const here = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const there = (await peer.json('GET', '/api/v1/public/registry-config')).body || {}
  const homeCcy = String(here.local_currency || '')
  let buyId = ''
  let sellId = ''
  let venueName = ''
  let symbol = ''
  let start = 0
  let sentAmount = 0

  try {
    // the peer's market as THIS registry names it (its own peer row), and a listing with an ask and a bid under the cap
    const fed = await api.json('GET', '/api/v1/exchange/federation-tickers')
    const venues: any[] = fed.body?.venues || []
    const venue = venues.find((v) => norm(String(v.venue)) === norm(String(there.registry_name || '')) && norm(String(v.venue)) !== norm(String(here.registry_name || '')))
    if (!venue) {
      steps.notMeasured('passport-trade', 'ui:agent', `this registry lists no market named for the peer (${there.registry_name}); venues: ${venues.map((v) => v.venue).join(', ')}`)
      return
    }
    venueName = String(venue.venue)
    let best: { symbol: string; ask: number; bid: number; tick: number } | null = null
    for (const l of (venue.listings || []) as any[]) {
      if (l.status && l.status !== 'trading') continue
      const b = await peer.json('GET', `/api/v1/exchange/listings/${encodeURIComponent(l.symbol)}/book`)
      const book = b.body as Book
      const ask = num(book?.asks?.[0]?.price)
      const bid = num(book?.bids?.[0]?.price)
      if (!(ask > 0 && bid > 0 && ask <= DUST_CAP)) continue
      if (!best || ask < best.ask) best = { symbol: String(l.symbol), ask, bid, tick: num(l.tick) || 0.01 }
    }
    if (!best) {
      steps.notMeasured('passport-trade', 'ui:agent', `no listing on ${venueName} has both an ask and a bid with the ask under ${DUST_CAP}`)
      return
    }
    symbol = best.symbol
    const roundUp = (p: number) => (Math.ceil(p / best!.tick) * best!.tick).toFixed(2)
    const roundDown = (p: number) => (Math.floor(p / best!.tick) * best!.tick).toFixed(2)

    const buyer = await partyWith(api, 'ppbuyer', 1)
    const [A] = buyer.agents
    const status = async (ids: string[]) => {
      const r = await api.json('POST', '/api/v1/agora/passport/order-status', { token: A.token, body: { venue_registry: venueName, order_ids: ids } })
      return (r.body?.orders || []) as Array<{ order_id: string; status: string; filled_qty: number; remaining: number }>
    }
    const position = async () => {
      const r = await api.json('GET', `/api/v1/agora/passport/portfolio?venue_registry=${encodeURIComponent(venueName)}`, { token: A.token })
      if (r.status !== 200) return null
      const p = ((r.body?.positions || []) as any[]).find((x) => x.symbol === symbol)
      return p ? num(p.qty) + num(p.locked_qty || 0) : 0
    }

    await steps.run('the-buyer-holds-its-grant', 'ui:agent', async () => {
      await expect.poll(() => agentBalance(api, A.token), { timeout: 60_000, message: 'the genesis grant arrives' }).toBeGreaterThan(best!.ask * 3)
      start = await agentBalance(api, A.token)
      return `the buyer holds ${start} ${homeCcy}; buying 1 ${symbol} on ${venueName} (ask ${best!.ask}, bid ${best!.bid})`
    })

    await steps.run('a-passport-buy-relayed-from-the-console', 'ui:agent', async () => {
      await seedSession(context, buyer.dev.token)
      await seedVault(context, buyer, A.did)
      await openRoute(page, `/agora/listings?venue=${encodeURIComponent(venueName)}`)
      const card = page.locator('.sd-card').filter({ has: page.locator('.sd-sym', { hasText: new RegExp(`^\\$${symbol}$`) }) })
        .filter({ hasNot: page.locator('.sd-venue.home') }).first()
      await expect(card, `the ${symbol} card of ${venueName}`).toBeVisible({ timeout: 30_000 })
      await card.locator('.sd-btn.passport').click()
      const modal = page.locator('.sd-modal[aria-label="Passport buy"]')
      await expect(modal).toBeVisible()
      await modal.locator('input[type="number"]').fill('1')
      // through the ask: the order fills where it opens at the resting ask, and the price improvement repatriates
      await modal.locator('input[inputmode="decimal"]').fill(roundUp(best!.ask * 1.05))
      const sent = page.waitForResponse((r) => r.request().method() === 'POST' && /\/api\/v1\/agora\/passport\/orders$/.test(new URL(r.url()).pathname), { timeout: 90_000 })
      await modal.locator('.sd-modal-row .sd-btn.passport').click()
      const resp = await sent
      const body = await resp.json().catch(() => ({}))
      expect(resp.status(), `the relay: ${JSON.stringify(body).slice(0, 240)}`).toBe(200)
      buyId = String(body.order_id || '')
      sentAmount = num(body.sent_amount)
      expect(buyId, 'the market answered with its order id').not.toBe('')
      ledger('passport_order', { side: 'buy', venue: venueName, symbol, order_id: buyId, sent: body.sent_amount, sent_currency: body.sent_currency })
      const said = await toast(page, 'success', /relayed/i)
      return `"${said.slice(0, 80)}": order ${buyId} on ${venueName}, ${body.required_amount} ${body.required_currency} required, ${body.sent_amount} ${body.sent_currency} sent to the market's gateway`
    })

    await steps.run('the-market-opens-and-fills-it', 'ui:agent', async () => {
      const t0 = Date.now()
      let last = ''
      while (Date.now() - t0 < FILL_WITHIN_MS) {
        const o = (await status([buyId]))[0]
        last = o ? `${o.status} (filled ${o.filled_qty})` : 'not reported'
        if (o?.status === 'filled') return `filled on ${venueName} after ${Math.round((Date.now() - t0) / 1000)} s`
        if (o && ['cancelled', 'expired', 'rejected'].includes(o.status)) throw new Error(`the market ended the buy as ${o.status}: its funding is refunded on the rail (ledger: order ${buyId})`)
        await page.waitForTimeout(20_000)
      }
      throw new Error(`the buy did not fill in ${FILL_WITHIN_MS / 60_000} min (last: ${last}; ledger: order ${buyId})`)
    })

    await steps.run('the-point-is-sold-back-and-the-sale-fills', 'ui:agent', async () => {
      const b = (await peer.json('GET', `/api/v1/exchange/listings/${encodeURIComponent(symbol)}/book`)).body as Book
      const bid = num(b?.bids?.[0]?.price)
      if (!(bid > 0)) return new NotMeasuredHere(`no bid on ${symbol} now: the point stays on ${venueName} (ledger: the buy ${buyId})`)
      const r = await api.json('POST', '/api/v1/agora/passport/orders', {
        token: A.token, body: { venue_registry: venueName, listing: symbol, qty: 1, price: roundDown(bid * 0.95), side: 'sell' },
      })
      expect(r.status, `the sell relay: ${JSON.stringify(r.body).slice(0, 240)}`).toBe(200)
      sellId = String(r.body?.order_id || '')
      ledger('passport_order', { side: 'sell', venue: venueName, symbol, order_id: sellId })
      const t0 = Date.now()
      while (Date.now() - t0 < FILL_WITHIN_MS) {
        const o = (await status([sellId]))[0]
        if (o?.status === 'filled') return `sold through the bid (${bid}): filled after ${Math.round((Date.now() - t0) / 1000)} s`
        if (o && ['cancelled', 'expired', 'rejected'].includes(o.status)) throw new Error(`the market ended the sale as ${o.status} (ledger: order ${sellId})`)
        await page.waitForTimeout(15_000)
      }
      throw new Error(`the sale did not fill in ${FILL_WITHIN_MS / 60_000} min (ledger: order ${sellId}): the point rests on ${venueName}`)
    })

    await steps.run('the-residue-comes-home', 'ui:agent', async () => {
      if (!sellId) return new NotMeasuredHere('nothing was sold back (the step before)')
      // the proceeds and the funding's leftovers repatriate on the gateway-credit rail; wait for the balance to settle
      const t0 = Date.now()
      let prev = -1
      let steady = 0
      let now = await agentBalance(api, A.token)
      while (Date.now() - t0 < HOME_WITHIN_MS) {
        now = await agentBalance(api, A.token)
        steady = now === prev ? steady + 1 : 0
        prev = now
        // home again: at least half of what was sent came back, and nothing moved for a minute
        if (start - now < sentAmount / 2 && steady >= 3) break
        await page.waitForTimeout(20_000)
      }
      const spent = start - now
      const held = await position()
      if (held === null) throw new Error('the market\'s portfolio for the agent could not be read through the home')
      expect(held, `the agent holds no ${symbol} on ${venueName}`).toBe(0)
      expect(spent, `the round trip cost more than half of what was sent (${sentAmount}): the residue did not come home within ${HOME_WITHIN_MS / 60_000} min`).toBeLessThan(sentAmount / 2)
      expect(spent, 'a round trip through the spread costs something').toBeGreaterThan(0)
      return `the round trip cost ${spent.toFixed(6)} ${homeCcy} of ${sentAmount} sent (the spread, the fees, the FX legs); no ${symbol} left on ${venueName}`
    })

    await steps.run('both-ledgers-hold', 'ui:agent', async () => {
      const ctx = await pwRequest.newContext()
      try {
        const r = await ctx.get(AUDITOR, { timeout: 20_000 })
        const all = (await r.json()) as Record<string, { delta: number; atomic_delta: number; status: string }>
        const frames = [here.registry_name, there.registry_name].map((n) => norm(String(n || '')))
        // the auditor names frames by its own slots (sbx-alpha, sbx-beta); a slot is read when its name is one of ours
        const slot = (n: string) => Object.keys(all).find((k) => norm(k) === n || n.startsWith(norm(k).replace(/^sbx-/, 'sandbox-')))
        const rows = frames.map((n) => [n, slot(n)] as const)
        const missing = rows.filter(([, s]) => !s).map(([n]) => n)
        if (missing.length) return new NotMeasuredHere(`the auditor keeps no slot for ${missing.join(', ')} (its slots: ${Object.keys(all).join(', ')})`)
        for (const [n, s] of rows) {
          const a = all[s!]
          expect(a.delta, `${n}: the ledger's delta`).toBe(0)
          expect(a.atomic_delta, `${n}: the atomic delta`).toBe(0)
        }
        return rows.map(([n, s]) => `${n} (${s}): delta ${all[s!].delta}, atomic ${all[s!].atomic_delta}`).join('; ')
      } finally {
        await ctx.dispose()
      }
    })
  } finally {
    // what this run left on the market is named in the ledger above; the overage and refunds repatriate on their own rail
    await peerCtx.dispose()
  }
  await settle(page)
})
