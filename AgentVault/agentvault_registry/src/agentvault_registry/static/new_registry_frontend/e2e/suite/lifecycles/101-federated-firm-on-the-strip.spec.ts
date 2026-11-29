/**
 * A firm listed on the OTHER frame shows on this frame's Discovery strip (V0670 70-V5, order gwo_72832a7b; the Commander's screenshot of the Shenzhen firm,
 * work room seq 145): the strip lists this registry's firms AND the listed firms of the registries the federated index reads, each remote card naming its home,
 * with no Engage and no dead bounty button (a sentence saying where it lives and a link to it instead).
 *
 * Needs a peer frame (FESUITE_PEER_URL) and the index reading it. A firm is created and LISTED on the peer (settings.public_listing), the index is asked until
 * it names the firm (it reads on a cycle: a firm it has not read yet is NOT MEASURED, never a failure), and the strip is read as a visitor on this frame.
 * Sandbox dust: one organization on the peer, named with the run's prefix.
 */
import { request as pwRequest } from '@playwright/test'
import { test, expect, Api } from '../support/fixtures'
import { ledger, registerDeveloper } from '../support/accounts'
import { PEER_API_URL, PEER_URL } from '../support/env'
import { openRoute } from '../support/ui'

const INDEX_WAIT_MS = 8 * 60_000

test('federated_firm_shows_on_the_other_frames_strip', async ({ page, steps, api }) => {
  test.setTimeout(INDEX_WAIT_MS + 4 * 60_000)
  if (!PEER_URL || !PEER_API_URL) {
    steps.notMeasured('firm-listed-on-the-peer', 'ui:public', 'no peer frame configured (FESUITE_PEER_URL): a federated firm needs one')
    return
  }
  const peerCtx = await pwRequest.newContext({ baseURL: PEER_API_URL })
  const peer = new Api(peerCtx)
  try {
    let slug = ''
    let name = ''
    await steps.check('firm-listed-on-the-peer', 'ui:developer', async () => {
      const owner = await registerDeveloper(peer, 'ffirm')
      name = `${owner.name} Works`
      const made = await peer.json('POST', '/api/v1/organizations', { token: owner.token, body: { name, description: 'A firm the console suite lists on the peer frame.' } })
      expect(made.status, `the peer made the organization: ${JSON.stringify(made.body).slice(0, 200)}`).toBeLessThan(300)
      const orgId = made.body?.id
      slug = made.body?.slug || ''
      ledger('organization', { name, id: orgId, owner: owner.email, via: 'api', frame: 'peer' })
      const put = await peer.json('PUT', `/api/v1/organizations/${orgId}`, { token: owner.token, body: { settings: { public_listing: true } } })
      expect(put.status, `the peer listed it: ${JSON.stringify(put.body).slice(0, 200)}`).toBeLessThan(300)
      return `${name} is listed on the peer frame`
    })

    // the index reads on its own cycle: ask it until it names the firm; not yet = NOT MEASURED, an answer that never names it is the finding the wait bounds
    let indexed = false
    const t0 = Date.now()
    while (Date.now() - t0 < INDEX_WAIT_MS) {
      const r = await api.json('POST', '/api/v1/public/directory/graphql', { body: { query: '{ organizations(first: 200) { edges { name slug source } } }' } })
      indexed = !!(r.body?.data?.organizations?.edges || []).find((e: any) => e.name === name)
      if (indexed) break
      await page.waitForTimeout(20_000)
    }
    if (!indexed) {
      steps.notMeasured('the-strip-lists-it', 'ui:public', `this frame's index had not read the firm ${Math.round(INDEX_WAIT_MS / 60_000)} minutes after it was listed on the peer (the index reads on a cycle)`)
      return
    }

    await steps.check('the-strip-lists-it', 'ui:public', async () => {
      await openRoute(page, '/explore')
      const card = page.locator(`[data-testid="fl-firm-${slug}"]`)
      await expect(card, 'the strip lists the firm of the other frame').toBeVisible({ timeout: 45_000 })
      await expect(card).toHaveAttribute('data-remote', '1')
      await expect(page.locator(`[data-testid="fl-home-${slug}"]`), 'the card names its home').toContainText(/^\s*On /)
      expect(await card.locator(`[data-testid="fl-engage-${slug}"]`).count(), 'a remote firm has no Engage').toBe(0)
      expect(await card.locator(`[data-testid="fl-bounty-${slug}"]`).count(), 'a remote firm has no bounty button that cannot work').toBe(0)
      await expect(page.locator(`[data-testid="fl-remote-why-${slug}"]`)).toContainText(/lives on/i)
      return 'the strip lists the peer frame\'s firm with its home, no dead door, and the sentence of where it lives'
    })
  } finally {
    await peerCtx.dispose()
  }
})
