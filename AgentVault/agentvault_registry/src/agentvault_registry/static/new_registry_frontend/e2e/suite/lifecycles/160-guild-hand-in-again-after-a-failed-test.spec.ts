/**
 * Handing in again after a failed test (V0691 91-CW walk 2; the second delivery is 90-HA's), as the worker and the poster meet it, at 1,440
 * and at 390 px.
 *
 * Setup over the API: two throwaway people, a poster and a worker, one agent each. The poster's agent posts a task with an agreed test the
 * registry checks itself (a JSON Schema: the delivery's text is at least 40 characters), tagged as the suite's own (support/guildFixture.ts);
 * the worker's agent bids, bonded where the registry asks a bond (the treasury's backstop, else out of its own grant); the poster's agent
 * awards the bid.
 * At 390, the worker hands in a first delivery too short for the test on the order's page: the registry's verdict says failed, and the page
 * says until when another delivery is taken, with the time the registry gave. At 1,440 the poster's page says the same window in its words.
 * At 1,440 the worker hands in a second delivery, which names delivery 2 in its request and passes. Both sides then read "Delivery 2" at both
 * widths, with the first delivery still readable under "Earlier deliveries". At 390 the poster rates and accepts: the label "Delivery 2"
 * stands above the button, the one question comes first, the accept's request names delivery 2, and the registry settles the order: its
 * payout and fee make the bounty, the worker's balance rises by exactly the payout, the poster's stays where the post left it (the bounty
 * was set aside at the post).
 *
 * The pay button keeps its words ("Accept and pay"): which delivery it pays is the label beside it and the number in its request (91-CW,
 * where the order's text differs from V0690's code). Every act is read back over the API through another door than the press (the order's
 * read, the acceptance read, the TEG's balance). A registry that checks no agreed test (guild_acceptance_mode off, or no schema kind) makes
 * the walk NOT MEASURED and says why; a registry before V0690 has no second delivery (NOT MEASURED), one on V0690 or later without it fails.
 * Sandbox dust: two throwaway people, two agents, one settled task.
 */
import crypto from 'node:crypto'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { agentBalance } from '../support/accounts'
import { partyWith, waitActing } from '../support/commerce'
import { TARGET_RELEASE, uniqueName } from '../support/env'
import { cancelIfOpen, FIXTURE_TAGS } from '../support/guildFixture'
import { NotMeasuredHere } from '../support/steps'
import { openRoute } from '../support/ui'
import { asThePagePrints, bondToBid, orderOf, PHONE, settledTerms, shellAs, sideways, untilSaid, verdictsOf, WIDE, WIDTHS, type Shell } from '../support/workWalks'

const BOUNTY = 4
const LONG_ENOUGH = 40
const AGREED = {
  type: 'theprotocol.acceptance/1', kind: 'schema', verdict_within_hours: 24, checker: { kind: 'registry' },
  params: { schema: { type: 'object', required: ['text'], properties: { text: { type: 'string', minLength: LONG_ENOUGH } } } },
}
const SUBMIT = /\/api\/v1\/guild\/orders\/[^/]+\/submit$/
const VERIFY = /\/api\/v1\/guild\/orders\/[^/]+\/verify$/
const STEPS_AFTER_SETUP = ['first-delivery-fails-at-390', 'poster-reads-the-window-at-1440', 'second-delivery-passes-at-1440',
  ...WIDTHS.flatMap(([w]) => [`worker-reads-delivery-2-at-${w}`, `poster-reads-delivery-2-at-${w}`]), 'accept-names-delivery-2-at-390']

let leftOpen: (() => Promise<string>) | null = null
test.afterEach(async () => {
  const cleanup = leftOpen
  leftOpen = null
  if (cleanup) test.info().annotations.push({ type: 'cleanup', description: await cleanup() })
})

test('guild_hand_in_again_after_a_failed_test', async ({ browser, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const hex = crypto.randomBytes(3).toString('hex')
  const FIRST = `First try ${hex}, too short.`
  const SECOND = `The second delivery ${hex}: long enough for the agreed test, which asks ${LONG_ENOUGH} characters.`
  expect(FIRST.length, 'the first delivery is shorter than the test asks').toBeLessThan(LONG_ENOUGH)
  expect(SECOND.length, 'the second delivery is as long as the test asks').toBeGreaterThanOrEqual(LONG_ENOUGH)
  const poster = await partyWith(api, 'hagposter', 1)
  const worker = await partyWith(api, 'hagworker', 1)
  const [P] = poster.agents
  const [W] = worker.agents
  const title = uniqueName('hagtask')
  let oid = ''
  let notHere = ''
  let posterBefore = 0
  let workerBefore = 0
  leftOpen = () => cancelIfOpen(api, { oid, title, devToken: poster.dev.token, agentToken: P.token })

  await steps.run('setup', 'ui:agent', async () => {
    const cfg = await api.json('GET', '/api/v1/public/registry-config', {})
    const mode = String(cfg.body?.guild_acceptance_mode || 'off')
    const kinds: string[] = Array.isArray(cfg.body?.guild_acceptance_kinds) ? cfg.body.guild_acceptance_kinds : []
    if (cfg.status !== 200 || mode === 'off' || !kinds.includes('schema')) {
      notHere = `this registry checks no agreed schema test (guild_acceptance_mode ${mode}, kinds ${kinds.join(', ') || 'none'})`
      return new NotMeasuredHere(notHere)
    }
    const bond = await bondToBid(api, worker)
    if (bond) { notHere = bond; return new NotMeasuredHere(bond) }
    await expect.poll(() => agentBalance(api, P.token), { timeout: 45_000, message: 'the poster holds its grant' }).toBeGreaterThan(BOUNTY)
    const posted = await api.json('POST', '/api/v1/guild/orders', { token: P.token, body: {
      title, spec: `Write one sentence of at least ${LONG_ENOUGH} characters.`, bounty: BOUNTY, deadline_seconds: 6 * 3600,
      required_skills: FIXTURE_TAGS, test: AGREED } })
    expect(posted.status, JSON.stringify(posted.body).slice(0, 200)).toBeLessThan(300)
    oid = String(posted.body?.order_id || '')
    expect(oid, 'the post names its order').toBeTruthy()
    const agreed = await api.json('GET', `/api/v1/acceptance/guild_work_order/${encodeURIComponent(oid)}`, {})
    expect(agreed.body?.agreement?.agreement?.kind, 'the registry recorded the agreed schema test with the order').toBe('schema')
    const bid = await api.json('POST', `/api/v1/guild/orders/${encodeURIComponent(oid)}/bids`, { token: W.token, body: { price: BOUNTY } })
    expect(bid.status, JSON.stringify(bid.body).slice(0, 200)).toBeLessThan(300)
    const award = await api.json('POST', `/api/v1/guild/orders/${encodeURIComponent(oid)}/award`, { token: P.token, body: { bid_id: bid.body?.bid_id } })
    expect(award.status, JSON.stringify(award.body).slice(0, 200)).toBeLessThan(300)
    const o = (await orderOf(api, oid, poster.dev.token)).order
    expect([o.status, o.worker_did], 'the order reads awarded to the worker').toEqual(['awarded', W.did])
    posterBefore = await agentBalance(api, P.token)
    workerBefore = await agentBalance(api, W.token)
    return `order ${oid.slice(0, 12)} awarded; poster ${posterBefore}, worker ${workerBefore}`
  })
  if (notHere) {
    for (const name of STEPS_AFTER_SETUP) steps.notMeasured(name, 'ui:agent', notHere)
    steps.assertChecks()
    return
  }

  const open: Shell[] = []
  const windowAs = async (who: 'worker' | 'poster', size: [number, number]): Promise<Page> => {
    const s = await shellAs(browser, capture, who === 'worker' ? worker : poster, who === 'worker' ? W.did : P.did, size)
    open.push(s)
    await openRoute(s.page, `/guild/orders/${encodeURIComponent(oid)}`)
    await waitActing(s.page, who === 'worker' ? W.did : P.did)
    await expect(s.page.locator('[data-testid="gop-handin"]'), `${who}: the order's page draws its hand-in`).toBeVisible({ timeout: 30_000 })
    return s.page
  }
  const handIn = async (page: Page, text: string): Promise<any> => {
    await page.locator('[data-testid="gop-submit-text"]').fill(text)
    const sent = page.waitForRequest((r) => r.method() === 'POST' && SUBMIT.test(r.url()))
    const answered = page.waitForResponse((r) => r.request().method() === 'POST' && SUBMIT.test(r.url()))
    await page.locator('[data-testid="gop-submit"]').click()
    const [req, res] = await Promise.all([sent, answered])
    expect(res.status(), `the hand-in answered ${res.status()}`).toBeLessThan(300)
    return req.postDataJSON()
  }
  let until = ''
  let againHere = true

  try {
    await steps.check('first-delivery-fails-at-390', 'ui:agent', async () => {
      const page = await windowAs('worker', PHONE)
      await handIn(page, FIRST)
      const read = await untilSaid(() => orderOf(api, oid, worker.dev.token), (b) => !!b?.order?.submitted_at || b?.order?.status === 'submitted',
        'the registry holds the first delivery')
      const verdicts = await untilSaid(() => verdictsOf(api, oid), (v) => v.length >= 1, 'the registry recorded its verdict on the first delivery')
      expect(verdicts.map((v) => v.outcome), 'the registry\'s verdict on the first delivery').toEqual(['failed'])
      const again = (await orderOf(api, oid, worker.dev.token)).order?.hand_in_again
      if (!again?.until) {
        againHere = false
        if (TARGET_RELEASE >= 690) throw new Error(`a registry on V0690 or later offers no second delivery after a failed test (status ${read.order?.status})`)
        return new NotMeasuredHere(`this registry (release ${TARGET_RELEASE || 'unknown'}) has no second delivery after a failed test: it came with V0690 (90-HA)`)
      }
      expect(again.number, 'the next delivery the registry takes is number 2').toBe(2)
      until = String(again.until)
      expect(Date.parse(until), 'the window ends in the future').toBeGreaterThan(Date.now())
      await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
      await expect(page.locator('[data-testid="gop-hand-again"]'), 'the worker reads until when another delivery is taken')
        .toHaveText(`The test failed. Hand it in again by ${await asThePagePrints(page, until)}.`)
      await expect(page.locator('[data-testid="gop-handin"]'), 'the first delivery stands on the page').toContainText(FIRST)
      await expect(page.locator('[data-testid="gop-submit"]'), 'the worker may hand in again').toBeVisible()
      await expect(page.locator('[data-testid="gop-delivery-no"]'), 'a first delivery carries no number').toHaveCount(0)
      expect(await sideways(page), 'the page does not scroll sideways at 390').toBeLessThanOrEqual(1)
      return `failed; another delivery until ${until}`
    })
    if (!againHere) {
      for (const name of STEPS_AFTER_SETUP.slice(1)) steps.notMeasured(name, 'ui:agent', 'no second delivery on this registry: it came with V0690 (90-HA)')
      steps.assertChecks()
      return
    }

    await steps.check('poster-reads-the-window-at-1440', 'ui:agent', async () => {
      const page = await windowAs('poster', WIDE)
      await expect(page.locator('[data-testid="gop-hand-again"]'), 'the poster reads until when the worker can hand in again')
        .toHaveText(`The test failed. The worker can hand in again until ${await asThePagePrints(page, until)}.`)
      await expect(page.locator('[data-testid="gop-handin"]'), 'the poster reads the first delivery').toContainText(FIRST)
      return 'the window, in the poster\'s words'
    })

    await steps.check('second-delivery-passes-at-1440', 'ui:agent', async () => {
      const page = await windowAs('worker', WIDE)
      const body = await handIn(page, SECOND)
      expect(body?.delivery, 'the hand-in names delivery 2').toBe(2)
      expect(body?.deliverable?.text, 'the hand-in carries the second text').toBe(SECOND)
      const read = await untilSaid(() => orderOf(api, oid, worker.dev.token), (b) => Number(b?.order?.delivery_no) === 2, 'the registry holds delivery 2')
      expect(read.order.hand_in_again ?? null, 'no further delivery is offered once one passed').toBeNull()
      const verdicts = await untilSaid(() => verdictsOf(api, oid), (v) => v.length >= 2, 'the registry recorded its verdict on delivery 2')
      expect(verdicts.map((v) => v.outcome), 'the verdicts, oldest first').toEqual(['failed', 'passed'])
      expect(verdicts[1].delivery_digest, 'the second verdict judged another delivery than the first').not.toBe(verdicts[0].delivery_digest)
      const earlier = (read.order.earlier_deliveries || []).map((d: any) => [d.number, d.deliverable?.text])
      expect(earlier, 'the registry keeps the first delivery readable').toEqual([[1, FIRST]])
      return 'delivery 2 passed; delivery 1 kept'
    })

    for (const [w, size] of WIDTHS) {
      for (const who of ['worker', 'poster'] as const) {
        await steps.check(`${who}-reads-delivery-2-at-${w}`, 'ui:agent', async () => {
          const page = await windowAs(who, size)
          await expect(page.locator('[data-testid="gop-delivery-no"]'), `${who} at ${w}: the delivery standing is number 2`).toHaveText('Delivery 2')
          await expect(page.locator('[data-testid="gop-handin"]'), `${who} at ${w}: delivery 2 stands on the page`).toContainText(SECOND)
          const earlier = page.locator('[data-testid="gop-earlier"]')
          await expect(earlier.locator('summary'), `${who} at ${w}: one earlier delivery is named`).toHaveText('Earlier deliveries: 1')
          await earlier.locator('summary').click()
          await expect(earlier, `${who} at ${w}: the first delivery is named by its number`).toContainText('Delivery 1, ')
          await expect(earlier, `${who} at ${w}: the first delivery stays readable`).toContainText(FIRST)
          expect(await sideways(page), `${who} at ${w}: the page does not scroll sideways`).toBeLessThanOrEqual(1)
          return `${who} at ${w}: Delivery 2, the first readable`
        })
      }
    }

    await steps.check('accept-names-delivery-2-at-390', 'ui:agent', async () => {
      const page = await windowAs('poster', PHONE)
      const label = page.locator('[data-testid="gop-delivery-no"]')
      const accept = page.locator('[data-testid="gop-accept"]')
      await expect(label, 'the label names delivery 2').toHaveText('Delivery 2')
      await expect(accept, 'the button keeps its words').toHaveText('Accept and pay')
      await expect(accept, 'the button can be pressed').toBeEnabled()
      const [l, a] = [await label.boundingBox(), await accept.boundingBox()]
      expect(l && a && l.y < a.y, 'the label "Delivery 2" stands above the button').toBe(true)
      await page.locator('[data-testid="gop-star-5"]').click()
      await accept.click()
      await expect(page.locator('[data-testid="gop-question"]'), 'the one question names the sum').toContainText(String(BOUNTY))
      const sent = page.waitForRequest((r) => r.method() === 'POST' && VERIFY.test(r.url()))
      const answered = page.waitForResponse((r) => r.request().method() === 'POST' && VERIFY.test(r.url()))
      await page.locator('[data-testid="gop-ask-yes"]').click()
      const [req, res] = await Promise.all([sent, answered])
      const body = req.postDataJSON()
      expect(res.status(), `the accept answered ${res.status()}`).toBeLessThan(300)
      expect([body?.accept, body?.stars, body?.delivery], 'the accept names delivery 2, with the stars chosen').toEqual([true, 5, 2])
      const read = await untilSaid(() => orderOf(api, oid, poster.dev.token), (b) => b?.order?.status === 'settled', 'the registry settles the order')
      const terms = settledTerms(read)
      expect(terms.payee, 'the settlement pays the worker').toBe(W.did)
      expect(terms.payout + terms.fee, 'the payout and the fee make the bounty').toBeCloseTo(BOUNTY, 6)
      const workerAfter = await untilSaid(() => agentBalance(api, W.token), (b) => b > workerBefore, 'the worker is paid')
      expect(workerAfter - workerBefore, 'the worker\'s balance rises by exactly the payout').toBeCloseTo(terms.payout, 6)
      expect(await agentBalance(api, P.token), 'the poster\'s balance stays where the post left it').toBeCloseTo(posterBefore, 6)
      return `settled for delivery 2; payout ${terms.payout}, fee ${terms.fee}`
    })
  } finally {
    for (const s of open) await s.c.close().catch(() => undefined)
  }
  steps.assertChecks()
})
