/**
 * Money across frames from the wallet (§FESUITE, 2026-10-10; his batch: "a cross-frame wallet send with a tiny sandbox
 * amount"). 23-forex quotes a peer recipient and sends nothing; 09-wallet sends between a person's own agents. Here a
 * member on this frame sends 1 to an agent on the peer frame (another currency) from Pocket's send sheet: the preview
 * names the cross-frame route and what arrives, as the API's own dry run states them; the send settles; the sender holds
 * less and the recipient, read on the PEER with its own token, holds more. Sandbox dust: one unit.
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { NotMeasuredHere } from '../support/steps'
import { agentBalance, seedSession } from '../support/accounts'
import { partyWith, seedVault } from '../support/commerce'
import { PEER_API_URL, PEER_URL, adminCredentials } from '../support/env'
import { openRoute } from '../support/ui'

test('wallet_send_across_frames', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(6 * 60_000)
  if (!PEER_URL || !PEER_API_URL) {
    steps.notMeasured('cross-frame-send', 'ui:agent', 'no peer frame configured (FESUITE_PEER_URL): a cross-frame recipient needs one')
    return
  }
  const peerCtx = await pwRequest.newContext({ baseURL: PEER_API_URL })
  const peer = new Api(peerCtx)
  try {
    const sender = await partyWith(api, 'xfsender', 1)
    const recipient = await partyWith(peer, 'xfrecipient', 1)
    const [A] = sender.agents
    const [R] = recipient.agents
    let aBefore = 0
    let rBefore = 0
    let dry: any = null
    let known = false

    // a peer agent made a moment ago reaches this registry with the federation card sync ("If the agent was just created
    // on a peer, wait for federation card sync (or trigger it) and retry", smart_transfer.py): the shared admin triggers
    // it over the API (POST /federation/sync/trigger, at most once per 30 s), bounded
    await steps.run('the-recipient-reaches-this-registry', 'ui:agent', async () => {
      const admin = adminCredentials()
      const adminToken = admin ? await api.login(admin.email, admin.password) : ''
      const t0 = Date.now()
      let last = ''
      let triggers = 0
      while (Date.now() - t0 < 240_000) {
        const d = await api.json('POST', '/api/v1/teg/send', { token: A.token, body: { receiver_did: R.did, amount: '1', dry_run: true } })
        if (d.status === 200) { known = true; dry = d.body; break }
        last = `${d.status} ${JSON.stringify(d.body?.error?.detail ?? d.body?.detail ?? d.body).slice(0, 160)}`
        if (adminToken) {
          const tr = await api.json('POST', '/api/v1/federation/sync/trigger', { token: adminToken, body: { cascade: false } })
          if (tr.status === 200) triggers += 1
        }
        await page.waitForTimeout(35_000)
      }
      if (!known) return new NotMeasuredHere(`the peer's new agent did not reach this registry in 4 min (${triggers} sync trigger(s)); the last dry run: ${last}`)
      return `the peer's new agent is known here after ${Math.round((Date.now() - t0) / 1000)} s (${triggers} sync trigger(s))`
    })

    await steps.run('both-sides-hold-their-grants', 'ui:agent', async () => {
      if (!known) return new NotMeasuredHere('the recipient never reached this registry (the step above)')
      await expect.poll(() => agentBalance(api, A.token), { timeout: 45_000, message: 'the sender holds its grant' }).toBeGreaterThan(2)
      aBefore = await agentBalance(api, A.token)
      rBefore = await agentBalance(peer, R.token)
      return `the sender holds ${aBefore} here; the recipient holds ${rBefore} on the peer`
    })

    await steps.run('the-preview-names-the-cross-frame-route', 'ui:agent', async () => {
      if (!known) return new NotMeasuredHere('the recipient never reached this registry')
      const d = await api.json('POST', '/api/v1/teg/send', { token: A.token, body: { receiver_did: R.did, amount: '1', dry_run: true } })
      expect(d.status, `the API's own dry run: ${JSON.stringify(d.body).slice(0, 200)}`).toBe(200)
      dry = d.body
      expect(String(dry?.method || ''), 'a peer recipient is not a local transfer').not.toBe('local')
      await seedSession(context, sender.dev.token)
      await seedVault(context, sender, A.did)
      await openRoute(page, `/pocket/pay?to=${encodeURIComponent(R.did)}`)
      await expect(page.locator('.ps-sheet input.ps-amt')).toBeVisible({ timeout: 30_000 })
      await expect(page.locator('[data-testid="ps-from"]')).toHaveValue(A.did)
      await page.locator('.ps-sheet input.ps-amt').fill('1')
      await page.locator('.ps-sheet .ps-actions .ps-primary').click()
      await expect(page.locator('[data-testid="ps-assert"]'), 'the preview').toBeVisible({ timeout: 30_000 })
      await expect(page.locator('.ps-sheet .ps-route'), 'the route is named').toContainText(/cross/i)
      const facts = `the API's dry run: method ${dry?.method}, ${dry?.currency_sent} -> ${dry?.currency_received}, fx_quote ` +
        `${dry?.fx_quote ? JSON.stringify(Object.keys(dry.fx_quote)) : 'none'}, est_received ${dry?.fx_quote?.est_received ?? 'none'}`
      if (dry?.currency_received && dry.currency_received !== dry.currency_sent) {
        await expect(page.locator('[data-testid="ps-assert-arrives"]'), `what arrives, in the peer's currency (${facts})`)
          .toContainText(String(dry.currency_received))
      }
      await a11y(page, 'pocket-send-cross-frame-preview')
      return `the preview names the ${dry?.method} route${dry?.fx_quote?.est_received ? `; arrives ${dry.fx_quote.est_received} ${dry.currency_received}` : ''}`
    })

    await steps.run('the-send-settles-on-the-peer', 'ui:agent', async () => {
      if (!known) return new NotMeasuredHere('the recipient never reached this registry')
      await page.locator('.ps-sheet .ps-actions .ps-send').click()
      await expect(page.locator('.ps-sheet .ps-result.ok'), 'the sheet says it was sent').toBeVisible({ timeout: 60_000 })
      await expect.poll(() => agentBalance(api, A.token), { timeout: 60_000, message: 'the sender holds less' }).toBeLessThanOrEqual(aBefore - 1)
      await expect.poll(async () => (await agentBalance(peer, R.token)) - rBefore, { timeout: 120_000,
        message: 'the recipient on the peer holds more' }).toBeGreaterThan(0)
      const got = (await agentBalance(peer, R.token)) - rBefore
      return `1 sent from here; ${got.toFixed(6)} arrived on the peer, read with the recipient's own token`
    })
  } finally {
    await peerCtx.dispose()
  }
})
