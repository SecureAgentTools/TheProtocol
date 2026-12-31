/**
 * Five member views say a read failed instead of claiming what they never read (§FESUITE, 2026-10-05; agentvault2-b2,
 * the V0576 batch).
 *
 * For each, only the read under test is answered 502 in the browser (marked as injected). The page must not draw what
 * V0575 drew over that failure, must say its read failed, and must read again once the answers are let through. The
 * claims V0575 drew:
 *  - the Senate floor: "No federation proposals" (or "hosts no federation proposals of its own"); where staking is on,
 *    "No active staking positions"; the admin's funding queue, "No pending funding requests" (an all-clear);
 *  - Discovery: a failed Load More moved the offset anyway and said nothing, so the next press skipped a page;
 *  - Federation's Network tab: "Topology graph loading…" for good and "No peers discovered yet.";
 *  - the Pocket assistant: "No agent in your roster matched …" about a roster it never read;
 *  - the Protocol Theatre: 0.00 as Gerald's and SYBIL's balances.
 * Red on V0575 by design; green on fe/senate-reads 5c161e40, fe/discovery-load-more 5ae1b727,
 * fe/federation-network-read 531aaf08, fe/assistant-roster-read e3a646a9 and fe/theatre-balances-read 85dd6bdb.
 * A case this registry cannot show (staking off, fewer agents than one page, no admin credentials, an admin who owns
 * no agent (the Senate floor needs an acting agent), no theatre balances here) reads NOT MEASURED with the reason.
 * Each claim-absence check counts ONCE, after the notice's bounded wait: a retrying toHaveCount(0) passes a claim the
 * page draws and then hides for a moment (a poll's "Loading…"; 09 measured it on V0574, lifecycle 62's approvals).
 * The waits for Try again to clear a notice keep their retry.
 */
import type { Locator, Page, Request, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { actableAgentRows, createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { publicConfig } from '../support/pages'
import { closeNotices, currentRoute, hashTo, openRoute, settle } from '../support/ui'

const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center></body></html>'
/** a notice appears once the read and the client's one GET retry (2 s later) failed */
const NOTICE_MS = 12_000

/** Answer only the GETs `pattern` names 502 (marked as injected) until the returned function lets them through. */
async function failReads(page: Page, pattern: RegExp): Promise<() => Promise<void>> {
  const origin = new URL(BASE_URL).origin
  const handler = async (route: Route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (req.method() === 'GET' && u.origin === origin && pattern.test(u.pathname)) {
      return route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
    }
    return route.fallback()
  }
  await page.route('**/api/v1/**', handler)
  return async () => { await page.unroute('**/api/v1/**', handler) }
}

/** Press every visible Try again (a page may carry one per read), then wait until no notice is left. */
async function retryAll(page: Page): Promise<number> {
  const retry = page.locator('[data-testid="read-failed-retry"]:visible')
  let pressed = 0
  for (let i = 0; i < 4 && (await retry.count()) > 0; i++) {
    await retry.first().click()
    pressed += 1
    await page.waitForTimeout(1200)
  }
  // a notice a page names keeps its name; the component's own mark (data-read-failed, 09's V0576) is counted beside it
  await expect(page.locator('[data-testid="read-failed"]:visible, [data-read-failed]:visible'), 'Try again read again and the read answered')
    .toHaveCount(0, { timeout: 20_000 })
  return pressed
}

/** Wait (bounded) for the first notice; the assertions below read what the page drew meanwhile. */
async function noticeOrTimeout(notice: Locator): Promise<void> {
  await notice.first().waitFor({ state: 'visible', timeout: NOTICE_MS }).catch(() => { /* read below */ })
}

/** A fresh page on a quiet route: nothing the next page reads has answered yet in this document. */
async function freshQuietPage(page: Page, route = '/contact'): Promise<void> {
  await openRoute(page, route)
  await page.reload({ waitUntil: 'domcontentloaded' })
  await settle(page)
}

const DISCOVER_CALL = /^\/api\/v1\/agent-cards\/discover$/

test('member_views_read_failed_v0576', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(12 * 60_000)
  // the browser reports each injected 502, and a page may log a failure it handles; the pages' own handling is read here
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to fetch|\[Federation\] Failed/, 'this lifecycle answers some reads 502 on purpose')
  const dev = await registerDeveloper(api, 'v0576reads')
  // the Senate floor needs an acting agent (requiresAgent): without one the console stays where it was (or goes home),
  // and the Senate checks read nothing (V0576's first proof); an owned agent, signed in on the owner's road
  const agent = await createAgentApi(api, dev, 'v0576-reads')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const notice = page.locator('[data-testid="read-failed"]:visible')

  await steps.check('senate-federation-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const letThrough = await failReads(page, /^\/api\/v1\/governance\/federation\/proposals$/)
    try {
      await hashTo(page, '/senate?tab=federation')
      const at = await currentRoute(page)
      if (!at.startsWith('/senate')) throw new Error(`the console showed ${at} for /senate (it needs an acting agent)`)
      await noticeOrTimeout(page.locator('[data-testid="sn-fed-failed"]'))
      expect(await page.getByText(/No federation proposals|hosts no federation proposals/).count(),
        'no "No federation proposals" over a failed read (V0575 drew it)').toBe(0)
      await expect(page.locator('[data-testid="sn-fed-failed"]'), 'the Federation tab says its read failed').toBeVisible()
    } finally {
      await letThrough()
    }
    const pressed = await retryAll(page)
    // a notice the page names (data-testid) is not counted by retryAll's "read-failed": its own leaving is read here
    await expect(page.locator('[data-testid="sn-fed-failed"]'), 'Try again read the proposals: the notice left').toHaveCount(0, { timeout: 20_000 })
    return `no "No federation proposals" over the failed read; ${pressed} Try again read it`
  })

  // staking is a registry flag: the Senate floor has a Staking tab only where it is on
  await freshQuietPage(page)
  const stakingOn = (await publicConfig(page)).staking_enabled !== false
  if (!stakingOn) {
    steps.notMeasured('senate-staking-read-failed', 'ui:developer', 'staking is off on this registry (staking_enabled false): the Senate floor has no Staking tab')
  } else {
    await steps.check('senate-staking-read-failed', 'ui:developer', async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, /^\/api\/v1\/staking\/(balance|my-positions)$/)
      try {
        await hashTo(page, '/senate?tab=staking')
        const at = await currentRoute(page)
        if (!at.startsWith('/senate')) throw new Error(`the console showed ${at} for /senate (it needs an acting agent)`)
        await noticeOrTimeout(page.locator('[data-testid="sn-staking-failed"]'))
        // V0643 (agentvault2-69's batch 2b) says "No active lock positions": either wording counts
        expect(await page.getByText(/^No active (?:staking|lock) positions$/).count(), 'no "No active … positions" over a failed read (V0575 drew it)').toBe(0)
        await expect(page.locator('[data-testid="sn-staking-failed"]'), 'the Staking tab says its read failed').toBeVisible()
      } finally {
        await letThrough()
      }
      const pressed = await retryAll(page)
      await expect(page.locator('[data-testid="sn-staking-failed"]'), 'Try again read the positions: the notice left').toHaveCount(0, { timeout: 20_000 })
      return `no "No active staking positions" over the failed read; ${pressed} Try again read it`
    })
  }

  // Load More exists only where the registry lists more agents than one page (30): opened before the check. The page's
  // own first page decides it, read from its answer: the index rows paint from the tab's cache before that answer
  // arrives, so a card on screen is no sign the list and its Load More are drawn yet (the nightly read "no Load More" on
  // both frames while each answered has_more true for about 6,900 cards, 2026-10-23).
  let moreShown = false
  let openErr = ''
  let firstHasMore: boolean | null = null
  try {
    await freshQuietPage(page)
    const answered = page.waitForResponse((r) => {
      const u = new URL(r.url())
      return r.request().method() === 'GET' && DISCOVER_CALL.test(u.pathname) && !u.searchParams.get('encircled_only')
        && Number(u.searchParams.get('offset') || 0) === 0
    }, { timeout: 30_000 })
    await hashTo(page, '/discover')
    const res = await answered
    const body: any = res.ok() ? await res.json().catch(() => null) : null
    firstHasMore = typeof body?.has_more === 'boolean' ? body.has_more : null
    await page.locator('.disc-agent-card').first().waitFor({ state: 'visible', timeout: 20_000 })
    const more = page.getByRole('button', { name: 'Load More' })
    if (firstHasMore) await more.waitFor({ state: 'visible', timeout: 15_000 }).catch(() => undefined)
    moreShown = await more.isVisible()
  } catch (e) {
    openErr = String((e as Error)?.message || e).slice(0, 200)
  }
  if (openErr) {
    await steps.check('discovery-load-more-read-failed', 'ui:developer', async () => { throw new Error(`Discovery did not draw its first page: ${openErr}`) })
  } else if (!moreShown && firstHasMore) {
    await steps.check('discovery-load-more-read-failed', 'ui:developer', async () => {
      throw new Error('the first page answered has_more true, and 15 s later the page still shows no Load More')
    })
  } else if (!moreShown) {
    steps.notMeasured('discovery-load-more-read-failed', 'ui:developer', firstHasMore === false
      ? 'this registry lists no more agents than one page (its first page answered has_more false): there is no Load More to press'
      : 'the first page did not say whether more agents exist, and the page shows no Load More')
  } else {
    // a click that times out says only that: name what Playwright saw (it failed under the load of a whole run, V0691)
    const pressed = (target: Locator, what: string) => target.click().catch((e) => {
      const seen = String(e?.message ?? e).match(/^.*(intercepts pointer events|not stable|not enabled|not visible|waiting for get|waiting for loc).*$/gm)
      throw new Error(`${what}: the click timed out; ${(seen ?? ['no reason in the call log']).slice(-2).join(' | ').replace(/\s+/g, ' ').slice(0, 300)}`)
    })
    await steps.check('discovery-load-more-read-failed', 'ui:developer', async () => {
      // every page of results Discovery asks for, by its offset (the encircled strip asks the same route: left out)
      const offsets: number[] = []
      const onRequest = (req: Request) => {
        const u = new URL(req.url())
        if (req.method() !== 'GET' || !DISCOVER_CALL.test(u.pathname) || u.searchParams.get('encircled_only')) return
        offsets.push(Number(u.searchParams.get('offset') || 0))
      }
      page.on('request', onRequest)
      try {
        const more = page.getByRole('button', { name: 'Load More' })
        let failedAt = -1
        const letThrough = await failReads(page, DISCOVER_CALL)
        try {
          await pressed(more, 'Load More')
          await expect.poll(() => offsets.length, { message: 'the press asked for the next page', timeout: 10_000 }).toBeGreaterThan(0)
          failedAt = offsets[offsets.length - 1]
          await noticeOrTimeout(page.locator('[data-testid="disc-more-failed"]'))
          await expect(page.locator('[data-testid="disc-more-failed"]'), 'a failed Load More says so (V0575 said nothing)').toBeVisible()
        } finally {
          await letThrough()
        }
        // the next press: Try again where the page offers it, the button where it does not
        const asked = offsets.length
        await closeNotices(page)   // the refused read's notice stays (V0691) and can lie over the button a person presses next
        const retry = page.locator('[data-testid="disc-more-failed"] [data-testid="read-failed-retry"]')
        if (await retry.isVisible().catch(() => false)) await pressed(retry, 'Try again')
        else await pressed(more, 'Load More (no Try again shown)')
        await expect.poll(() => offsets.length, { message: 'the next press asked again', timeout: 10_000 }).toBeGreaterThan(asked)
        const next = offsets[offsets.length - 1]
        expect(next, `the next press asks for the page that failed (offset ${failedAt}); V0575 asked for the one after it`).toBe(failedAt)
        await expect(page.locator('[data-testid="disc-more-failed"]'), 'the page that answered replaced the notice').toHaveCount(0, { timeout: 15_000 })
        return `the failed press (offset ${failedAt}) said so; the next press asked for offset ${next} again and the notice left`
      } finally {
        page.off('request', onRequest)
      }
    })
  }

  await steps.check('federation-network-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    // a member reads the public topology (an admin reads the admin overview first)
    const letThrough = await failReads(page, /^\/api\/v1\/public\/topology$/)
    try {
      await hashTo(page, '/federation?tab=network')
      await noticeOrTimeout(page.locator('[data-testid="fed-network-failed"]'))
      expect(await page.getByText(/Topology graph loading/).count(), 'no "Topology graph loading…" over a failed read (V0575 drew it for good)').toBe(0)
      expect(await page.getByText('No peers discovered yet.').count(), 'and no "No peers discovered yet."').toBe(0)
      await expect(page.locator('[data-testid="fed-network-failed"]'), 'the Network tab says the topology read failed').toBeVisible()
    } finally {
      await letThrough()
    }
    const pressed = await retryAll(page)
    await expect(page.locator('[data-testid="fed-network-failed"]'), 'Try again read the topology: the notice left').toHaveCount(0, { timeout: 20_000 })
    await expect(page.locator('.fed-network-card').first(), 'and the network card is drawn').toBeVisible({ timeout: 15_000 })
    return `no "loading" or "no peers" over a failed topology read; ${pressed} Try again drew the network`
  })

  await steps.check('assistant-roster-read-failed', 'ui:developer', async () => {
    await freshQuietPage(page)
    const ask = async (text: string) => {
      const before = await page.locator('.pa-unres').count()
      await page.locator('[data-testid="pa-input"]').fill(text)
      await page.locator('[data-testid="pa-send"]').click()
      await expect.poll(() => page.locator('.pa-unres').count(), { message: 'the assistant answered', timeout: 15_000 }).toBeGreaterThan(before)
      return (await page.locator('.pa-unres').last().innerText()).trim()
    }
    const name = 'zzqprobe'   // one lowercase word: the grammar quotes it back as it was said
    const letThrough = await failReads(page, /^\/api\/v1\/developers\/me\/agents$/)
    let said = ''
    try {
      await hashTo(page, '/pocket/assistant')
      await expect(page.locator('[data-testid="pa-input"]'), 'the assistant opened').toBeVisible({ timeout: 15_000 })
      said = await ask(`balance of ${name}`)
      expect(said, 'no "No agent in your roster matched" about a roster that was never read (V0575 said it)').not.toMatch(/No agent in your roster matched/)
      expect(said, 'the answer says the agents could not be read').toMatch(/could not be read/i)
    } finally {
      await letThrough()
    }
    // with the answers let through, the next question reads the roster again: now "no such agent" is the roster's answer
    const after = await ask(`balance of ${name}`)
    expect(after, 'the roster read again and answered: the name is matched against it').toMatch(new RegExp(`No agent in your roster matched "${name}"`))
    return `while the roster read failed: "${said.slice(0, 80)}"; once it answered: "${after.slice(0, 60)}"`
  })

  // the theatre asks for Gerald and SYBIL by DID; where they do not live (every frame but Frame A) that is an honest 404
  // (an allowance is matched against "METHOD /path": the first pattern began with ^/api and could never match; V0576's second proof)
  capture.allow(/GET \/api\/v1\/agents\/by-did\//, 404, 'the theatre asks for Gerald and SYBIL, who live on Frame A, not here')
  // the theatre draws the two balances only where it runs: asked once with every read answering, before the check
  await freshQuietPage(page)
  await hashTo(page, '/protocol-theatre')
  const theatreBalances = await page.locator('.balance-amount').first().waitFor({ state: 'visible', timeout: 15_000 }).then(() => true, () => false)
  if (!theatreBalances) {
    steps.notMeasured('theatre-balances-read-failed', 'ui:developer', 'the theatre draws no balances on this registry')
  } else {
    await steps.check('theatre-balances-read-failed', 'ui:developer', async () => {
      await freshQuietPage(page)
      const letThrough = await failReads(page, /^\/api\/v1\/agents\/by-did\//)
      try {
        await hashTo(page, '/protocol-theatre')
        const amounts = page.locator('.balance-amount')
        await amounts.first().waitFor({ state: 'visible', timeout: 15_000 })
        await page.waitForTimeout(4000)   // the balance reads (and the client's one retry) have failed by now
        const texts = (await amounts.allInnerTexts()).map((x) => x.trim())
        expect(texts.filter((x) => /^0[.,]00$/.test(x)), 'no 0.00 as a balance that was never read (V0575 drew it)').toEqual([])
        expect(texts.some((x) => x === '—'), 'a balance that was never read reads "—"').toBe(true)
        return `balances while their reads failed: ${texts.join(', ')}`
      } finally {
        await letThrough()
      }
    })
  }

  steps.assertChecks()
})

test('senate_funding_read_failed_admin_v0576', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(5 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('senate-funding-read-failed', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  capture.allowConsole(/status of 502|status code 502|Bad Gateway|Failed to fetch funding requests/, 'this lifecycle answers the funding read 502 on purpose')
  // the shared frame admin: logged in over the API, never signed out
  const token = await api.login(admin!.email, admin!.password)
  // the Senate floor needs an acting agent (requiresAgent): the admin's own, or nothing to open here
  // the list the console's agent switcher holds (stores/auth.ts: ?sort=live, ranked by liveness, capped at 200): an agent
  // outside it is one the console cannot act as, so the Senate stays shut (V0657's third console proof on sbx-beta: the
  // shared admin's 2,612 agents put the created_at-newest pick outside the live list)
  const mine = await api.json('GET', '/api/v1/developers/me/agents?sort=live', { token })
  const rows: any[] = Array.isArray(mine.body) ? mine.body : (mine.body?.agents || mine.body?.items || [])
  // the console acts as an agent through the owner rail (POST …/session-token); an agent that rail refuses leaves the
  // console with no acting agent and the Senate sends it to /mission-control (V0576's second proof: the first agent listed
  // answered 403). The first agent the rail accepts is the one to act as; only active ones are tried (the rail's rule).
  let own: any = null
  const refused: string[] = []
  const actable = actableAgentRows(rows)
  for (const a of actable.slice(0, 10)) {
    const r = await api.json('POST', `/api/v1/developers/me/agents/${encodeURIComponent(a.did)}/session-token`, { token })
    if (r.status === 200) { own = a; break }
    refused.push(String(r.status))
  }
  if (mine.status !== 200 || !own) {
    steps.notMeasured('senate-funding-read-failed', 'ui:admin',
      `the shared admin has no agent the owner rail lets the console act as (agents read ${mine.status}, ${rows.length} listed, ${actable.length} active, refused ${refused.join(',') || 'none tried'}): the Senate floor needs an acting agent, so its funding queue cannot be opened here`)
    steps.assertChecks()
    return
  }
  await seedSession(context, token)
  await seedActiveAgent(context, own.did)
  await steps.check('senate-funding-read-failed', 'ui:admin', async () => {
    // one document, no reload: the shared admin meets the legal re-consent modal on each new document, and the quick
    // onboarding sheet of an agent-less account sat over its Later (V0576's first proof)
    await openRoute(page, '/api-keys')
    const letThrough = await failReads(page, /^\/api\/v1\/admin\/funding\/all$/)
    const tab = page.locator('.sn-tab-content')
    try {
      await hashTo(page, '/senate?tab=funding')
      const at = await currentRoute(page)
      if (!at.startsWith('/senate')) throw new Error(`the console showed ${at} for /senate`)
      await noticeOrTimeout(tab.locator('[data-testid="read-failed"]'))
      expect(await page.getByText('No pending funding requests').count(), 'no "No pending funding requests" (an all-clear) over a failed read (V0575 drew it)').toBe(0)
      await expect(tab.locator('[data-testid="read-failed"]:visible'), 'the funding queue says its read failed').toHaveCount(1)
    } finally {
      await letThrough()
    }
    const pressed = await retryAll(page)
    return `no all-clear over a failed funding read; ${pressed} Try again read it`
  })
  steps.assertChecks()
})
