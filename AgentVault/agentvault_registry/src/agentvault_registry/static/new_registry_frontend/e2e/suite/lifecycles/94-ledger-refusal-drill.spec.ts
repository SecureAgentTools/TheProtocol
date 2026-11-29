/**
 * The ledger cannot record, and the console says so (§LEDGERGATE, 2026-10-11; the request "make actions fail that have
 * event emissions while cqrs outbox to evenstore is unhealthy" and "test it somehow"). Runs ONLY inside a store-outage
 * drill (scratchpad/ledgergate/drill_store_outage_sbx.py sets FESUITE_LEDGER_DRILL=1 and a handshake directory): the
 * drill stops the frame's event store, the TEG's ledger gate (enforce) refuses every new value movement, and this
 * lifecycle meets that refusal as a person and as an SDK would:
 *   - the wire: /teg/transfer and /teg/send answer 503 with the TEG's sentence as it came (code word first) and a
 *     Retry-After header;
 *   - Pocket's send sheet says the sentence, never "the send may have gone through", and the warning toast carries the
 *     sentence alone (no wrapper JSON after it);
 *   - nothing moved: both balances are exactly what they were;
 *   - an AGORA order (a post-only limit BUY under the bid, from the desk) answers 503 with the sentence, its toast ends
 *     with it, nothing rests and nothing moved (V0598: the exchange mover passes the refusal on whole);
 *   - a first agent made meanwhile is owed its grant (initial_funding_status deferred, V0598's genesis_grants_owed);
 *   - when the store is back and the gate reopens, the same send settles once, and the owed grant arrives once.
 * Handshake files in FESUITE_LEDGER_DRILL_DIR: this lifecycle writes `ready` (accounts made, keys in the vault, grants
 * arrived) and `seen` (the refusal measured); the drill writes `refusing` (the TEG reads unhealthy) and `healthy` (the
 * store is back and the TEG reads ok from its leader), or `abort`.
 */
import * as fs from 'node:fs'
import * as path from 'node:path'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentHost, agentToken, registerDeveloper, seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { openRoute, recordToasts, pageNow, toastsSince } from '../support/ui'

const SENTENCE = 'The ledger cannot record this right now. Nothing was moved. Try again shortly.'
const DETAIL = `ledger_unavailable: ${SENTENCE}`
const DRILL = process.env.FESUITE_LEDGER_DRILL === '1'
const DIR = process.env.FESUITE_LEDGER_DRILL_DIR || ''

/** The toasts on screen now, as a person sees them. The console refreshes a toast identical to one already showing instead
 *  of adding a second (NotificationSystem's twin rule), so "toasts inserted since" cannot see a refusal that arrives while
 *  the previous step's identical toast is still up (drill 4, 2026-10-11). */
async function toastsOnScreen(page: import('@playwright/test').Page): Promise<string[]> {
  return page.evaluate(() => Array.from(document.querySelectorAll('[data-testid="toast"]'))
    .map((el) => (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 200))).catch(() => [] as string[])
}

function mark(name: string, body = ''): void {
  fs.writeFileSync(path.join(DIR, name), body || new Date().toISOString())
}

/** Wait for the drill's file (or its abort); false when the time ran out or the drill aborted. */
async function waitFor(name: string, ms: number, tick: (ms: number) => Promise<void>): Promise<boolean> {
  const t0 = Date.now()
  while (Date.now() - t0 < ms) {
    if (fs.existsSync(path.join(DIR, 'abort'))) return false
    if (fs.existsSync(path.join(DIR, name))) return true
    await tick(1_000)
  }
  return false
}

test('the_ledger_refusal_is_said_and_nothing_moves', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(15 * 60_000)
  if (!DRILL || !DIR || !fs.existsSync(DIR)) {
    steps.notMeasured('ledger-refusal', 'ui:agent',
      'runs only inside a store-outage drill (FESUITE_LEDGER_DRILL=1 with a handshake directory): the ledger must be down')
    return
  }
  // the refusal is the point: the gate's 503 on the sheet's send is expected here, and only the gate's, passed on whole
  // (its code word first and a Retry-After; capture.allow never accepts a 5xx). The page sends through /teg/send alone
  // (drill 2, 2026-10-11: a /teg/transfer allowance never matched); the wire checks below ride the API context, which
  // the capture does not see.
  capture.allowLedgerRefusal(/POST \/api\/v1\/teg\/send$/, 'the ledger gate refuses on purpose during the store-outage drill')
  capture.allowLedgerRefusal(/POST \/api\/v1\/(agora|exchange)\/orders$/, "the ledger gate refuses the order's escrow on purpose")
  // the desk asks for the venue's solvency card and reads a 404 as "this venue serves none" (as in 88)
  capture.allow(/GET \/api\/v1\/exchange\/solvency-card$/, 404, 'the venue serves no solvency card; the desk reads the 404 as none')
  // the listing an order is placed on, read before the outage (88's pick: trading, a bid, two points under 300)
  const listed = (await api.json('GET', '/api/v1/agora/listings')).body
  const rows: any[] = Array.isArray(listed) ? listed : (listed?.listings || listed?.items || [])
  const pick = rows.filter((r) => r.status === 'trading' && Number(r.stats?.bid || r.stats?.best_bid) > 0)
    .sort((a, b) => Number(a.stats?.bid || a.stats?.best_bid) - Number(b.stats?.bid || b.stats?.best_bid))
    .find((r) => Number(r.stats?.bid || r.stats?.best_bid) * 2 < 300)
  // the store is down on purpose: the console's live ledger socket (/ws/events, served by the store) cannot open meanwhile
  capture.allowConsole(/WebSocket connection to '[^']*\/ws\/events[^']*' failed/, "the frame's event store is down on purpose")
  const tick = (ms: number) => page.waitForTimeout(ms)
  const party = await partyWith(api, 'ledgerdrill', 2)
  const [A, B] = party.agents
  let aBefore = 0
  let bBefore = 0
  let refusing = false

  await steps.run('accounts-ready-before-the-outage', 'ui:agent', async () => {
    await expect.poll(() => agentBalance(api, A.token), { timeout: 60_000, message: 'the sender holds its grant' }).toBeGreaterThan(3)
    aBefore = await agentBalance(api, A.token)
    bBefore = await agentBalance(api, B.token)
    await seedSession(context, party.dev.token)
    await seedVault(context, party, A.did)
    await openRoute(page, `/pocket/pay?to=${encodeURIComponent(B.did)}`)
    await expect(page.locator('.ps-sheet input.ps-amt')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="ps-from"]')).toHaveValue(A.did)
    await recordToasts(page)
    mark('ready')
    return `sender ${aBefore}, receiver ${bBefore}; the sheet is open as the sender`
  })

  await steps.run('the-ledger-is-down', 'ui:agent', async () => {
    refusing = await waitFor('refusing', 240_000, tick)
    if (!refusing) return new NotMeasuredHere('the drill never said the TEG reads unhealthy (or it aborted): nothing to meet')
    return 'the drill stopped the store and the TEG reads unhealthy'
  })

  // the wire, as an SDK meets it (the headers too, so the raw request context)
  const wire = async (route: string, body: Record<string, unknown>) => {
    const r = await api.ctx.fetch(route, { method: 'POST', data: body, failOnStatusCode: false, maxRedirects: 0,
      headers: { authorization: `Bearer ${A.token}`, 'Idempotency-Key': `drill-${route.replace(/\W+/g, '-')}-${Date.now()}` } })
    let j: any = null
    try { j = await r.json() } catch { j = null }
    return { status: r.status(), retryAfter: r.headers()['retry-after'] || '', detail: typeof j?.detail === 'string' ? j.detail : JSON.stringify(j?.detail ?? j) }
  }

  await steps.check('the-transfer-wire-says-nothing-moved', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    // TEGTransferRequest: receiver_agent_id, amount as a string (a body that fails validation never reaches the gate)
    const w = await wire('/api/v1/teg/transfer', { receiver_agent_id: B.did, amount: '0.5', message: 'ledger drill' })
    const said = `${w.status} retry-after "${w.retryAfter}" detail ${w.detail.slice(0, 160)}`
    expect(w.status, said).toBe(503)
    expect(w.detail, said).toBe(DETAIL)
    expect(w.retryAfter, `a Retry-After on the wire: ${said}`).toMatch(/^\d+$/)
    return said
  })

  await steps.check('the-send-wire-says-nothing-moved', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    const w = await wire('/api/v1/teg/send', { receiver_did: B.did, amount: '0.5', message: 'ledger drill' })
    const said = `${w.status} retry-after "${w.retryAfter}" detail ${w.detail.slice(0, 200)}`
    expect(w.status, said).toBe(503)
    expect(w.detail, `the TEG's sentence as it came, not wrapped: ${said}`).toBe(DETAIL)
    expect(w.retryAfter, `a Retry-After on the wire: ${said}`).toMatch(/^\d+$/)
    return said
  })

  await steps.check('the-sheet-says-nothing-moved', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    const since = await pageNow(page)
    await page.locator('.ps-sheet input.ps-amt').fill('1.5')
    await page.locator('.ps-sheet .ps-actions .ps-primary').click()
    await expect(page.locator('[data-testid="ps-assert"]'), 'the preview (a dry run moves nothing)').toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet .ps-actions .ps-send').click()
    const result = page.locator('.ps-sheet .ps-result')
    await expect(result, 'the sheet answers').toBeVisible({ timeout: 45_000 })
    await page.waitForTimeout(1_500)   // the toast and the sheet answer from one response; read both after it
    const text = (await result.innerText()).replace(/\s+/g, ' ').trim()
    const toasts = await toastsSince(page, since)
    const said = `sheet "${text.slice(0, 200)}"; toasts ${JSON.stringify(toasts).slice(0, 300)}`
    expect(await page.locator('[data-testid="ps-unknown-outcome"]').count(), `never "may have gone through": ${said}`).toBe(0)
    // V0596 drew the wrapper's whole JSON here (the refusal inside "Transfer failed via bulk: ... 503: {...}")
    expect(text, `the sheet says the sentence and nothing else: ${said}`).toBe(SENTENCE)
    expect(toasts.filter((t) => t.endsWith(SENTENCE)).length, `ONE toast says the sentence: ${said}`).toBe(1)
    expect(toasts.some((t) => t.includes('ledger_unavailable')), `no toast shows the code word: ${said}`).toBe(false)
    expect(toasts.some((t) => /smart_send_method|\{"|\\"/.test(t)), `no wrapper JSON in a toast: ${said}`).toBe(false)
    expect(toasts.some((t) => /server error/i.test(t)), `never "Server Error": ${said}`).toBe(false)
    return said
  })

  await steps.check('nothing-moved', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    const a = await agentBalance(api, A.token)
    const b = await agentBalance(api, B.token)
    expect(a, 'the sender holds exactly what it held').toBe(aBefore)
    expect(b, 'the receiver holds exactly what it held').toBe(bBefore)
    return `sender ${a}, receiver ${b}: unchanged`
  })

  await steps.check('an-agora-order-says-nothing-moved', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    if (!pick) return new NotMeasuredHere('the venue lists nothing trading with a bid the sender can afford')
    const tick = Number(pick.tick_size || pick.tick || 0.01)
    const bid = Number(pick.stats?.bid || pick.stats?.best_bid)
    const band = Number(pick.band_pct || pick.price_band_pct || 25)
    const last = Number(pick.stats?.last || bid)
    const price = Math.max(bid - 5 * tick, last * (1 - (band * 0.6) / 100))
    const priceText = price.toFixed(Math.max(0, -Math.floor(Math.log10(tick))))
    const since = await pageNow(page)
    expect(await openRoute(page, `/agora?sym=${encodeURIComponent(pick.symbol)}`)).toBe('/agora')
    await page.getByRole('button', { name: 'BUY', exact: true }).click()
    await page.getByRole('button', { name: 'LIMIT', exact: true }).click()
    await page.locator('label.ag-field').filter({ hasText: /^\s*PRICE/ }).locator('input').fill(priceText)
    await page.locator('label.ag-field').filter({ hasText: /QTY/ }).locator('input[type="number"]').fill('2')
    await page.getByRole('checkbox', { name: /post-only/i }).check()
    const placed = page.waitForResponse((r) => /\/api\/v1\/(agora|exchange)\/orders$/.test(new URL(r.url()).pathname)
      && r.request().method() === 'POST', { timeout: 30_000 })
    await page.locator('.ag-btn.big').click()
    const resp = await placed
    const body = await resp.json().catch(() => ({}))
    await page.waitForTimeout(1_500)   // the toast answers from the same response; read it after
    // what is on screen now (the sheet's identical "Ledger busy" may still be up and is refreshed, not repeated), and what
    // was inserted since the order was placed (the desk's own toast would be new)
    const toasts = [...new Set([...(await toastsOnScreen(page)), ...(await toastsSince(page, since))])].filter(Boolean)
    const said = `${resp.status()} retry-after "${resp.headers()['retry-after'] || ''}" detail ${JSON.stringify(body?.detail).slice(0, 160)}; toasts ${JSON.stringify(toasts).slice(0, 300)}`
    expect(resp.status(), said).toBe(503)
    expect(body?.detail, `the TEG's sentence as it came: ${said}`).toBe(DETAIL)
    expect(resp.headers()['retry-after'] || '', `a Retry-After on the wire: ${said}`).toMatch(/^\d+$/)
    // V0598's desk said it twice: the client's "Ledger busy" and its own "Order rejected" with the raw detail (the code
    // word on screen); V0599's notification store says it once
    expect(toasts.filter((t) => t.endsWith(SENTENCE)).length, `ONE toast says the sentence: ${said}`).toBe(1)
    expect(toasts.some((t) => t.includes('ledger_unavailable')), `no toast shows the code word: ${said}`).toBe(false)
    expect(toasts.some((t) => /\{"|\\"|order deposit failed|exchange mover/i.test(t)), `no wrapper in a toast: ${said}`).toBe(false)
    expect(await page.locator('[data-testid^="ag-cancel-"]').count(), 'nothing rests on the desk').toBe(0)
    expect(await agentBalance(api, A.token), 'the sender holds exactly what it held').toBe(aBefore)
    return `BUY 2 $${pick.symbol} @ ${priceText}: ${said}`
  })

  let newcomer: { did: string, token: string } | null = null
  await steps.check('a-first-agent-is-owed-its-grant', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    const dev = await registerDeveloper(api, 'ledgerfirst')
    const bt = await api.json('POST', '/api/v1/onboard/bootstrap/request-token', { token: dev.token, body: { agent_type_hint: 'ledgerfirst' } })
    expect(bt.status, 'a bootstrap token while the ledger is down').toBe(200)
    const r = await api.json('POST', '/api/v1/onboard/create_agent', {
      headers: { 'Bootstrap-Token': bt.body.bootstrap_token },
      body: { agent_did_method: 'theprotocol', agent_host: agentHost('ledgerfirst') },
    })
    const said = `${r.status} funding ${r.body?.initial_funding_status} ref ${r.body?.faucet_transaction_id}`
    expect(r.status, `the agent is made while the ledger is down: ${said}`).toBeLessThan(300)
    expect(r.body?.initial_funding_status, `its grant is owed, not failed: ${said}`).toBe('deferred')
    expect(r.body?.faucet_transaction_id, said).toBe('deferred_ledger_unavailable')
    const token = await agentToken(api, { did: r.body.agent_did, clientId: r.body.client_id, clientSecret: r.body.client_secret })
    expect(await agentBalance(api, token), 'nothing granted yet').toBe(0)
    newcomer = { did: r.body.agent_did, token }
    return `${r.body.agent_did}: ${said}`
  })

  if (refusing) mark('seen')

  await steps.check('the-ledger-opens-again', 'ui:agent', async () => {
    if (!refusing) return new NotMeasuredHere('the ledger never went down')
    const back = await waitFor('healthy', 420_000, tick)
    if (!back) throw new Error('the drill never said the ledger is back (or it aborted)')
    // a fresh document: the sheet reached from a hash-only move keeps its last state (the refused preview)
    await page.goto('about:blank')
    await openRoute(page, `/pocket/pay?to=${encodeURIComponent(B.did)}`)
    await expect(page.locator('.ps-sheet input.ps-amt')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="ps-from"]')).toHaveValue(A.did)
    await page.locator('.ps-sheet input.ps-amt').fill('1.5')
    await page.locator('.ps-sheet .ps-actions .ps-primary').click()
    await expect(page.locator('[data-testid="ps-assert"]')).toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet .ps-actions .ps-send').click()
    await expect(page.locator('.ps-sheet .ps-result.ok'), 'the same send settles once the ledger records again').toBeVisible({ timeout: 60_000 })
    await expect.poll(async () => (await agentBalance(api, B.token)) - bBefore, { timeout: 60_000 }).toBeGreaterThan(0)
    const gain = (await agentBalance(api, B.token)) - bBefore
    expect(gain, 'one send arrived, not two').toBeCloseTo(1.5, 6)
    return `the receiver +${gain.toFixed(6)} after the ledger reopened`
  })

  await steps.check('the-owed-grant-arrives-once', 'ui:agent', async () => {
    if (!refusing || !newcomer) return new NotMeasuredHere('no first agent was made while the ledger was down')
    const n = newcomer
    // genesis_grant_retry asks every 30 s on a growing wait (30 s, 1, 2 min after each refusal)
    await expect.poll(() => agentBalance(api, n.token), { timeout: 300_000, intervals: [5_000], message: 'the owed grant arrives' })
      .toBe(aBefore)
    await page.waitForTimeout(45_000)   // a worker cycle and more: a second payment would show by now
    const after = await agentBalance(api, n.token)
    expect(after, 'paid once, not twice').toBe(aBefore)
    return `${n.did} holds ${after}: the frame's grant (${aBefore}, as the sender's), once`
  })

  steps.assertChecks()
})
