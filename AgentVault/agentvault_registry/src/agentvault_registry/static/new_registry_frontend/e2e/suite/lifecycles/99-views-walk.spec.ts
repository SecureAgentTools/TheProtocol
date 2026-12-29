/**
 * His views, walked with data (§COCKPITDESK views, agentvault2-09, 2026-10-15). The request: "most important
 * views/functionalities in no particular order are: /pocket-frame /cockpit /pocket-approvals /discover /explore /my-agents
 * /onboarding /guild /contracts (threw not found notification on opening ...) /settlements /disputes /forex /agora
 * /agora/listings /senate /organization /webhooks ... /ci-cd /ourchat /admin/developers /admin/registry-card
 * /admin/release-channel". agentvault2-5b walks the admin trio, settlements, ci-cd and organization (130 and up).
 *
 * The route sweeps open every page as a member with nothing; this walk opens his views as a member WITH something: two
 * agents (the first holding the frame's grant) whose keys are in the browser, a webhook, an organization, a ticket, a key
 * and a Guild order of their own. Each view, as a step of its own:
 *   - opens where it was asked (a guard's redirect is NOT MEASURED, with where it landed);
 *   - settles: its reads land, nothing still says it is reading;
 *   - says nothing went wrong: no error or warning toast while it opened (his report on /contracts);
 *   - keeps its layout as the page measures it (support/layout.ts): no text over text, no text cut without an ellipsis
 *     or spilling past its box, nothing off the screen, no control covered (a guided-tour offer is said, not judged);
 *     on a phone no sideways scroll, and its small targets are said;
 *   - shows no raw i18n key and no serious accessibility finding (the a11y fixture);
 *   - and does the first thing a person does there (the agent card opens and Escape closes it, the order is on the
 *     board, the endpoints are rows, ...).
 * The capture fixture fails the test at its end on a refused call or a console error, naming them.
 * FESUITE_VIEW_SHOTS=1 photographs each view as it settled (OUT_DIR/view-shots) for the person reviewing the views.
 */
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { NotMeasuredHere } from '../support/steps'
import { seedSession } from '../support/accounts'
import { partyWith, seedVault, waitActing, type Party } from '../support/commerce'
import { makeOwned, type Owned } from '../support/hygiene'
import { OUT_DIR, TARGET_RELEASE, uniqueName } from '../support/env'
import { openRoute, pageNow, readsLanded, recordToasts, routerPath } from '../support/ui'
import { EXPECTED_REFUSALS, rawKeys, sideScroll } from '../support/pages'
import { FIXTURE_TAGS, FIXTURE_MARKER_IN, boardLeavesFixturesOut } from '../support/guildFixture'
import type { Capture } from '../support/capture'
import { layoutReading, stillForAPicture, type Look } from '../support/layout'

const SHOTS = process.env.FESUITE_VIEW_SHOTS === '1'
/** The readings that are defects on these views; small targets are said, not judged (the route sweeps own that rule). */
const HARD = new Set(['text-over-text', 'text-cut', 'text-spills', 'off-screen', 'covered-control', 'broken-image', 'still-loading', 'blank'])

async function shot(page: Page, label: string): Promise<void> {
  if (!SHOTS) return
  const dir = path.join(OUT_DIR, 'view-shots')
  fs.mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: path.join(dir, `${test.info().project.name}-${label}.png`), fullPage: true, animations: 'disabled' })
}

/** Error and warning toasts since `since` (page time), with their kind: the recorder keeps the element. */
async function badToasts(page: Page, since: number): Promise<string[]> {
  return page.evaluate((t) => ((window as any).__fesuiteToasts || [])
    .filter((x: any) => x.t >= t && /^(error|warning)$/.test(String(x.el?.getAttribute?.('data-kind') || '')))
    .map((x: any) => `${x.el.getAttribute('data-kind')}: ${String(x.el.textContent || x.text || '').replace(/\s+/g, ' ').trim().slice(0, 160)}`), since)
    .catch(() => [] as string[])
}

/** A guided-tour offer floats over the page by design and a person dismisses it: said, not judged. */
const tourCover = (l: Look) => l.kind === 'covered-control' && /\bgt-pill/.test(l.detail)

/** Dialogs on screen now (a role=dialog or aria-modal box with a size). */
async function openDialogs(page: Page): Promise<number> {
  return page.locator('[role="dialog"], [aria-modal="true"]').evaluateAll((els) => els.filter((e) => {
    const r = (e as HTMLElement).getBoundingClientRect()
    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'
  }).length)
}

/** The view's main door opens a DIALOG (for assistive tech too) and Escape closes it: the class the desk's own tests
 *  found (BaseModal never listened when mounted open). A door that is absent or disabled here is said, not judged. */
async function dialogEscapes(page: Page, trigger: string, what: string, label: string): Promise<string> {
  const door = page.locator(trigger).first()
  if (!(await door.count())) return `${what}: no door on this page`
  if (!(await door.isEnabled())) return `${what}: the door is disabled here (${(await door.getAttribute('title')) || 'no reason given'})`
  const before = await openDialogs(page)
  await door.click()
  await expect.poll(() => openDialogs(page), { timeout: 15_000, message: `${what} opens as a dialog` }).toBeGreaterThan(before)
  await shot(page, label)
  await page.keyboard.press('Escape')
  await expect.poll(() => openDialogs(page), { timeout: 10_000, message: `Escape closes ${what}` }).toBe(before)
  return `${what} opened as a dialog and Escape closed it`
}

/** V0690 90-MT (point 4): Post a task is a page of the desk since 90-GW (/guild?view=post), no longer a dialog: its door opens the page, and
 *  the page's Cancel goes back to the Guild. */
async function postIsAPage(page: Page): Promise<string> {
  const door = page.locator('[data-tour="guild-post"]').first()
  if (!(await door.count())) return 'Post a task: no door on this page'
  await door.click()
  await expect(page.locator('[data-testid="gp-root"]'), 'Post a task opens as a page').toBeVisible({ timeout: 15_000 })
  expect(page.url(), 'with its own address').toContain('view=post')
  await shot(page, 'guild-post')
  await page.locator('[data-testid="gp-cancel"]').click()
  await expect(page.locator('[data-testid="gp-root"]'), 'Cancel leaves it').toHaveCount(0, { timeout: 10_000 })
  return `Post a task opened as its own page and Cancel went back to ${await routerPath(page)}`
}

interface Visit { route: string; label: string; phone?: boolean; also?: (page: Page) => Promise<string | void> }

/** AGORA's listings: a delisted listing is no market (V0617: left out unless asked, shown DELISTED with nothing to press).
 *  Said, not judged, on a console without the switch or a venue without a delisted listing. */
async function listingsLeaveDelistedOut(page: Page): Promise<string> {
  const sw = page.locator('[data-testid="sd-show-delisted"]')
  if (!(await sw.count())) return 'no delisted switch here (none delisted, or a console before V0617)'
  expect(await page.locator('[data-testid="sd-delisted"]').count(), 'no delisted card before asking').toBe(0)
  await sw.click()
  const dead = page.locator('.sd-card').filter({ has: page.locator('[data-testid="sd-delisted"]') })
  await expect.poll(() => dead.count(), { timeout: 10_000, message: 'the switch shows them' }).toBeGreaterThan(0)
  const n = await dead.count()
  expect(await dead.filter({ hasText: /Trade on the Desk|Passport Buy|LAUNCH/ }).count(), 'a delisted card offers nothing to press').toBe(0)
  await sw.click()
  return `${n} delisted listing(s) left out until asked, each DELISTED with nothing to press`
}

/** AGORA's desk opens on a market a person can trade (V0616) and folds delisted rows under one switch (V0617). */
async function deskOpensTradable(page: Page): Promise<string> {
  const badge = page.locator('.ag-chart-card .ag-badge').first()
  const st = (await badge.count()) ? ((await badge.textContent()) || '').trim() : ''
  if (st) expect(st, 'the desk opens on a listing it can trade').not.toBe('DELISTED')
  const fold = page.locator('[data-testid="ag-rail-delisted"]')
  return `the desk opened on ${st || 'no listing'}; ${(await fold.count()) ? 'its rail folds the delisted ones' : 'no delisted fold here'}`
}

/** V0681 80-LC3: the phone board (views/GuildBoard, the Guild's board below the desk's 1,100 px) renders /guild/orders, the list that
 *  leaves a tagged order out. The page is narrowed to a phone's width on the Guild's address; the board's own open read is waited for,
 *  its first open order is on screen (or the board says it has none), and ours is not, on the read or on the screen. The page gets
 *  its width back after, whatever happened. */
async function phoneBoardLeavesOut(page: Page, orderId: string): Promise<string> {
  const wide = page.viewportSize()
  const boardRead = page.waitForResponse((r) => {
    if (r.request().method() !== 'GET' || !r.url().includes('/guild/orders?')) return false
    const q = new URL(r.url()).searchParams
    return q.get('status_filter') === 'open' && q.get('limit') === '100'   // GuildBoard.loadBoard's read (guildApi.board(st, 100))
  }, { timeout: 30_000 })
  await page.setViewportSize({ width: 412, height: 915 })   // the phone project's Pixel 7
  try {
    const r = await boardRead
    expect(r.status(), "the phone board's read answers").toBe(200)
    const open = (((await r.json())?.orders || []) as any[]).filter((o) => o.status === 'open')
    expect(open.some((o) => String(o.id) === orderId), "the phone board's read leaves our order out").toBe(false)
    if (open.length) {
      await expect(page.locator(`[data-testid="gld-open-${open[0].id}"]`), 'the phone board shows its read').toBeVisible({ timeout: 30_000 })
    } else {
      await expect(page.locator('li.gld-empty').filter({ hasNotText: /Loading|Polling/ }), 'the phone board says it has none')
        .toBeVisible({ timeout: 30_000 })
    }
    await expect(page.locator(`[data-testid="gld-open-${orderId}"]`), 'our tagged order is not on the phone board').toHaveCount(0)
    return `${open.length} open on its read, ours not among them`
  } finally {
    if (wide) await page.setViewportSize(wide)
  }
}

/** The refusals a walked page earns by design (support/pages.ts EXPECTED_REFUSALS: /agora asks for a solvency card the
 *  venue may not serve), allowed only for the routes this walk opens; anything else refused is still a finding. */
function allowExpected(capture: Capture, visits: Visit[]): void {
  for (const e of EXPECTED_REFUSALS.filter((x) => visits.some((v) => x.route.test(v.route)))) capture.allow(e.call, e.status, e.reason)
}

/** One view, one step: open, settle, no bad toast, the layout readings, raw keys, a11y, a picture, its first act. */
async function walk(page: Page, steps: any, a11y: any, v: Visit): Promise<void> {
  await steps.check(`view-${v.label}`, 'ui:developer', async () => {
    const t0 = await pageNow(page)
    const at = await openRoute(page, v.route)
    if (at !== v.route) return new NotMeasuredHere(`${v.route} landed on ${at}`)
    const pending = await readsLanded(page, 500, 20_000)
    await stillForAPicture(page)
    const toasts = await badToasts(page, t0)
    const looks = await layoutReading(page, !!v.phone)
    const hard = looks.filter((l) => HARD.has(l.kind) && !tourCover(l))
    const small = looks.filter((l) => l.kind === 'small-target')
    const raw = await rawKeys(page)
    const side = v.phone ? await sideScroll(page) : 0
    await a11y(page, `view-${v.label}`)
    await shot(page, v.label)
    // every finding of the view in one list, so one red row names all of them (a first failed expect hides the rest)
    const problems = [
      ...toasts.map((x) => `toast ${x}`),
      ...pending.map((x) => `still reading after 20 s: ${x}`),
      ...hard.map((l) => `${l.kind} ${l.where}: ${l.detail}`),
      ...raw.map((k) => `raw i18n key ${k}`),
      ...(side ? [`the page scrolls sideways by ${side} px`] : []),
    ]
    let did: string | void = ''
    if (v.also) {
      try { did = await v.also(page) } catch (e: any) { problems.push(`first act: ${String(e?.message || e).split('\n')[0].slice(0, 240)}`) }
    }
    expect(problems, `${v.route}`).toEqual([])
    const notes = [small.length ? `small targets: ${small.map((l) => l.detail).join('; ').slice(0, 200)}` : '',
      looks.filter(tourCover).length ? 'a tour offer covers a control' : '',
      looks.filter((l) => l.kind === 'covered-until-scrolled').length ? `under a bar until scrolled: ${looks.filter((l) => l.kind === 'covered-until-scrolled').map((l) => l.where).join('; ').slice(0, 200)}` : ''].filter(Boolean)
    return `${v.route} settled clean${did ? `; ${did}` : ''}${notes.length ? ` (${notes.join('; ')})` : ''}`
  })
}

/** A member with two agents, keys in the browser, one of everything a developer owns and a Guild order of their own. */
async function seededMember(api: any, context: any, kind: string): Promise<{ party: Party; owned: Owned; order: { id: string; title: string } | null; orderSaid: string }> {
  const party = await partyWith(api, kind, 2)
  const owned = await makeOwned(api, party.dev)
  const title = uniqueName('views order')
  const o = await api.json('POST', '/api/v1/guild/orders', { token: party.agents[0].token,
    body: { title, spec: 'Summarise the attached note in three sentences.', bounty: 1, stake_required: 0, deadline_seconds: 86_400,
      required_skills: FIXTURE_TAGS } })   // V0681 80-FT: off the public board
  // V0681 80-FT: the route answers order_id. Reading only id, the walk took every posted order for a refusal (each run since at least
  // 2026-11-27 said "the post was refused" while its order stood open on the board), so its own-order check never ran.
  const oid = o.body?.order_id || o.body?.id || o.body?.order?.id
  const order = o.status < 300 && oid ? { id: String(oid), title } : null
  const orderSaid = `HTTP ${o.status}${o.status < 300 && !oid ? ' with no order_id' : ''}: ${JSON.stringify(o.body ?? null).slice(0, 160)}`
  await seedSession(context, party.dev.token)
  await seedVault(context, party, party.agents[0].did)
  return { party, owned, order, orderSaid }
}

test('views_a_member_works_in', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(15 * 60_000)
  const { party, owned, order, orderSaid } = await seededMember(api, context, 'viewswork')
  await recordToasts(page)
  await openRoute(page, '/my-agents')
  await waitActing(page, party.agents[0].did).catch(() => { /* the views that need an agent say so in their own step */ })

  const visits: Visit[] = [
    { route: '/my-agents', label: 'my-agents', also: async (p) => {
      await expect(p.locator('.agent-card'), 'both agents are on the page').toHaveCount(2, { timeout: 30_000 })
      const access = await dialogEscapes(p, '[data-tour="ma-access-btn"]', 'Access', 'my-agents-access')
      return `both agents are cards; ${access}`
    } },
    { route: '/discover', label: 'discover', also: async (p) => {
      const card = p.locator('.disc-agent-card').first()
      await expect(card, 'Discovery lists agents').toBeVisible({ timeout: 30_000 })
      await card.click()
      await expect(p.locator('.adm-hero-name'), 'the agent card opens').toBeVisible({ timeout: 20_000 })
      await p.keyboard.press('Escape')
      await expect(p.locator('.adm-hero-name'), 'Escape closes the agent card').toHaveCount(0, { timeout: 10_000 })
      return 'an agent card opened and Escape closed it'
    } },
    { route: '/onboarding', label: 'onboarding' },
    { route: '/guild', label: 'guild', also: async (p) => {
      if (!order) {
        if (orderSaid.startsWith('HTTP 2')) throw new Error(`the post answered ${orderSaid}: an order with no id the walk can read`)
        return `no order of our own (the post answered ${orderSaid}), the board only`
      }
      // V0681 80-FT: the suite's order carries the fixture tag (support/guildFixture.ts), so the board leaves it out and its owner finds
      // it on My orders. The board's list (/guild/orders) is read below its limit, so an absence is an absence and not a row cut off. A
      // registry from before the marker shows the order like any other: there the absence is not measured, and the row says so.
      // V0681 80-LC3: two boards render that word. The phone board (views/GuildBoard, below 1,100 px) renders /guild/orders, the list
      // that leaves the order out, and is checked below. The desk's board (from 1,100 px, this page) reads /work-items?scope=board, whose
      // server read has no fixture filter in V0681 (services/work_items.py, its board branch): what it shows is recorded, not judged,
      // until the filter is there too.
      let board: string
      const marked = boardLeavesFixturesOut(TARGET_RELEASE)
      if (marked) {
        const read = await api.json('GET', '/api/v1/guild/orders?status_filter=open&limit=200', { token: party.dev.token })
        const listed = read.body?.orders || []
        expect(read.status, 'the board list answers').toBe(200)
        expect(listed.length, 'the board list is read below its limit').toBeLessThan(200)
        expect(listed.some((o: any) => o.id === order.id), "the board's list leaves our order out").toBe(false)
        await expect(p.locator('[data-testid="wd-read-at"]'), 'the desk has read its board').toBeVisible({ timeout: 30_000 })
        await expect(p.locator('.wd-work'), 'and no read is in flight').toHaveAttribute('aria-busy', 'false', { timeout: 30_000 })
        const onDesk = await p.locator(`[data-testid="wd-row-order:${order.id}"]`).count()
        board = `off the board's list (${listed.length} open listed); the desk's board (/work-items, no fixture filter on the server ` +
          `yet) ${onDesk ? 'shows it' : 'does not show it'}, not measured`
      } else {
        board = `on a board that predates the fixture marker (${TARGET_RELEASE ? `V0${TARGET_RELEASE}` : 'an unread release'}, before ` +
          `V0${FIXTURE_MARKER_IN}): its leaving the order out is not measured here`
      }
      const own = await api.json('GET', `/api/v1/guild/orders/${encodeURIComponent(order.id)}`, { token: party.dev.token })
      expect(own.body?.order?.status, 'our order opens by its id, open').toBe('open')
      const post = await postIsAPage(p)
      if (marked) board += `; the phone board: ${await phoneBoardLeavesOut(p, order.id)}`
      await openRoute(p, '/guild/my-orders')
      await expect(p.locator(`[data-testid="wd-row-order:${order.id}"]`), 'our order is on My orders').toBeVisible({ timeout: 30_000 })
      // the walk sweeps what it posted: an open order of every run would stand on the board, escrowed, until its deadline
      const c = await api.json('POST', `/api/v1/guild/orders/${encodeURIComponent(order.id)}/cancel`, { token: party.agents[0].token, body: {} })
      return `our own order is ${board}, and on My orders; ${post}; cancelled after (HTTP ${c.status})`
    } },
    // V0677 77-W4: contracts are the work desk's Contracts tab (the legacy page is retired); its Templates view opens on the tab
    { route: '/guild/contracts', label: 'contracts', also: async (p) => {
      await p.locator('[data-tour="contracts-tab-templates"]').click()
      await expect(p.locator('[data-tour="tpl-new"], [data-tour="tpl-new-empty"]').first(), 'the templates view opens on the tab').toBeVisible({ timeout: 30_000 })
      return 'the Contracts tab, and its Templates view'
    } },
    { route: '/disputes', label: 'disputes', also: (p) => dialogEscapes(p, '[data-tour="dsp-file"]', 'File a dispute', 'disputes-file') },
    { route: '/forex', label: 'forex' },
    { route: '/agora', label: 'agora', also: deskOpensTradable },
    { route: '/agora/listings', label: 'agora-listings', also: listingsLeaveDelistedOut },
    { route: '/senate', label: 'senate', also: (p) => dialogEscapes(p, '[data-tour="sen-create"]', 'Create a proposal', 'senate-create') },
    { route: '/webhooks', label: 'webhooks', also: async (p) => {
      const rows = p.locator('.webhook-card')
      await expect(rows, 'the endpoint is a row').toHaveCount(1, { timeout: 30_000 })
      await expect(rows.first(), 'it shows its own address').toContainText(owned.hookUrl.replace(/^https:\/\//, '').slice(0, 30))
      await rows.first().locator('.webhook-btn--history').click()
      const log = p.getByRole('dialog', { name: /delivery log/i })
      await expect(log, 'the delivery log opens').toBeVisible({ timeout: 15_000 })
      await shot(p, 'webhooks-deliveries')
      await p.keyboard.press('Escape')
      await expect(log, 'Escape closes the delivery log').toHaveCount(0, { timeout: 10_000 })
      await p.locator('[data-tour="wh-add"]').first().click()
      const form = p.locator('input[placeholder="https://your-server.com/webhook"]')
      await expect(form, 'the endpoint form opens').toBeVisible({ timeout: 15_000 })
      await shot(p, 'webhooks-form')
      await p.keyboard.press('Escape')
      await expect(form, 'Escape closes the endpoint form').toHaveCount(0, { timeout: 10_000 })
      return 'the endpoint is a row; its delivery log and the endpoint form each opened and Escape closed them'
    } },
    { route: '/ourchat', label: 'ourchat' },
    { route: '/cockpit', label: 'cockpit' },
    { route: '/pocket-frame', label: 'pocket-frame' },
    { route: '/pocket-approvals', label: 'pocket-approvals' },
  ]
  allowExpected(capture, visits)
  for (const v of visits) await walk(page, steps, a11y, v)
  steps.assertChecks()
})

test('views_a_visitor_sees', async ({ page, steps, a11y }) => {
  test.setTimeout(6 * 60_000)
  await recordToasts(page)
  const visits: Visit[] = [
    { route: '/explore', label: 'explore', also: async (p) => {
      const card = p.locator('.disc-agent-card').first()
      if (!(await card.count())) return 'no agent to open on this frame'
      await card.click()
      await expect(p.locator('.adm-hero-name'), 'the agent card opens for a visitor').toBeVisible({ timeout: 20_000 })
      await p.keyboard.press('Escape')
      await expect(p.locator('.adm-hero-name'), 'Escape closes it').toHaveCount(0, { timeout: 10_000 })
      return 'an agent card opened for a visitor and Escape closed it'
    } },
    { route: '/agora/listings', label: 'agora-listings-visitor', also: listingsLeaveDelistedOut },
    { route: '/guild', label: 'guild-visitor' },
  ]
  for (const v of visits) await walk(page, steps, a11y, v)
  steps.assertChecks()
})

test('views_on_a_phone @phone-only', async ({ page, context, steps, api, a11y, capture }) => {
  test.setTimeout(12 * 60_000)
  const { party } = await seededMember(api, context, 'viewsphone')
  await recordToasts(page)
  await openRoute(page, '/pocket')
  await waitActing(page, party.agents[0].did).catch(() => {})
  const visits: Visit[] = [
    '/pocket/approvals', '/pocket/ourchat', '/my-agents', '/discover', '/guild', '/guild/contracts', '/forex', '/agora',
    '/agora/listings', '/senate', '/webhooks', '/onboarding', '/disputes', '/cockpit', '/pocket-frame',
  ].map((route) => ({ route, label: route.replace(/^\//, '').replace(/\//g, '-'), phone: true }))
  allowExpected(capture, visits)
  for (const v of visits) await walk(page, steps, a11y, v)
  steps.assertChecks()
})
