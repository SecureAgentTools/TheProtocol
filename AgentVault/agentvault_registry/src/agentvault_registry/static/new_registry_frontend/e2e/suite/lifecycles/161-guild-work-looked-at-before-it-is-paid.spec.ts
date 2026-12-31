/**
 * Work looked at before it is paid (V0691 91-CW walk 1; the delivery before the accept and the pay without a rating are 90-GD's), as the
 * worker and the poster meet it, at 1,440 and at 390 px.
 *
 * Setup over the API: two throwaway people, a poster and a worker, one agent each. The poster's agent posts a task with a price, tagged as
 * the suite's own (support/guildFixture.ts), and the bounty leaves its balance at once. The worker's agent is bonded where the registry
 * asks a bond (the treasury's backstop, else out of its own grant).
 * At 390 the worker bids on the order's page. At 1,440 the poster chooses the bid among the bids side by side, after one question. At 1,440
 * the worker hands in. At both widths the poster's page draws the delivery, whole and readable, above the accept, and the delivery is on the
 * screen by the time the accept is: nobody can press it before the work is shown. At 390 the poster accepts without stars: the first press
 * says what stars are and sends nothing; the second asks the one question ("Pay ... without a rating?") and sends nothing; only its yes pays,
 * with no stars and naming delivery 1. The registry settles the order with no "verified" event (no rating, no credential); its payout and
 * fee make the bounty, the worker's balance rises by exactly the payout, the poster's stays where the post left it. Both pages then say
 * the worker was paid.
 *
 * No refusal here: in V0690 a "no" opens a dispute (90-GD O1), and asking for changes comes with 91-CH (91-CW, where the order's text differs
 * from V0690's code). Every act is read back over the API through another door than the press (the order's read, the TEG's balance). A
 * registry before V0690 pays no unrated work this way: the walk is NOT MEASURED there and says why. Sandbox dust: two throwaway people, two
 * agents, one settled task.
 */
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { agentBalance } from '../support/accounts'
import { partyWith, stillFrame, waitActing } from '../support/commerce'
import { TARGET_RELEASE, uniqueName } from '../support/env'
import { cancelIfOpen, FIXTURE_TAGS } from '../support/guildFixture'
import { NotMeasuredHere } from '../support/steps'
import { openRoute } from '../support/ui'
import { bondToBid, orderOf, PHONE, settledTerms, shellAs, sideways, untilSaid, WIDE, WIDTHS, type Shell } from '../support/workWalks'

const BOUNTY = 3
const VERIFY = /\/api\/v1\/guild\/orders\/[^/]+\/verify$/
const DELIVERY = 'The three longest words of the note are "measurement", "settlement" and "readable"; the note has 41 words in all.'
const STEPS_AFTER_SETUP = ['worker-bids-at-390', 'poster-awards-at-1440', 'worker-hands-in-at-1440',
  ...WIDTHS.map(([w]) => `delivery-before-accept-at-${w}`), 'paid-after-one-question-at-390', 'worker-reads-paid-at-1440']

let leftOpen: (() => Promise<string>) | null = null
test.afterEach(async () => {
  const cleanup = leftOpen
  leftOpen = null
  if (cleanup) test.info().annotations.push({ type: 'cleanup', description: await cleanup() })
})

test('guild_work_looked_at_before_it_is_paid', async ({ browser, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const poster = await partyWith(api, 'wlposter', 1)
  const worker = await partyWith(api, 'wlworker', 1)
  const [P] = poster.agents
  const [W] = worker.agents
  const title = uniqueName('wltask')
  let oid = ''
  let notHere = ''
  let posterAfterPost = 0
  let workerBefore = 0
  leftOpen = () => cancelIfOpen(api, { oid, title, devToken: poster.dev.token, agentToken: P.token })

  await steps.run('setup', 'ui:agent', async () => {
    if (TARGET_RELEASE && TARGET_RELEASE < 690) {
      notHere = `this registry (release ${TARGET_RELEASE}) pays no unrated work after one question: it came with V0690 (90-GD)`
      return new NotMeasuredHere(notHere)
    }
    const bond = await bondToBid(api, worker)
    if (bond) { notHere = bond; return new NotMeasuredHere(bond) }
    await expect.poll(() => agentBalance(api, P.token), { timeout: 45_000, message: 'the poster holds its grant' }).toBeGreaterThan(BOUNTY)
    const posterBefore = await agentBalance(api, P.token)
    const posted = await api.json('POST', '/api/v1/guild/orders', { token: P.token, body: {
      title, spec: 'Name the three longest words of the note and count its words.', bounty: BOUNTY, deadline_seconds: 6 * 3600,
      required_skills: FIXTURE_TAGS } })
    expect(posted.status, JSON.stringify(posted.body).slice(0, 200)).toBeLessThan(300)
    oid = String(posted.body?.order_id || '')
    expect(oid, 'the post names its order').toBeTruthy()
    posterAfterPost = await untilSaid(() => agentBalance(api, P.token), (b) => Math.abs(posterBefore - b - BOUNTY) < 1e-6,
      'the bounty leaves the poster\'s balance at the post')
    workerBefore = await agentBalance(api, W.token)
    return `order ${oid.slice(0, 12)} posted; poster ${posterBefore} -> ${posterAfterPost}, worker ${workerBefore}`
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
  // the note's value as the delivery's fields draw it (components/guild/DeliveryFields.vue: its label stands beside it in the row)
  const delivered = (page: Page) => page.locator('[data-testid="gop-handin"] [data-testid="gld-deliv-field-text"] .gdf-text')

  try {
    await steps.run('worker-bids-at-390', 'ui:agent', async () => {
      const page = await windowAs('worker', PHONE)
      await page.locator('[data-testid="gop-bid-price"]').fill(String(BOUNTY))
      await page.locator('[data-testid="gop-bid"]').click()
      const read = await untilSaid(() => orderOf(api, oid, poster.dev.token), (b) => (b?.bids || []).some((x: any) => x.bidder_did === W.did),
        'the bid is on the order')
      const bid = read.bids.find((x: any) => x.bidder_did === W.did)
      expect(Number(bid.price), 'the bid carries the price typed at 390').toBe(BOUNTY)
      expect(await sideways(page), 'the page does not scroll sideways at 390').toBeLessThanOrEqual(1)
      return `bid ${bid.id} at ${bid.price}`
    })

    await steps.run('poster-awards-at-1440', 'ui:agent', async () => {
      const bid = (await orderOf(api, oid, poster.dev.token)).bids.find((x: any) => x.bidder_did === W.did)
      const page = await windowAs('poster', WIDE)
      await expect(page.locator(`[data-testid="bss-row-${bid.id}"]`), 'the bid stands among the bids').toBeVisible({ timeout: 30_000 })
      await page.locator(`[data-testid="bss-choose-${bid.id}"]`).click()
      await expect(page.locator('[data-testid="bss-ask"]'), 'one question before the work is given names the price').toContainText(String(BOUNTY))
      await page.locator('[data-testid="bss-give"]').click()
      const read = await untilSaid(() => orderOf(api, oid, poster.dev.token), (b) => b?.order?.status === 'awarded', 'the order reads awarded')
      expect(read.order.worker_did, 'awarded to the worker').toBe(W.did)
      return 'awarded'
    })

    await steps.run('worker-hands-in-at-1440', 'ui:agent', async () => {
      const page = await windowAs('worker', WIDE)
      await page.locator('[data-testid="gop-submit-text"]').fill(DELIVERY)
      await page.locator('[data-testid="gop-submit"]').click()
      const read = await untilSaid(() => orderOf(api, oid, worker.dev.token), (b) => b?.order?.status === 'submitted', 'the order reads submitted')
      expect(read.order.deliverable?.text, 'the registry holds the delivery as typed').toBe(DELIVERY)
      return 'handed in'
    })

    for (const [w, size] of WIDTHS) {
      await steps.check(`delivery-before-accept-at-${w}`, 'ui:agent', async () => {
        const page = await windowAs('poster', size)
        const accept = page.locator('[data-testid="gop-accept"]')
        await accept.waitFor({ state: 'visible', timeout: 30_000 })
        // read at the instant the accept can be seen, without waiting: the work must already stand there
        expect(await delivered(page).isVisible(), `at ${w}: the delivery is on the screen by the time the accept is`).toBe(true)
        await expect(delivered(page), `at ${w}: the delivery reads whole`).toHaveText(DELIVERY)
        const [d, a] = [await delivered(page).boundingBox(), await accept.boundingBox()]
        expect(d && a && d.y + d.height <= a.y, `at ${w}: the delivery stands above the accept`).toBe(true)
        expect(d!.x >= 0 && d!.x + d!.width <= size[0] + 1, `at ${w}: the delivery fits the window's width`).toBe(true)
        expect(await sideways(page), `at ${w}: the page does not scroll sideways`).toBeLessThanOrEqual(1)
        return `at ${w}: the delivery above the accept`
      })
    }

    await steps.check('paid-after-one-question-at-390', 'ui:agent', async () => {
      const page = await windowAs('poster', PHONE)
      const sent: any[] = []
      page.on('request', (r) => { if (r.method() === 'POST' && VERIFY.test(r.url())) sent.push(r.postDataJSON()) })
      const accept = page.locator('[data-testid="gop-accept"]')
      await accept.click()
      await expect(page.locator('[data-testid="gop-stars-why"]'), 'the first press without stars says what stars are')
        .toContainText('press Accept again to pay without a rating')
      await expect(page.locator('[data-testid="gop-question"]'), 'the first press asks nothing yet').toHaveCount(0)
      await accept.click()
      await expect(page.locator('[data-testid="gop-question"]'), 'the second press asks the one question')
        .toHaveText(new RegExp(`^Pay ${BOUNTY}(\\.0+)? \\S+ to .+ without a rating\\?$`))
      await stillFrame(page)
      expect(sent, 'nothing was sent before the yes').toEqual([])
      const answered = page.waitForResponse((r) => r.request().method() === 'POST' && VERIFY.test(r.url()))
      await page.locator('[data-testid="gop-ask-yes"]').click()
      const res = await answered
      expect(res.status(), `the accept answered ${res.status()}`).toBeLessThan(300)
      expect(sent.length, 'one accept was sent').toBe(1)
      expect([sent[0]?.accept, sent[0]?.stars ?? null, sent[0]?.delivery], 'the accept carries no stars and names delivery 1').toEqual([true, null, 1])
      const read = await untilSaid(() => orderOf(api, oid, poster.dev.token), (b) => b?.order?.status === 'settled', 'the registry settles the order')
      const kinds = (read.events || []).map((e: any) => String(e.event_type))
      expect(kinds, 'the order\'s log holds its settlement').toContain('settled')
      expect(kinds, 'no rating: the log holds no "verified" event').not.toContain('verified')
      const terms = settledTerms(read)
      expect(terms.payee, 'the settlement pays the worker').toBe(W.did)
      expect(terms.payout + terms.fee, 'the payout and the fee make the bounty').toBeCloseTo(BOUNTY, 6)
      const workerAfter = await untilSaid(() => agentBalance(api, W.token), (b) => b > workerBefore, 'the worker is paid')
      expect(workerAfter - workerBefore, 'the worker\'s balance rises by exactly the payout').toBeCloseTo(terms.payout, 6)
      expect(await agentBalance(api, P.token), 'the poster\'s balance stays where the post left it').toBeCloseTo(posterAfterPost, 6)
      await openRoute(page, `/guild/orders/${encodeURIComponent(oid)}`)
      const money = page.locator('[data-testid="gop-money"]')
      await expect(money, 'the poster\'s page says the work is paid').toHaveAttribute('data-outcome', 'paid', { timeout: 30_000 })
      await expect(money, 'in words').toContainText('Paid to the worker')
      return `settled unrated; payout ${terms.payout}, fee ${terms.fee}`
    })

    await steps.check('worker-reads-paid-at-1440', 'ui:agent', async () => {
      const page = await windowAs('worker', WIDE)
      const money = page.locator('[data-testid="gop-money"]')
      await expect(money, 'the worker\'s page says the work is paid').toHaveAttribute('data-outcome', 'paid', { timeout: 30_000 })
      await expect(money, 'in words').toContainText('Paid to the worker')
      return 'the worker reads paid'
    })
  } finally {
    for (const s of open) await s.c.close().catch(() => undefined)
  }
  steps.assertChecks()
})
