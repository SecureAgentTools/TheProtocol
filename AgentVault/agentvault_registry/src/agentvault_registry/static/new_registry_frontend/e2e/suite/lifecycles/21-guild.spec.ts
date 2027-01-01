/**
 * A Guild task between two people's agents, through the Guild board (§FESUITE; the MCP tester's guild lifecycle, as two
 * people meet it). A poster posts a task and its bounty is escrowed; a provider (bonded from its owner's wallet agent:
 * a bid is a provider act, gated by the bond) bids; the poster awards the bid; the provider delivers; the poster rates
 * and accepts, and the payee is paid the awarded price less the Guild fee on it, the rest of the bounty going back to the
 * poster (90-GP). The page refuses amounts that
 * are not amounts before anything leaves it. Every state is read back from the API; the money from the TEG.
 *
 * V0678 (the console proof's group A): from 1,100 px /guild is the work desk (77-W2a), and each door is followed to its place. The provider,
 * coming to /guild fresh, finds the task on the desk's Board tab, chooses it with the keyboard and bids on the order's own page (Open the
 * order); after the award it finds the task on My work and hands in there.
 *
 * V0690 90-MT (point 4): since 90-GW the poster posts on the desk's Post a task page (/guild?view=post), which goes to the order's own page
 * after the post; the poster chooses the bid there (bids side by side, one question before the work is given), rates and accepts there,
 * and takes a task back there. The board's dialog and its later doors are not on a desk-wide page any more.
 */
import { test, expect } from '../support/fixtures'
import { agentBalance, seedSession } from '../support/accounts'
import { bondFrom, partyWith, seedVault, stillFrame, waitActing } from '../support/commerce'
import { uniqueName } from '../support/env'
import { openRoute, toast } from '../support/ui'
import { cancelIfOpen } from '../support/guildFixture'
import { fillPost, openPostPage, POST_FIELD, pressPost } from '../support/guildPost'
import { routerPath } from '../support/ui'

const BOUNTY = 5
const BID = 4          // under the bounty: the award makes the order worth the bid (90-GP)

// V0681 80-FT: these two lifecycles post through the console's form and test the board itself (they find, choose, award and cancel
// the order there), so their orders carry no fixture tag: the suite's one named exception (support/guildFixture.ts). An order a
// failed run leaves open is cancelled after the test, so a failed run leaves nothing open on the board.
let leftOpen: (() => Promise<string>) | null = null
test.afterEach(async () => {
  const cleanup = leftOpen
  leftOpen = null
  if (cleanup) test.info().annotations.push({ type: 'cleanup', description: await cleanup() })
})

test('guild_post_bid_award_deliver_pay', async ({ page, context, steps, api, a11y, openAs }) => {
  test.setTimeout(7 * 60_000)
  const poster = await partyWith(api, 'gldposter', 1)
  const provider = await partyWith(api, 'gldprov', 2)
  const [P] = poster.agents
  const [W, U] = provider.agents
  const title = uniqueName('task')
  let oid = ''
  leftOpen = () => cancelIfOpen(api, { oid, title, devToken: poster.dev.token, agentToken: P.token })
  let pBefore = 0
  let uBefore = 0

  const readOrder = async () => {
    if (!oid) {
      const r = await api.json('GET', '/api/v1/guild/orders?status_filter=open&limit=100', { token: poster.dev.token })
      const hit = (r.body?.orders || []).find((o: any) => o.title === title)
      if (hit) oid = String(hit.id)
    }
    if (!oid) return null
    const r = await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(oid)}`, { token: poster.dev.token })
    return r.status === 200 ? r.body : null
  }
  const status = async () => String((await readOrder())?.order?.status || '')

  await steps.run('provider-bonded', 'ui:developer', async () => {
    await expect.poll(() => agentBalance(api, P.token), { timeout: 45_000, message: 'the poster holds its grant' }).toBeGreaterThan(BOUNTY)
    await expect.poll(() => agentBalance(api, W.token), { timeout: 45_000, message: 'the wallet holds its grant' }).toBeGreaterThan(250)
    await bondFrom(api, provider.dev, U.did, W.did)
    pBefore = await agentBalance(api, P.token)
    uBefore = await agentBalance(api, U.token)
    return `poster holds ${pBefore}; provider bonded, holds ${uBefore}`
  })

  await seedSession(context, poster.dev.token)
  await seedVault(context, poster, P.did)

  await steps.run('post-a-task', 'ui:agent', async () => {
    await openRoute(page, '/guild')
    await waitActing(page, P.did)
    await openPostPage(page)
    await fillPost(page, { title, spec: 'Summarise the attached note in three sentences.', bounty: BOUNTY, stake: 0 })
    // the button can always be pressed (90-GW): a sum that is no sum is said at its field, and nothing leaves the page
    for (const bad of ['-5', '0']) {
      await page.locator(POST_FIELD.bounty).fill(bad)
      await page.locator('[data-testid="gp-submit"]').click()
      await expect(page.locator('[data-testid="gp-err-bounty"]'), `a bounty of ${bad} is refused on the page`).toBeVisible()
      expect(await routerPath(page), `a bounty of ${bad} posts nothing`).toBe('/guild')
    }
    await page.locator(POST_FIELD.bounty).fill(String(BOUNTY))
    await stillFrame(page)
    await a11y(page, 'guild-post')
    oid = await pressPost(page, BOUNTY)
    await expect.poll(status, { timeout: 30_000, message: 'the order is open' }).toBe('open')
    await expect.poll(async () => pBefore - (await agentBalance(api, P.token)), { timeout: 30_000, message: 'the bounty is escrowed' })
      .toBeCloseTo(BOUNTY, 6)
    return `posted ${oid.slice(0, 8)}…; ${BOUNTY} escrowed`
  })

  const prov = await openAs(provider.dev.token)
  await seedVault(prov.context(), provider, U.did)

  await steps.run('provider-bids', 'ui:agent', async () => {
    await openRoute(prov, '/guild')
    await waitActing(prov, U.did)
    await expect(prov.locator('[data-testid="wd-tab-all"]'), 'a member is not offered the admin view').toHaveCount(0)
    const door = prov.locator(`[data-testid="wd-row-order:${oid}"]`)
    await expect(door, "the task is on the desk's Board tab").toBeVisible({ timeout: 30_000 })
    await door.focus()
    await prov.keyboard.press('Enter')
    await expect(prov.locator('[data-testid="wd-pane"] h2'), 'the keyboard chose the task').toHaveText(title, { timeout: 30_000 })
    await prov.locator('[data-testid="wd-pane-order"]').click()
    const price = prov.locator('[data-testid="gop-bid-price"]')
    await expect(price, "the pane's door opens the order's own page, and its bid").toBeVisible({ timeout: 30_000 })
    await price.fill(String(BOUNTY + 1))
    await expect(prov.locator('[data-testid="gop-bid-problem"]'), 'a price above the bounty is refused on the page').toBeVisible()
    await price.fill(String(BID))
    await stillFrame(prov)
    await a11y(prov, 'guild-detail-bid')
    await prov.locator('[data-testid="gop-bid"]').click()
    await toast(prov, 'success', /bid placed/i)
    await expect.poll(async () => ((await readOrder())?.bids || []).filter((b: any) => b.bidder_did === U.did).length,
      { timeout: 30_000, message: 'the bid is on the order' }).toBe(1)
    return 'bid 4 on the task'
  })

  await steps.run('poster-awards', 'ui:agent', async () => {
    const bid = ((await readOrder())?.bids || []).find((b: any) => b.bidder_did === U.did)
    expect(bid?.id, 'the bid is on the order').toBeTruthy()
    // 90-MV: the poster goes the way a person goes: the desk's My orders, the task's row, the pane's door to the order's own
    // page. After posting, the page already stands on that order's page with a query (posted), so opening the order's address
    // only changed the hash: nothing was read again and the page still said "Bids 0" (sbx-beta, V0690's console proof)
    await openRoute(page, '/guild/my-orders')
    const mine = page.locator(`[data-testid="wd-row-order:${oid}"]`)
    await expect(mine, 'the posted task is on My orders').toBeVisible({ timeout: 30_000 })
    await mine.click()
    await page.locator('[data-testid="wd-pane-order"]').click()
    await expect.poll(() => routerPath(page), { timeout: 20_000, message: "the pane's door opens the order's own page" })
      .toBe(`/guild/orders/${oid}`)
    const row = page.locator(`[data-testid="bss-row-${bid.id}"]`)
    await expect(row, 'the bid reaches the poster, beside the others').toBeVisible({ timeout: 30_000 })
    await expect(row, 'its price').toContainText('4')
    await page.locator(`[data-testid="bss-choose-${bid.id}"]`).click()
    // the question's words change with 90-GP (the price's rest): its price is checked here, not the whole sentence
    const ask = page.locator('[data-testid="bss-ask"]')
    await expect(ask, 'one question before the work is given').toBeVisible()
    await expect(ask, 'the question names the price').toContainText('4')
    await page.locator('[data-testid="bss-give"]').click()
    await expect.poll(status, { timeout: 30_000 }).toBe('awarded')
    expect((await readOrder())?.order?.worker_did).toBe(U.did)
    return 'awarded to the provider'
  })

  await steps.run('provider-delivers', 'ui:agent', async () => {
    await openRoute(prov, '/guild/my-work')
    const row = prov.locator(`[data-testid="wd-row-order:${oid}"]`)
    await expect(row, 'the awarded task is on My work').toBeVisible({ timeout: 30_000 })
    await row.click()
    await prov.locator('[data-testid="wd-pane-order"]').click()
    const deliverable = prov.locator('[data-testid="gop-submit-text"]')
    await expect(deliverable, 'the awarded worker is asked to deliver').toBeVisible({ timeout: 30_000 })
    await deliverable.fill('The note says: ship it, measure it, keep it.')
    await prov.locator('[data-testid="gop-submit"]').click()
    await toast(prov, 'success', /handed in/i)
    await expect.poll(status, { timeout: 30_000 }).toBe('submitted')
    return 'work submitted'
  })

  await steps.run('poster-rates-and-pays', 'ui:agent', async () => {
    await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
    const stars = page.getByRole('group', { name: /rating/i })
    await expect(stars, 'the delivery reaches the poster').toBeVisible({ timeout: 30_000 })
    await stars.getByRole('button', { name: /4 of 5 stars/i }).click()
    await expect(stars.getByRole('button', { name: /4 of 5 stars/i })).toHaveAttribute('aria-pressed', 'true')
    await stillFrame(page)
    await a11y(page, 'guild-verify')
    await page.locator('[data-testid="gop-accept"]').click()
    // V0690 90-GD: an accept asks once before anything is paid: the question names the amount, and the yes pays
    const ask = page.locator('[data-testid="gop-ask"]')
    await expect(ask, 'one question before the worker is paid').toBeVisible()
    // the order is worth the awarded bid since the award, not the posted amount (the run's own name holds digits: the whole phrase)
    await expect(ask, 'the question names the awarded price').toContainText(new RegExp(`Pay ${BID}(\\.0+)? `))
    expect(await status(), 'nothing is paid before the yes').toBe('submitted')
    await page.locator('[data-testid="gop-ask-yes"]').click()
    await toast(page, 'success', /accepted: the worker is paid/i)
    await expect.poll(status, { timeout: 45_000 }).toBe('settled')
    return 'accepted with four stars after one question; settled'
  })

  await steps.run('money-moved-once', 'ui:agent', async () => {
    const o = (await readOrder())?.order || {}
    // 90-GP: the award makes the order worth the bid's price (its bounty; the posted amount is kept beside it), the fee is
    // charged on that price (routers/guild._fee_of), the payee is paid the price less it, and the rest goes back to the poster
    const price = Number(o.bounty)
    expect(price, 'the order is worth the awarded bid').toBeCloseTo(BID, 6)
    expect(Number(o.posted_bounty), 'the posted amount is kept beside it').toBeCloseTo(BOUNTY, 6)
    const fee = o.fee_charged != null ? Number(o.fee_charged) : (price * Number(o.fee_bps ?? 250)) / 10_000
    const expected = price - fee
    await expect.poll(async () => (await agentBalance(api, U.token)) - uBefore, { timeout: 45_000, message: 'the payee is paid the price less the fee' })
      .toBeCloseTo(expected, 6)
    await expect.poll(async () => pBefore - (await agentBalance(api, P.token)),
      { timeout: 45_000, message: 'the poster paid the price once: the rest of the bounty is back' }).toBeCloseTo(price, 6)
    return `poster -${price} (posted ${BOUNTY}, ${BOUNTY - price} back), provider +${expected} (the price less a fee of ${fee})`
  })
})

/**
 * The poster's way out (§FESUITE): an open task nobody was awarded can be cancelled, and its escrowed bounty comes
 * back in full. V0690 90-MT: the task is taken back on its own page ("Take the task back"), and the desk files it on My orders (its
 * Settled tab is settled work only, services/workDesk/desk.ts).
 */
test('guild_post_and_cancel_refunds', async ({ page, context, steps, api, a11y }) => {
  test.setTimeout(4 * 60_000)
  const poster = await partyWith(api, 'gldcancel', 1)
  const [P] = poster.agents
  const title = uniqueName('task')
  let oid = ''
  leftOpen = () => cancelIfOpen(api, { oid, title, devToken: poster.dev.token, agentToken: P.token })
  let before = 0
  const order = async () => {
    if (!oid) {
      const r = await api.json('GET', '/api/v1/guild/orders?status_filter=open&limit=100', { token: poster.dev.token })
      oid = String((r.body?.orders || []).find((o: any) => o.title === title)?.id || '')
    }
    return oid ? (await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(oid)}`, { token: poster.dev.token })).body?.order : null
  }

  await expect.poll(() => agentBalance(api, P.token), { timeout: 45_000 }).toBeGreaterThan(BOUNTY)
  before = await agentBalance(api, P.token)
  await seedSession(context, poster.dev.token)
  await seedVault(context, poster, P.did)

  await steps.run('post', 'ui:agent', async () => {
    await openRoute(page, '/guild')
    await waitActing(page, P.did)
    await openPostPage(page)
    await fillPost(page, { title, bounty: BOUNTY })
    oid = await pressPost(page, BOUNTY)
    await expect.poll(async () => (await order())?.status, { timeout: 30_000 }).toBe('open')
    return `posted, ${BOUNTY} escrowed`
  })

  await steps.run('cancel-and-refund', 'ui:agent', async () => {
    await page.locator('[data-testid="gop-cancel"]').click()
    // V0690 90-GD: the take-back asks once first; the bounty comes back only on the yes
    await expect(page.locator('[data-testid="gop-ask"]'), 'one question before the task is taken back').toBeVisible()
    expect((await order())?.status, 'nothing is taken back before the yes').toBe('open')
    await page.locator('[data-testid="gop-ask-yes"]').click()
    await expect.poll(async () => (await order())?.status, { timeout: 30_000 }).toMatch(/cancel|refund/)
    await expect.poll(async () => before - (await agentBalance(api, P.token)), { timeout: 30_000, message: 'the whole bounty comes back' })
      .toBeCloseTo(0, 6)
    return `status ${(await order())?.status}; the bounty came back`
  })

  await steps.run('filed-under-my-orders', 'ui:agent', async () => {
    await openRoute(page, '/guild/my-orders')
    await expect(page.locator(`[data-testid="wd-row-order:${oid}"]`), 'the cancelled task is on My orders').toBeVisible({ timeout: 30_000 })
    await stillFrame(page)
    await a11y(page, 'guild-settled')
    return 'on My orders'
  })
})
