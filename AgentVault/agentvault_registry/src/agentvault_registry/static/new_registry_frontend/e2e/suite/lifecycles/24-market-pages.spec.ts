/**
 * The public commerce pages a visitor meets before an account (§FESUITE): the service showcase and the AGORA listings.
 * The showcase states what the frame offers: where the frame switched its live calls off, the page says so before a
 * press and nothing is called; where they run, a free call answers. The listings page shows the venue's trading
 * listings as the API states them and its door leads to the desk. Buying a paid service needs a service agent this
 * frame can reach: where there is none, that is recorded as not measured, with the frame's own reason.
 *
 * agentvault2-5b, 2026-10-25: two halves this file promised and did not measure, found once agentvault2-66 gave sbx-alpha
 * a paid showcase service of its own (WeatherAgent, 0.5 SBXA, since 09:50Z):
 *   - "a free call answers" was `toContainText(/./)` on a card that always holds text, so it could not fail. It now
 *     waits for the page's own POST /public/showcase/call and the card's answer (.svc-res), and an answer that is an
 *     error (.svc-res.is-fail) is a red. The answer must come from this frame: a showcase that cannot pay relays the
 *     call to SHOWCASE_RELAY_URL (production EU by default) and marks it relayed_from, and a sandbox must never reach
 *     production (fes-20261025T100011Z-490f's "SETTLED" on sbx-alpha was EU's answer, paid by EU: agentvault2-66).
 *   - buy-a-paid-service was only ever a NOT MEASURED line for a frame with no service agent; on a frame with one it
 *     said nothing at all, so the gap read as closed. a_member_buys_a_paid_service now buys one through the console's
 *     door (Discovery's DID lookup, the agent card's Engage, BuyServicePanel) and reads it settled three ways: the
 *     page's receipt and its token row (/a2a-payment/my-tokens), the buyer's balance moving by what was paid, and the
 *     ledger holding the settlement's transaction (/developers/me/activity, the buyer's own events).
 */
import { test, expect } from '../support/fixtures'
import { stillFrame } from '../support/commerce'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, agentToken, createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { actingAgent } from '../support/pages'
import { firstOf, openRoute, settle } from '../support/ui'

test('market_pages_for_a_visitor', async ({ page, steps, api, a11y }) => {
  test.setTimeout(4 * 60_000)
  const showcase = (await api.json('GET', '/api/v1/public/showcase/agents')).body || {}

  await steps.run('the-showcase-says-what-it-offers', 'ui:public', async () => {
    const calls: string[] = []
    page.on('request', (r) => { if (/\/public\/showcase\/call/.test(r.url())) calls.push(r.url()) })
    await openRoute(page, '/services')
    const first = page.locator('.svc-card').first()
    await expect(first.locator('.svc-card-head'), 'the catalog renders').toBeVisible({ timeout: 30_000 })
    // the first service opens with the page; its head toggles it
    if ((await first.locator('.svc-card-head').getAttribute('aria-expanded')) !== 'true') await first.locator('.svc-card-head').click()
    const run = first.locator('.svc-btn')
    await expect(run).toBeVisible()
    if (showcase.enabled === false) {
      await expect(page.locator('[data-testid="svc-showcase-off"]'), 'the page says live calls are off here').toBeVisible()
      await expect(run, 'a service that cannot be called offers no run').toBeDisabled()
      expect(calls, 'nothing is called').toEqual([])
      await stillFrame(page)
      await a11y(page, 'services-off')
      return `live calls off on this frame: "${String(showcase.reason || '').slice(0, 60)}"`
    }
    // V0641 (agentvault2-66's D6-831): an entry this frame cannot call (authorize would refuse its payee, or the frame has
    // no payer and names no relay) is listed callable:false with its reason; the card says it, offers no run, and
    // nothing is called. A registry before V0641 sends no `callable`, and the entry is called as before.
    const uncallable = first.locator('[data-testid="svc-uncallable"]')
    if (await uncallable.count()) {
      const said = ((await uncallable.innerText()) || '').replace(/\s+/g, ' ').trim()
      const reasons = (showcase.agents || []).filter((a: any) => a?.callable === false)
        .map((a: any) => String(a.reason || 'This frame cannot make a paid call to this agent.').replace(/\s+/g, ' ').trim())
      expect(reasons.length, 'the listing names a service this frame cannot call').toBeGreaterThan(0)
      expect(reasons, 'the card says the listing\'s own reason').toContain(said)
      await expect(run, 'a service that cannot be called offers no run').toBeDisabled()
      expect(calls, 'nothing is called').toEqual([])
      await stillFrame(page)
      await a11y(page, 'services-uncallable')
      return `the first service cannot be called on this frame, and its card says why: "${said.slice(0, 100)}"`
    }
    if (await first.locator('.svc-chip').count()) await first.locator('.svc-chip').first().click()
    const answered = page.waitForResponse((r) => r.request().method() === 'POST' && /\/public\/showcase\/call$/.test(new URL(r.url()).pathname),
      { timeout: 45_000 })
    await run.click()
    const res = await answered
    // the answer must come from THIS frame: a showcase that cannot pay relays the call to SHOWCASE_RELAY_URL (by
    // default production EU) and says so in relayed_from. fes-20261025T100011Z-490f read such an answer as a pass:
    // sbx-alpha had no payer, EU paid its own WeatherAgent 0.5 ECU (agentvault2-66's read, 2026-10-25)
    const answer: any = await res.json().catch(() => null)
    expect(answer?.relayed_from, `the call is answered on this frame, not relayed to ${answer?.relayed_from} (${answer?.relay_reason})`).toBeFalsy()
    const card = first.locator('.svc-res')
    await expect(card, 'the card shows the answer the page received').toBeVisible({ timeout: 30_000 })
    const said = ((await card.innerText()) || '').replace(/\s+/g, ' ').trim()
    expect(await first.locator('.svc-res.is-fail').count(), `the answer is not an error: POST /public/showcase/call answered ${res.status()}, the card says "${said.slice(0, 160)}"`).toBe(0)
    // V0641: the state pill says SETTLED only for a call whose payment settled (the answer's own `paid`), never from the
    // task's state (V0640 printed SETTLED over a call this frame never paid); a registry before V0641 draws no such pill
    const pill = first.locator('[data-testid="svc-res-state"]')
    if (await pill.count()) {
      const state = ((await pill.innerText()) || '').trim()
      if (answer?.paid === true) expect(state, 'a paid call reads SETTLED').toBe('SETTLED')
      else expect(state, `a call the answer does not call paid never reads SETTLED (paid=${JSON.stringify(answer?.paid)})`).not.toBe('SETTLED')
    }
    await stillFrame(page)
    await a11y(page, 'services-on')
    return `live calls on; POST /public/showcase/call answered ${res.status()} and the card shows "${said.slice(0, 80)}" (${calls.length} call(s))`
  })

  await steps.run('the-listings-the-venue-trades', 'ui:public', async () => {
    const r = await api.json('GET', '/api/v1/agora/listings')
    const trading = (r.body?.listings || []).filter((l: any) => l.status === 'trading')
    await openRoute(page, '/agora/listings')
    if (!trading.length) {
      await expect(page.locator('.sd-empty')).toBeVisible({ timeout: 30_000 })
      return 'no trading listing on this venue; the page says so'
    }
    const sample = trading.slice(0, 3)
    for (const l of sample) {
      await expect(page.locator('.sd-card').filter({ hasText: `$${l.symbol}` }).first(), `$${l.symbol} is listed`).toBeVisible({ timeout: 30_000 })
    }
    await page.getByRole('searchbox', { name: /search ticker/i }).fill(sample[0].symbol)
    await expect(page.locator('.sd-card').filter({ hasText: `$${sample[0].symbol}` }).first()).toBeVisible()
    await stillFrame(page)
    await a11y(page, 'agora-listings')
    return `${trading.length} trading listing(s); ${sample.map((l: any) => '$' + l.symbol).join(', ')} on the page`
  })
})

/** The buyer's own ledger events (newest first, its own agent's aggregate), as the registry relays them. */
async function ledgerHolds(api: any, devToken: string, did: string, needle: string): Promise<{ found: string; read: string }> {
  const r = await api.json('GET', `/api/v1/developers/me/activity?${new URLSearchParams({ agent_did: did, limit: '50' })}`, { token: devToken })
  const events: any[] = Array.isArray(r.body?.events) ? r.body.events : []
  const hit = events.find((e) => JSON.stringify(e).includes(needle))
  return {
    found: hit ? String(hit.event_type || hit.type || hit.eventType || 'an event') : '',
    read: `activity answered ${r.status}, ${events.length} event(s)${r.body?.error ? `, error "${String(r.body.error).slice(0, 60)}"` : ''}`,
  }
}

test('a_member_buys_a_paid_service', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const showcase = (await api.json('GET', '/api/v1/public/showcase/agents')).body || {}
  const listed: any[] = Array.isArray(showcase.agents) ? showcase.agents : []
  const svc = listed.find((a) => typeof a?.did === 'string' && a.did.startsWith('did:') && Number(a?.price) > 0)
  if (!svc) {
    steps.notMeasured('buy-a-paid-service', 'ui:agent', `no paid service agent this frame can reach (${showcase.enabled === false
      ? String(showcase.reason || 'showcase off') : `${listed.length} listed, none priced with a DID`}); the buy door (BuyServicePanel) needs one`)
    return
  }
  const dev = await registerDeveloper(api, 'buyer')
  const agent = await createAgentApi(api, dev, 'buyer')
  const tok = await agentToken(api, agent)
  const before = await agentBalance(api, tok)
  await seedSession(context, dev.token)
  // the buyer's browser holds its agent's secret, as where the agent was made: the buy door (usePocketAgent) acts only
  // with a saved secret, and an owned agent signed in through the session without one is refused there ("No agent
  // with stored credentials yet", fes-20261025T100011Z-490f, V0639 on sbx-alpha), a console defect of its own
  await seedVault(context, api, dev, [agent])
  await seedActiveAgent(context, agent.did)

  await steps.run('buy-a-paid-service', 'ui:agent', async () => {
    if (!(before > 0)) return new NotMeasuredHere(`the buyer's agent holds ${before} on this frame (no genesis grant): nothing to pay ${svc.price} ${svc.currency} with`)
    const at = await openRoute(page, '/discover')
    if (at !== '/discover') throw new Error(`the console showed ${at} for /discover`)
    await expect.poll(() => actingAgent(page), { timeout: 30_000, message: 'the console acts as the buyer\'s agent' }).toBe(agent.did)
    // the service agent is unlisted in discovery: a person reaches it by its DID (the showcase publishes it)
    const lookup = page.getByPlaceholder('Enter DID...')
    await lookup.fill(svc.did)
    await lookup.press('Enter')
    const engage = page.getByTestId('adm-engage-go')
    await expect(engage, 'the agent card offers its engage door').toBeEnabled({ timeout: 30_000 })
    await engage.click()
    const panel = page.getByTestId('bsp')
    // V0641 (agentvault2-66's D6-831): a payee authorize would refuse is quoted can_buy false with authorize's sentence,
    // and the door says it before any press (bsp-quote-error, no Buy); the purchase is then not measurable here
    const priced = panel.getByTestId('bsp-price-yours')
    const refused = panel.getByTestId('bsp-quote-error')
    if (await firstOf(page, [priced, refused], 30_000) === 1) {
      const why = ((await refused.innerText()) || '').replace(/\s+/g, ' ').trim()
      expect(await panel.getByTestId('bsp-go').count(), 'no Buy offered for a service the door cannot sell').toBe(0)
      return new NotMeasuredHere(`the door says before any press that ${svc.name} cannot be bought here: "${why.slice(0, 160)}"`)
    }
    await expect(priced, 'the door prices the service').toBeVisible({ timeout: 30_000 })
    const quoted = (await panel.getByTestId('bsp-price-yours').innerText()).replace(/\s+/g, ' ').trim()
    await panel.getByTestId('bsp-prompt').fill('weather in Berlin')
    const bought = page.waitForResponse((r) => r.request().method() === 'POST' && /\/a2a-payment\/buy$/.test(new URL(r.url()).pathname),
      { timeout: 150_000 })
    await panel.getByTestId('bsp-go').click()
    const res = await bought
    const body: any = await res.json().catch(() => null)
    expect(res.status(), `POST /a2a-payment/buy answered ${res.status()}: ${JSON.stringify(body).slice(0, 200)}`).toBe(200)
    expect(body?.ok, `the purchase is done (stage ${body?.stage}: "${String(body?.error || '').slice(0, 120)}")`).toBe(true)
    await expect(panel.getByTestId('bsp-receipt'), 'the receipt shows').toBeVisible({ timeout: 30_000 })
    await expect(panel.getByTestId('bsp-result'), 'the answer shows').toBeVisible()
    const paid = Number(body.paid_amount)
    expect(Number.isFinite(paid) && paid > 0, `the receipt names what was paid (${body.paid_amount} ${body.paid_currency})`).toBe(true)
    // settled, three ways: the token row, the buyer's balance, the ledger
    await expect.poll(async () => {
      const r = await api.json('GET', '/api/v1/a2a-payment/my-tokens', { token: tok })
      const row = (Array.isArray(r.body) ? r.body : []).find((x: any) => x?.token_id === body.token_id)
      return String(row?.status || `no row (${r.status})`).toUpperCase()
    }, { timeout: 60_000, message: `the payment token ${String(body.token_id).slice(0, 8)} reads SETTLED` }).toBe('SETTLED')
    await expect(panel.getByTestId('bsp-settlement'), 'the receipt says settled').toContainText(/settled/i, { timeout: 30_000 })
    const after = await agentBalance(api, tok)
    const spent = +(before - after).toFixed(6)
    // what the buyer paid, and at most the transfer fee's ceiling (5 %) on top: never less, never far more
    expect(spent >= paid - 1e-9 && spent <= paid * 1.05 + 1e-6,
      `the buyer's balance moved by what it paid: ${before} -> ${after} (spent ${spent}), paid ${body.paid_amount} ${body.paid_currency}`).toBe(true)
    // the settlement's transaction: named by /buy when it settled inline; when it settled in the background (/buy
    // answered "settling", D6-839) the transfer carries the token in its message instead
    // (routers/a2a_payment.py _settlement_message: "A2A service payment (token=<first 8 of its id>, ...)")
    const needle = String(body.settlement_tx_id || '') || `token=${String(body.token_id || '').slice(0, 8)}`
    expect(needle.length > 'token='.length, 'the purchase names its settlement\'s transaction or its token').toBe(true)
    let ledger = { found: '', read: '' }
    await expect.poll(async () => { ledger = await ledgerHolds(api, dev.token, agent.did, needle); return ledger.found },
      { timeout: 60_000, message: `the ledger holds the settlement's transaction ${needle.slice(0, 12)}` }).not.toBe('')
    return `bought ${svc.name} quoted "${quoted}": paid ${body.paid_amount} ${body.paid_currency}, token ${String(body.token_id).slice(0, 8)} SETTLED, `
      + `balance ${before} -> ${after}, the ledger's ${ledger.found} names ${needle.startsWith('token=') ? `the token ${needle.slice(6)} (settled in the background)` : `transaction ${needle.slice(0, 12)}`} (${ledger.read})`
  })
  await settle(page)
})
