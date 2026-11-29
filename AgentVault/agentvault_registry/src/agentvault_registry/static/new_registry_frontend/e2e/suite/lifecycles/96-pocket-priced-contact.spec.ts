/**
 * A priced first contact from Pocket (§FESUITE, 2026-10-13; found while taking journal 51's figures). A stranger's first
 * thread costs what the receiver's terms say: it is paid on the money rail first and then opened with the payment's
 * reference, which the registry checks at the receiver's ledger (§OURSTATE-5). B claims a handle and prices a first
 * contact at 1 of the frame's unit, paid to one of B's agents; A opens B's profile in Pocket, presses "Pay 1 ... and
 * message", sends from its own agent, and the thread opens on A's side; B's purse holds the price, once.
 * Red on every image before §REPATLANE-7 by design (measured on V0607): Pocket read the send's reference as transaction_id, which /teg/send never answers (it answers
 * transfer_id), so the payment went through and the profile said it "returned no reference, so the thread was not
 * opened" (since 61abfb4f, 2026-08-24). fix/after-v0606 §REPATLANE-7 reads transfer_id. Sandbox dust: one unit.
 */
import crypto from 'node:crypto'
import { test, expect } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { listOf, readBack } from '../support/social'
import { openRoute } from '../support/ui'

test('pocket_priced_contact_pays_then_opens_the_thread @phone-only', async ({ page, context, steps, api }) => {
  test.setTimeout(6 * 60_000)
  const unit = String((await api.json('GET', '/api/v1/public/registry-config')).body?.local_currency || '')
  if (!unit) {
    steps.notMeasured('priced-contact', 'ui:developer', 'registry-config names no local currency: a price needs its unit')
    return
  }
  const payer = await partyWith(api, 'pricepay', 1)
  const owner = await partyWith(api, 'priceown', 1)
  const [A] = payer.agents
  const [P] = owner.agents   // the purse B's terms are paid to
  const handle = `fes${crypto.randomBytes(4).toString('hex')}`
  let pBefore = 0
  let aBefore = 0

  await steps.run('b-prices-a-first-contact', 'ui:developer', async () => {
    const c = await api.json('POST', '/api/v1/chat/handles/claim', { token: owner.dev.token, body: { handle } })
    expect(c.status, `the handle (${JSON.stringify(c.body).slice(0, 160)})`).toBeLessThan(300)
    const t = await api.json('PUT', '/api/v1/chat/contact-policy/me', {
      token: owner.dev.token, body: { policy: 'priced', price: '1', currency: unit, purse_did: P.did } })
    expect(t.status, `the terms (${JSON.stringify(t.body).slice(0, 160)})`).toBeLessThan(300)
    const prof = await api.json('GET', `/api/v1/chat/handles/${handle}`, { token: payer.dev.token })
    expect(prof.body?.contact?.policy, `the terms a stranger reads (${JSON.stringify(prof.body?.contact || {}).slice(0, 160)})`).toBe('priced')
    await expect.poll(() => agentBalance(api, A.token), { timeout: 45_000, message: 'the payer holds its grant' }).toBeGreaterThan(2)
    pBefore = await agentBalance(api, P.token)
    aBefore = await agentBalance(api, A.token)
    return `@${handle} prices a first contact at 1 ${unit}, paid to ...${P.did.slice(-12)}`
  })

  await steps.run('a-pays-and-the-thread-opens', 'ui:developer', async () => {
    await seedSession(context, payer.dev.token)
    await seedVault(context, payer, A.did)
    await openRoute(page, `/pocket/ourchat?profile=@${handle}`)
    const go = page.locator('[data-testid="pp-message"]')
    await expect(go, 'the profile offers the paid first message').toBeVisible({ timeout: 30_000 })
    await expect(go).toContainText(new RegExp(`Pay 1 ${unit}`))
    await go.click()
    await expect(page.locator('.ps-sheet input.ps-amt'), 'the send sheet, for the price').toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet .ps-actions .ps-primary').click()
    await expect(page.locator('[data-testid="ps-assert"]'), 'the preview').toBeVisible({ timeout: 30_000 })
    await page.locator('.ps-sheet .ps-actions .ps-send').click()
    await expect.poll(async () => (await agentBalance(api, P.token)) - pBefore, { timeout: 60_000, message: "B's purse holds the price" })
      .toBeCloseTo(1, 6)
    // the thread: the page goes to it, or the profile says why it did not
    let said = ''
    await expect.poll(async () => {
      const err = page.locator('[data-testid="pp-err"]')
      if (await err.count()) { said = (await err.innerText()).replace(/\s+/g, ' ').slice(0, 200); return `the profile said: ${said}` }
      return /#\/pocket\/ourchat\/[^/?]+/.test(page.url()) ? 'opened' : 'waiting'
    }, { timeout: 45_000, message: 'the thread opens with the payment\'s reference' }).toBe('opened')
    const convId = (new URL(page.url()).hash.match(/#\/pocket\/ourchat\/([^/?]+)/) || [])[1] || ''
    const lanes = [...listOf((await readBack(api, '/api/v1/chat/conversations?state=active', payer.dev.token)).body, 'conversations'),
      ...listOf((await readBack(api, '/api/v1/chat/conversations?state=requests', payer.dev.token)).body, 'conversations')]
    expect(lanes.some((c: any) => String(c.id ?? c.conversation_id) === convId), `the payer's own list holds thread ${convId}`).toBe(true)
    const paid = aBefore - (await agentBalance(api, A.token))
    expect(paid, 'the payer paid the price and its fee, once').toBeGreaterThanOrEqual(1)
    expect(paid, 'not twice').toBeLessThan(2)
    expect((await agentBalance(api, P.token)) - pBefore, 'the purse was paid once').toBeCloseTo(1, 6)
    return `1 ${unit} reached B's purse once, and the thread ${convId.slice(0, 8)} opened with its reference`
  })
})
