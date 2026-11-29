/**
 * A console opened while the registry cannot answer comes back when it can (§FESUITE, 2026-10-04). The failing-reads
 * sweep fails the reads of a console that already booted with its answers, so a failure the console KEEPS for the rest
 * of the session is invisible to it: useRegistryConfig resolves a failed read to `{}` (every flag false, the safe
 * direction for a gate) and marks itself loaded, so a console that booted while the API failed (the registry's database
 * or pool down, its static files still served) hides those features and says "switched off" until someone reloads.
 * Each page is opened in a FRESH document while every call the registry answers is answered 502 in the browser; then the
 * answers are let through and the person moves on inside the console (the quiet page, then the page again: no reload).
 * What the page says then is compared with a fresh load of the same page, every answer let through from the start:
 *   - a sign-out (the page asked POST /auth/logout, or the console landed on /login): fails the row;
 *   - a crash after the answers came back (an uncaught exception, "Global error" / "Vue error"): fails the row; when the
 *     only crash is the router failing to import a chunk the suite's own interception dropped in that document, the
 *     console reloaded itself (router.onError) and the row is NOT MEASURED, with the drop named;
 *   - what the recovered page shows and the fresh load does not, of: "none" and "off" sentences (support/pages.ts
 *     EMPTY_CLAIM, OFF_CLAIM), a read-failed notice, the console's error panel, the create-agent window, or another
 *     route than the fresh load landed on: the console kept the failure. Fails the row;
 *   - the console's own links (`a[href^="#/"]`, visible) the fresh load shows and the recovered page does not: a door the
 *     kept failure hid. Fails the row.
 * Judged since 2026-10-10 (fe/suite-next-image), after five whole runs since the 10-09 fixes (V0588, V0589) with 0 kept
 * failures, 0 hidden doors and 0 wrong routes: what is left of a difference is the console's, not the page's own words.
 * Other text a fresh load lacks (or shows) is named, not judged: a live page's words change between two loads.
 * With FESUITE_RECOVERY_IN_PLACE=1 the person first STAYS on the page once the answers are back: the page must come back
 * by itself (useRegistryConfig reads again on its own after a failure, and a reactive page follows it), polled against
 * the fresh load for at most IN_PLACE_MS, a bound that ends the wait on either outcome. A page whose failed read waits
 * for a person's Try again reads "not recovered in place" too, honestly: take a page list with it (FESUITE_RECOVERY_ONLY),
 * e.g. the pages that state the registry's settings.
 * A sweep never clicks, and nothing reaches the server while failing (writes are answered in the browser too).
 */
import fs from 'node:fs'
import type { Page, Request, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { NotMeasuredHere, type Steps, type Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { currentRoute, hashTo, openRoute, settle } from '../support/ui'
import { entryDropVerdict, entryPathsFromHtml } from '../support/coldVerdict'
import { installNarrowFailer, type NarrowFailer } from '../support/narrowFailer'
import { returnArrival, returnDecision, returnNotMeasuredReason } from '../support/returnStep'
import { EXPECTED_REFUSALS, NOT_DRIVEN, OWNED_ELSEWHERE, appRoutes, audienceOf, emptyClaims, landsOnNotDriven, offClaims, publicConfig, type Audience } from '../support/pages'

/** How long the cold page is watched while every answer fails (the client retries a 5xx once, 2 s later). */
const WATCH_MS = 6000
const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center></body></html>'
/** How long the person stays on the quiet page once the answers are back: a person reads the page they moved to, and
 *  a console may wait a moment before it reads again after a failure (useRegistryConfig: 2 s). A failure kept longer
 *  than this is what the sweep names; a transient of a second or two is not "kept". */
const DWELL_MS = Number(process.env.FESUITE_RECOVERY_DWELL_MS ?? 2500)   // overridable only to provoke the agent's backoff race (V0672 72-T3)
/** How long the return step waits for the agent's own re-sign-in (lifecycle 60's bound). */
const AGENT_BACK_MS = 25_000
/** Only to PROVOKE the race this step answers (V0672 72-T3): keep the agent's own sign-in failing for this long after the cold window, so the first return press meets an agent that is not acting yet. 0 = off. */
const PROVOKE_SIGNIN_FAIL_MS = Number(process.env.FESUITE_RECOVERY_PROVOKE_SIGNIN_FAIL_MS ?? 0)
/** The in-place reading (FESUITE_RECOVERY_IN_PLACE=1): how long the page may take to come back by itself. */
const IN_PLACE = process.env.FESUITE_RECOVERY_IN_PLACE === '1'
const IN_PLACE_MS = 15_000
/** Our origin: the return's record keeps only the console's own calls. */
const ORIGIN = new URL(BASE_URL).origin
const SIGNIN_SCOPE = { patterns: [`${ORIGIN}/api/v1/developers/me/agents/*`], match: (u: URL) => /\/developers\/me\/agents\/[^/]+\/session-token$/.test(u.pathname) }
/** A page the person moves to once the answers are back (and the sweep's start page). */
const QUIET: Record<Audience, string> = { visitor: '/contact', member: '/api-keys', admin: '/api-keys' }
const CRASH = /^(Global error|Vue error)\b|\b(TypeError|ReferenceError|RangeError|SyntaxError)\b/
/** The console failing to import a chunk, as it logs it (Chromium's words): the router's onError for a view answers it by
 *  clearing the asset cache and reloading the console (a stale chunk after a deploy); the error boundary catches it for a
 *  component imported later (QuickAgentModal, V0590's deployed proof fes-20261010T143954Z-5c0d) and shows its panel; and
 *  an import nothing awaits reaches the global handler as an unhandled rejection (the first sharded nightly,
 *  fes-20261031T032009Z-906c, recovery_sweep_member on /snake-arena: 18 chunks dropped at one call of the cold load, then
 *  "Router error: ... DashboardLayout" and "Unhandled promise rejection: ... ApiKeys", judged a crash because the second
 *  form was not this one; passed on the retry). */
const CHUNK_IMPORT = /^(Router error|Error caught by boundary|Unhandled promise rejection): TypeError: Failed to fetch dynamically imported module: /
/** A run may take some pages only (FESUITE_RECOVERY_ONLY, a regex on the route path); the rest are one NOT MEASURED row. */
const ONLY = process.env.FESUITE_RECOVERY_ONLY ? new RegExp(process.env.FESUITE_RECOVERY_ONLY) : null
/** Pages whose defect this sweep found and a branch fixed, not yet in an image: left out with the reason, so the nightly
 *  stays a measurement of everything else (fe/suite-next-image empties this map and holds the pages to the fix). */
const PENDING_FIX: Record<string, string> = {
  // fe/suite-next-image: empty, every page measured (the fixes this branch waits for are in the image it runs on)
}
/** How long the page may take to go quiet before the sweep leaves the document. Leaving it while the console still
 *  lazy-loads its chunks cancels them in the browser (net::ERR_FAILED, never reaching nginx): 15 chunks once each on
 *  V0587's member sweep, 2026-10-09, read by the capture as failed calls. A bound, so a busy page is still left. */
const QUIET_MS = 10_000
/** Where the sweep was when each moment began (a page and a phase), to name the phase of every transport failure the
 *  capture keeps (2026-10-09: the chunk failures did not fall in the leave window; the phases say where they do). */
type Phase = 'fresh' | 'cold' | 'in-place' | 'quiet' | 'back' | 'fresh-again' | 'leave'
const phases: Array<{ at: number, page: string, phase: Phase }> = []
const mark = (page: string, phase: Phase) => { phases.push({ at: Date.now(), page, phase }) }
function phaseOf(at: number | undefined): string {
  if (at === undefined) return 'unknown'
  let last: { page: string, phase: Phase } | null = null
  for (const p of phases) { if (p.at <= at) last = p; else break }
  return last ? `${last.phase} of ${last.page}` : 'before the first page'
}
/** Leave the document only once it is quiet (bounded: a page that polls never goes idle, and is left anyway). The stray
 *  chunk failures once taken for this moment were the suite's own interception meeting the HTTP/2 connection's request
 *  limit (Capture.interceptionDrop): they fell in a fresh load, not here. */
async function leaveDocument(page: Page): Promise<void> {
  await page.waitForLoadState('networkidle', { timeout: QUIET_MS }).catch(() => { /* a polling page: leave it */ })
  mark(phases.length ? phases[phases.length - 1].page : '', 'leave')
  await page.goto('about:blank')
}

interface PageState { at: string; claims: string[]; links: string[]; failedNotices: number; text: string[] }
/** A sentence that says a read failed (the honest sentence while failing; kept after recovery, it is the failure kept). */
const READ_FAILED_SAID = /could not be read|could not read|couldn['’]t be read/i
interface Finding {
  audience: Audience; page: string
  /** the cold load: where it landed, and whether it showed the console at all */
  coldAt: string; coldError: string
  signout: string; crashes: string[]
  /** "none"/"off" sentences after recovery that a fresh load does not show: the failure the console kept */
  kept: string[]
  /** links a fresh load shows that the recovered page does not: a door the kept failure hid */
  hidden: string[]
  /** in place (FESUITE_RECOVERY_IN_PLACE=1): ms until the page matched its fresh load by itself, null = not measured or not
   *  within IN_PLACE_MS; inPlaceDiff = what still differed at the bound */
  inPlaceMs: number | null
  inPlaceDiff: string[]
  /** visible text after recovery that differs from a fresh load (named: a live page can differ between two loads) */
  textDiff: string[]
  /** why this page measured nothing (the console reloaded itself for a chunk the suite's interception dropped) */
  notMeasured?: string
  /** the return, for the record (named, not judged): what our origin refused (>= 400) and what failed or was cancelled
   *  in the browser from the return's start until the recovered page was read, and whether the console reloaded itself
   *  after its cold load (performance.timeOrigin moved). 2026-10-18: the V0622 nightly's /pocket/notifications showed its
   *  read-failed notice after recovery on the first attempt, the transport record held none of its calls (a cancelled
   *  call is not kept there), nothing said how its read on the return ended, and the retry passed. */
  backRefused?: string[]
  backFailed?: string[]
  reloaded?: boolean
  /** a second fresh load, taken only when the first comparison named something kept or hidden: what it cleared */
  secondReference?: string
}

/** The page shows what its fresh load shows: the same route, the same "none"/"off" sentences, the same links. */
function differences(st: PageState, fresh: PageState): string[] {
  if (st.at !== fresh.at) return [`showed ${st.at}, a fresh load ${fresh.at}`]
  return [...st.claims.filter((c) => !fresh.claims.includes(c)).map((c) => `kept "${c.slice(0, 100)}"`),
    ...(st.failedNotices > fresh.failedNotices ? [`${st.failedNotices - fresh.failedNotices} read-failed notice(s) a fresh load does not show`] : []),
    ...fresh.links.filter((l) => !st.links.includes(l)).map((l) => `missing door ${l}`),
    ...textDifferences(st, fresh)]
}

/** What the recovered page kept and hid, against one or more fresh loads of it: a claim is kept only if no fresh load on
 *  the recovered route shows it, a door hidden only if every such fresh load shows it, and a route kept only if no fresh
 *  load landed where the recovered console did. With one reference this is the judgment the sweep made before 2026-10-31. */
function judged(rec: PageState, refs: PageState[]): { same: boolean; kept: string[]; hidden: string[] } {
  const on = refs.filter((r) => r.at === rec.at)
  if (!on.length) return { same: false, kept: [`the console showed ${rec.at || 'nothing'}, a fresh load ${refs[0].at}`], hidden: [] }
  const notices = Math.max(...on.map((r) => r.failedNotices))
  return {
    same: true,
    kept: [...rec.claims.filter((c) => !on.some((r) => r.claims.includes(c))),
      ...(rec.failedNotices > notices ? [`${rec.failedNotices - notices} read-failed notice(s) still shown`] : [])],
    hidden: on[0].links.filter((l) => !rec.links.includes(l) && on.every((r) => r.links.includes(l))),
  }
}

/** Text the page shows that a fresh load does not, and the reverse (named: a live page can differ between two loads). */
function textDifferences(st: PageState, fresh: PageState): string[] {
  const extra = st.text.filter((t) => !fresh.text.includes(t))
  const missing = fresh.text.filter((t) => !st.text.includes(t))
  return [...extra.slice(0, 3).map((t) => `text a fresh load lacks: "${t.slice(0, 90)}"`),
    ...missing.slice(0, 3).map((t) => `text missing: "${t.slice(0, 90)}"`),
    ...(extra.length + missing.length > 6 ? [`+${extra.length + missing.length - 6} more text difference(s)`] : [])]
}

/** The console's own links on screen (hash routes), each once. */
async function doorLinks(page: Page): Promise<string[]> {
  const hrefs = await page.evaluate((owned) => [...document.querySelectorAll('a[href^="#/"]')]
    .filter((a) => { const r = a.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !a.closest(owned) })
    .map((a) => (a.getAttribute('href') || '').split('?')[0]), OWNED_ELSEWHERE)
  return [...new Set(hrefs)].sort()
}

/** The page's visible text, each node once: whitespace collapsed, digits as # (a counter is not content), 3+ words. */
async function visibleText(page: Page): Promise<string[]> {
  const texts = await page.evaluate((owned) => {
    const out: string[] = []
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').replace(/\s+/g, ' ').trim()
      if (!t || t.length > 400) continue
      const el = n.parentElement
      if (!el || el.closest('script, style, noscript, [aria-hidden="true"], [data-testid="toast"]') || el.closest(owned)) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      out.push(t)
    }
    return out
  }, OWNED_ELSEWHERE)
  return [...new Set(texts.map((t) => t.replace(/\d+([.,]\d+)*/g, '#')).filter((t) => t.split(' ').length >= 3))]
}

/** A page still saying it is loading has not answered yet. settle() ends on half a second of quiet network, and a page
 *  whose reads run one after another can pause that long between them: /ourchat read "Loading…" after settle() on its
 *  fresh load AND after recovery, and "No threads yet" 6 s later (2026-10-09, V0588), so the sweep named the true empty
 *  state "kept" whenever the two reads fell differently. Both reads wait until no loading words show (bounded), so a
 *  page is compared with itself once loaded. */
// 2026-10-10: and a live feed that is still connecting (the MCP tester's "Waiting for the store to answer." and its
// "CONNECTING…" pill: its stream answers about 2 s after the person is back, measured; the sweep read it before that)
const LOADING_SAID = String.raw`^(loading|reading)\b[^.!?]{0,40}(…|\.\.\.)?$|^waiting for the [^.!?]{0,40}\.?$|^connecting(…|\.\.\.)$`
const LOADED_MS = 8000
async function untilLoaded(page: Page): Promise<void> {
  const t0 = Date.now()
  while (Date.now() - t0 < LOADED_MS) {
    const loading = await page.evaluate(([src, owned]) => {
      const re = new RegExp(src, 'i')
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const t = (n.textContent || '').replace(/\s+/g, ' ').trim()
        if (!t || t.length > 60 || !re.test(t)) continue
        const el = n.parentElement
        if (!el || el.closest('script, style, noscript, [aria-hidden="true"]') || el.closest(owned)) continue
        const r = el.getBoundingClientRect()
        if (r.width > 0 && r.height > 0) return true
      }
      return false
    }, [LOADING_SAID, OWNED_ELSEWHERE] as const).catch(() => false)
    if (!loading) break
    await page.waitForTimeout(250)
  }
  await settle(page)
}

/** A failure the console SHOWS that is neither a "none" nor an "off" sentence (2026-10-10, both found in the named text
 *  differences on V0589): the error panel of its error boundary (data-testid since V0590; its English title before), and
 *  the create-agent window open over a page (QuickAgentModal's scrim), which a cold boot opened for a member who has an
 *  agent and which stayed open once the answers were back. */
async function failuresShown(page: Page): Promise<string[]> {
  const out: string[] = []
  const panel = page.locator('[data-testid="error-boundary"]:visible, h3:visible:text-is("Oops! Something went wrong")')
  if (await panel.count().catch(() => 0)) out.push('the console\'s error panel ("Oops! Something went wrong")')
  if (await page.locator('.qa-scrim[role="dialog"]:visible').count().catch(() => 0)) out.push('the create-agent window, open')
  return out
}

async function readState(page: Page): Promise<PageState> {
  const text = await visibleText(page)
  return {
    at: await currentRoute(page),
    claims: [...await emptyClaims(page), ...await offClaims(page), ...text.filter((t) => READ_FAILED_SAID.test(t)),
      ...await failuresShown(page)],
    links: await doorLinks(page),
    // a caller's data-testid replaces the notice's own "read-failed" (Vue attribute fallthrough); data-read-failed is
    // the notice's own mark since V0576, as the failing-reads sweep counts it
    failedNotices: await page.locator('[data-testid$="read-failed"]:visible, [data-read-failed]:visible').count(),
    text,
  }
}

function failer() {
  // V0672 72-T2: the failer's state only; the interception itself is support/narrowFailer.ts (the registry's calls and nothing else are paused)
  const state = { on: false, calls: 0, logout: 0 }
  const hit = (u: URL) => {
    state.calls += 1
    if (/\/auth\/logout$/.test(u.pathname)) state.logout += 1
  }
  return { state, hit }
}

async function recoverySweep(page: Page, steps: Steps, capture: Capture, audience: Audience, tier: Tier, findings: Finding[]): Promise<void> {
  await openRoute(page, audience === 'visitor' ? '/login' : '/mission-control')
  const all = await appRoutes(page)
  const cfg = await publicConfig(page)
  const quiet = QUIET[audience]
  const driven = all.filter((r) => audienceOf(r) === audience).filter((r) => {
    if (NOT_DRIVEN[r.path]) { steps.notMeasured(`recover${r.path}`, tier, `not opened headless: ${NOT_DRIVEN[r.path]}`); return false }
    const away = landsOnNotDriven(r, cfg)
    if (away) { steps.notMeasured(`recover${r.path}`, tier, `not opened headless: ${away}`); return false }
    if (r.path === quiet) { steps.notMeasured(`recover${r.path}`, tier, 'the sweep\'s quiet page (the person moves there once the answers are back)'); return false }
    if (PENDING_FIX[r.path]) { steps.notMeasured(`recover${r.path}`, tier, `a defect found here waits for its image: ${PENDING_FIX[r.path]}`); return false }
    return true
  })
  if (ONLY) {
    const out = driven.filter((r) => !ONLY.test(r.path))
    if (out.length) steps.notMeasured('recover-others', tier, `${out.length} page(s) left out of this run by FESUITE_RECOVERY_ONLY=${ONLY.source}`)
    driven.splice(0, driven.length, ...driven.filter((r) => ONLY.test(r.path)))
  }
  if (!driven.length) {
    // a filter that leaves this audience no page measured nothing here: say so, and do not fail the sweep's own check
    steps.notMeasured('recover-pages', tier, `no page of this audience in this run${ONLY ? ` (FESUITE_RECOVERY_ONLY=${ONLY.source})` : ''}`)
    return
  }
  // a cold console logs the failures it handles while every read fails; crashes are read per page, after recovery
  capture.allowConsole(/[\s\S]*/, 'the recovery sweep boots each page while every read fails; it reads sign-outs and crashes per page')
  // (no allowance for the balance fallback's 404s here: fe/balance-fallback-same-agents 4e9c5b70 stops the store asking
  // revoked agents; a 404 here is that defect, red until an image carries the fix)
  const f = failer()
  // The failer's route holds each page's cold window only (installed and removed around it below). A request the suite's
  // route interception holds loses Chromium's own retry of a refused HTTP/2 stream (Capture.interceptionDrop): a route
  // left on for the whole sweep dropped the fresh loads' and the returns' reads at the connection's request limit, and the
  // sweep read the page's honest "could not be read" as a kept failure (2026-10-18, V0623's proof fes-20261018T073722Z-16ad:
  // recovery_sweep_admin, /frame-management, three GETs of the return at call 8534; passed on the retry).
  const keptPages: string[] = []
  const hiddenPages: string[] = []
  const notInPlacePages: string[] = []
  let asked = 0
  let coldLoads = 0
  try {
    for (const r of driven) {
      for (const e of EXPECTED_REFUSALS.filter((x) => x.route.test(r.path))) capture.allow(e.call, e.status, e.reason)
      await steps.check(`recover${r.path}`, tier, async () => {
        // the reference first: the same page loaded fresh, every answer let through from the start. A reference load the
        // suite's own interception hit (Capture.interceptionDrop) is not the page's own answer: V0590's deployed proof
        // (fes-20261010T143954Z-5c0d) compared /registries with a fresh load whose directory read was dropped and named the
        // RECOVERED page's sections as kept. It is taken once more; hit again, the page is NOT MEASURED with the drops named.
        let fresh: PageState | null = null
        let freshDrops: string[] = []
        for (let take = 1; take <= 2 && !fresh; take++) {
          await leaveDocument(page)
          mark(r.path, 'fresh')
          const before = capture.checkpoint()
          await openRoute(page, r.path)
          await settle(page)
          await untilLoaded(page)
          const st = await readState(page)
          freshDrops = capture.transport.slice(before.transport).filter((t) => capture.interceptionDrop(t))
            .map((t) => `${t.method} ${t.path}`)
          if (!freshDrops.length) fresh = st
        }
        if (!fresh) {
          const reason = `the fresh load the page is compared with lost ${freshDrops.length} call(s) to the suite's own interception `
            + `twice (Capture.interceptionDrop: ${freshDrops.slice(0, 3).join(', ')}), so there was nothing to compare with`
          findings.push({ audience, page: r.path, coldAt: '', coldError: '', signout: '', crashes: [], kept: [], hidden: [],
            inPlaceMs: null, inPlaceDiff: [], textDiff: [], notMeasured: reason })
          return new NotMeasuredHere(reason)
        }
        f.state.calls = 0
        f.state.logout = 0
        let coldError = ''
        f.state.on = true
        const narrow: NarrowFailer = await installNarrowFailer(page, ORIGIN, { status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY },
          f.hit, () => f.state.on)
        // where the capture stood when the cold document began (what it records after belongs to that document)
        let coldDoc = capture.checkpoint()
        try {
          // a fresh document: nothing the console read before is in memory (module caches start empty)
          await leaveDocument(page)
          coldDoc = capture.checkpoint()
          mark(r.path, 'cold')
          coldLoads += 1
          await openRoute(page, r.path).catch((e) => { coldError = String((e as Error)?.message || e).split('\n')[0].slice(0, 160) })
          await page.waitForTimeout(WATCH_MS)
        } finally {
          f.state.on = false
          await narrow.remove()
        }
        let signinFailer: NarrowFailer | null = null
        if (PROVOKE_SIGNIN_FAIL_MS > 0) {
          const until = Date.now() + PROVOKE_SIGNIN_FAIL_MS
          signinFailer = await installNarrowFailer(page, ORIGIN, { status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY },
            () => {}, () => Date.now() < until, SIGNIN_SCOPE)
        }
        asked += f.state.calls
        const coldAt = await currentRoute(page).catch(() => '')
        // the cold document's start: a later read that differs is a document the console reloaded itself into
        const coldOrigin = await page.evaluate(() => performance.timeOrigin).catch(() => 0)
        const cp = capture.checkpoint()
        // in place: the person stays; the page must come back by itself (a bound, so the wait ends on either outcome)
        let inPlaceMs: number | null = null
        let inPlaceDiff: string[] = []
        if (IN_PLACE && coldAt === r.path) {
          mark(r.path, 'in-place')
          const t0 = Date.now()
          let diff = differences(await readState(page), fresh)
          while (diff.length && Date.now() - t0 < IN_PLACE_MS) {
            await page.waitForTimeout(500)
            diff = differences(await readState(page), fresh)
          }
          if (diff.length) inPlaceDiff = diff
          else inPlaceMs = Date.now() - t0
        }
        // the answers are back: the person moves on inside the console (no reload)
        mark(r.path, 'quiet')
        await hashTo(page, quiet).catch(() => '')
        await settle(page)
        await page.waitForTimeout(DWELL_MS)
        mark(r.path, 'back')
        // the return, for the record: what our origin refused, and what failed or was cancelled in the browser (the
        // capture keeps no cancelled call), from here until the recovered page is read
        const backCp = capture.checkpoint()
        const backFailed: string[] = []
        const onBackFailed = (req: Request) => {
          try {
            const u = new URL(req.url())
            if (u.origin === ORIGIN) backFailed.push(`${req.method()} ${u.pathname} ${req.failure()?.errorText || 'failed'}`)
          } catch { /* not a URL of ours */ }
        }
        page.on('requestfailed', onBackFailed)
        let rec: PageState
        let returnNotMeasured = ''
        let returnedOnSecondPress = ''
        try {
          // arrived also where the fresh load landed: a route that replaces itself (/pocket/pay -> /pocket/home) never
          // shows its own path, and the wait for it ran its 15 s out, past the page's 8 s notice (2026-10-10, measured)
          const goBack = async () => hashTo(page, r.path, 15_000, [fresh.at]).catch(() => '')
          let backAt = await goBack()
          // V0672 72-T3: read where the router ARRIVED. A page that requires an agent, opened before the agent's own re-sign-in (the store's backoff, lifecycle 60), is
          // cancelled by the router guard and the person stays on the quiet page; reading that page as the recovered one was a false failure (bd85, /forex).
          let pressedAgain = false
          let agentActing = false
          let waitedMs = 0
          let step = returnDecision({ arrived: returnArrival(r.path, fresh.at, backAt) === 'arrived', pressedAgain, agentActing })
          if (step.action === 'wait-for-agent-and-press-again') {
            const t0 = Date.now()
            agentActing = await page.locator('.as-trigger .as-avatar').first().waitFor({ state: 'visible', timeout: AGENT_BACK_MS }).then(() => true, () => false)
            waitedMs = Date.now() - t0
            pressedAgain = true
            backAt = await goBack()
            step = returnDecision({ arrived: returnArrival(r.path, fresh.at, backAt) === 'arrived', pressedAgain, agentActing })
          }
          if (step.action === 'not-measured') {
            const warning = (await page.getByText('Your agent could not sign in just now').count().catch(() => 0)) ? 'Your agent could not sign in just now' : ''
            returnNotMeasured = returnNotMeasuredReason({ asked: r.path, stayedAt: backAt, waitedMs, warning })
          }
          if (pressedAgain && !returnNotMeasured) returnedOnSecondPress = `the return arrived on the second press, after the agent acted again (${Math.round(waitedMs / 100) / 10} s)`
          await settle(page)
          await untilLoaded(page)
          rec = await readState(page)
        } finally {
          page.off('requestfailed', onBackFailed)
          await signinFailer?.remove()
        }
        const backRefused = capture.refused.slice(backCp.refused).map((x) => `${x.method} ${x.path} answered ${x.status}`)
        const reloaded = await page.evaluate(() => performance.timeOrigin).then((o) => !!coldOrigin && o !== coldOrigin)
          .catch(() => false)
        const crashes = [...capture.pageErrors.slice(cp.pageErrors).map((e) => `uncaught ${e.text}`),
          ...capture.consoleErrors.slice(cp.consoleErrors).map((c) => c.text).filter((t) => CRASH.test(t))]
        const signout = f.state.logout ? `the page asked POST /auth/logout ${f.state.logout}x`
          : audience !== 'visitor' && rec.at.startsWith('/login') && !r.path.startsWith('/login') ? 'the console landed on /login' : ''
        // V0672 72-T2: a cold document that lost any of the ENTRY's own static imports (the document's preloads, stylesheets and scripts) to the suite's own
        // interception never started its app: it kept index.html's static landing text, which a fresh load lacks (fes-20261122T131607Z-b230, /pocket/home: 16
        // files lost before any API call, judged "public landing kept"). With no sign-out, no redirect to /login and no crash there is nothing the console kept to
        // judge: NOT MEASURED, the dropped files named. The chunk rule below needs a later import to crash, which an entry that never ran does not log.
        const entryVerdict = entryDropVerdict({
          dropped: capture.transport.slice(coldDoc.transport).filter((t) => capture.interceptionDrop(t)),
          entry: entryPathsFromHtml(await page.content().catch(() => '')), signout, crashes })
        if (entryVerdict) {
          findings.push({ audience, page: r.path, coldAt, coldError, signout, crashes, kept: [], hidden: [], inPlaceMs: null,
            inPlaceDiff: [], textDiff: [], notMeasured: entryVerdict.notMeasured })
          return new NotMeasuredHere(entryVerdict.notMeasured)
        }
        // V0672 72-T3: the return never arrived and the agent was not acting again within the bound (returnStep.ts): the page the console recovered to could not be
        // read, which is NOT MEASURED naming the guard's cancellation. A sign-out or a crash still stands as the failure it is.
        if (returnNotMeasured && !signout && !crashes.length) {
          findings.push({ audience, page: r.path, coldAt, coldError, signout, crashes, kept: [], hidden: [], inPlaceMs: null,
            inPlaceDiff: [], textDiff: [], notMeasured: returnNotMeasured })
          return new NotMeasuredHere(returnNotMeasured)
        }
        // A chunk the suite's own interception dropped in this document (Capture.interceptionDrop: an HTTP/2 stream refused
        // at the connection's request limit) stays failed in Chromium's module map for the document's life, so a later
        // import of a view that needs it fails; the console's router.onError reloads for exactly that (a stale chunk after
        // a deploy), and what the console kept went with the reload (nightly fes-20261010T032001Z-8d52, /firms: seven
        // chunks dropped in the cold load, "Router error: ... DashboardLayout" once back, passed on the retry). That page
        // is NOT MEASURED. Still judged: any other crash, a sign-out, an asset the server refused, the reload banner.
        const drops = capture.transport.slice(coldDoc.transport).filter((t) => t.path.startsWith('/assets/') && capture.interceptionDrop(t))
        if (drops.length && crashes.length && crashes.every((c) => CHUNK_IMPORT.test(c)) && !signout
          && !capture.refused.slice(coldDoc.refused).some((x) => x.path.startsWith('/assets/'))
          && !(await page.locator('#cc-update-banner').count().catch(() => 0))) {
          const reason = `${drops.length} chunk GET(s) the suite's own interception dropped in this document `
            + `(Capture.interceptionDrop; first ${drops[0].path} at ${phaseOf(drops[0].at)}) failed a later import `
            + `("${crashes[0].replace(/^(Router error|Error caught by boundary): /, '').slice(0, 140)}"); the router reloads for a `
            + 'stale chunk and the error boundary shows its panel, so what the console kept could not be read'
          findings.push({ audience, page: r.path, coldAt, coldError, signout, crashes, kept: [], hidden: [], inPlaceMs: null,
            inPlaceDiff: [], textDiff: [], notMeasured: reason })
          return new NotMeasuredHere(reason)
        }
        // only the page's own words: a recovered console that shows another route is named as such; a route the fresh
        // load shows and the recovered console still redirects is the failure kept, too
        let { same, kept, hidden } = judged(rec, [fresh])
        // The reference can be the incomplete read (the sharded A/B, fes-20261031T011514Z-2132, recovery_sweep_member,
        // /registries: the fresh load lacked the federated index's sections, so the recovered page's "No season yet." and
        // "Switched off on this registry." read as kept; the retry passed). Before naming anything, a second fresh load:
        // what it shows was no failure kept. A second load the suite's own interception hit leaves the first judgment.
        let secondReference: string | undefined
        if (kept.length || hidden.length) {
          await leaveDocument(page)
          mark(r.path, 'fresh-again')
          const before2 = capture.checkpoint()
          await openRoute(page, r.path)
          await settle(page)
          await untilLoaded(page)
          const again = await readState(page)
          const drops2 = capture.transport.slice(before2.transport).filter((t) => capture.interceptionDrop(t))
          if (drops2.length) {
            secondReference = `a second fresh load lost ${drops2.length} call(s) to the suite's own interception; the first judgment stands`
          } else {
            const was = [...kept, ...hidden]
            ;({ same, kept, hidden } = judged(rec, [fresh, again]))
            const cleared = was.filter((x) => !kept.includes(x) && !hidden.includes(x))
            secondReference = cleared.length
              ? `a second fresh load showed what the first lacked, so ${cleared.length} of ${was.length} were no failure kept: ${cleared.slice(0, 3).map((c) => c.slice(0, 80)).join('; ')}`
              : `a second fresh load agreed with the first (${was.length} named)`
          }
        }
        const textDiff = same ? textDifferences(rec, fresh) : []
        findings.push({ audience, page: r.path, coldAt, coldError, signout, crashes, kept, hidden, inPlaceMs, inPlaceDiff, textDiff,
          backRefused, backFailed, reloaded, ...(secondReference ? { secondReference } : {}) })
        if (inPlaceDiff.length) notInPlacePages.push(`${r.path} (${inPlaceDiff[0].slice(0, 80)}${inPlaceDiff.length > 1 ? ` +${inPlaceDiff.length - 1}` : ''})`)
        if (kept.length) keptPages.push(`${r.path} ("${kept[0].slice(0, 80)}"${kept.length > 1 ? ` +${kept.length - 1}` : ''})`)
        if (hidden.length) hiddenPages.push(`${r.path} (${hidden.slice(0, 3).join(' ')}${hidden.length > 3 ? ` +${hidden.length - 3}` : ''})`)
        const problems: string[] = []
        if (signout) problems.push(`a cold failure signed the person out: ${signout}`)
        if (crashes.length) problems.push(`it crashed once the answers were back: ${crashes.slice(0, 2).join(' | ')}`)
        // judged since 2026-10-10 (the header): the details stay in the row's own words below
        if (kept.length) problems.push(`it kept ${kept.length} failure(s) once the answers were back`)
        if (hidden.length) problems.push(`it hid ${hidden.length} door(s) a fresh load shows`)
        const said = [
          `${f.state.calls} call(s) answered 502 on the cold load${coldError ? ` (the console did not show: ${coldError})` : coldAt !== r.path ? ` (it showed ${coldAt || 'nothing'})` : ''}`,
          ...(IN_PLACE ? [inPlaceMs !== null ? `in place: back by itself after ${inPlaceMs} ms`
            : inPlaceDiff.length ? `NOT back in place within ${IN_PLACE_MS / 1000} s: ${inPlaceDiff.slice(0, 3).join('; ')}`
              : `in place: not measured (the cold load showed ${coldAt || 'nothing'})`] : []),
          ...(returnedOnSecondPress ? [returnedOnSecondPress] : []),
          ...(!same ? [`after recovery the console showed ${rec.at}, a fresh load ${fresh.at}`] : []),
          ...(textDiff.length ? [`text after recovery differs from a fresh load: ${textDiff.slice(0, 3).join('; ')}`] : []),
          ...(kept.length ? [`KEPT after recovery (not on a fresh load): "${kept.slice(0, 2).map((c) => c.slice(0, 120)).join('" | "')}"`] : []),
          ...(hidden.length ? [`doors a fresh load shows and the recovered page does not: ${hidden.slice(0, 5).join(', ')}`] : []),
          // the return's record (named, not judged), with a kept failure or a hidden door only: what explains them
          ...((kept.length || hidden.length) && (backRefused.length || backFailed.length)
            ? [`on the return: ${[...backRefused, ...backFailed].slice(0, 4).join('; ')}`] : []),
          ...((kept.length || hidden.length) && reloaded ? ['the console reloaded itself after its cold load'] : []),
          ...(secondReference ? [secondReference] : []),
        ].join('; ')
        if (problems.length) throw new Error(`${problems.join(' | ')} | ${said}`)
        return said
      })
    }
  } finally {
    f.state.on = false   // each page's cold window installs and removes its own narrow failer (support/narrowFailer.ts)
  }
  await steps.run('the-cold-loads-were-failed', tier, async () => {
    // a sweep whose cold loads asked nothing measured nothing: the route, not the pages. No cold load at all is another
    // fact: every page this run took was NOT MEASURED before its cold load (a fresh reference the interception hit twice)
    if (!coldLoads) return new NotMeasuredHere(`no page of the ${driven.length} reached its cold load`)
    expect(asked, 'calls answered 502 across the cold loads').toBeGreaterThan(0)
    return `${asked} call(s) answered 502 across ${coldLoads} cold load(s)`
  })
  if (IN_PLACE) {
    await steps.run('back-in-place', tier, async () => {
      // named, not judged: a page whose failed read waits for a person's Try again is honestly "not in place" too
      if (!notInPlacePages.length) return `every page came back by itself within ${IN_PLACE_MS / 1000} s (${driven.length} page(s))`
      return `${notInPlacePages.length} of ${driven.length} page(s) not back by themselves within ${IN_PLACE_MS / 1000} s: ${notInPlacePages.join(', ')}`
    })
  }
  await steps.run('transport-failures-by-phase', tier, async () => {
    // named, not judged: where each call that never got an answer failed (the capture's page-clean row judges them)
    if (!capture.transport.length) return 'no call failed in transport'
    const byPhase = new Map<string, string[]>()
    const rows = capture.transport.map((t) => ({ method: t.method, path: t.path, failure: t.failure, route: t.route,
      phase: phaseOf(t.at), chromium: capture.cdpWord(t), interception: capture.interceptionDrop(t), seq: t.seq, at: t.at }))
    for (const r of rows) {
      const k = r.phase.replace(/ of .*/, '')
      byPhase.set(k, [...(byPhase.get(k) || []), `${r.path}${r.route ? ` (${r.route})` : ''} at ${r.phase}${r.chromium ? ` [${r.chromium}]` : ''}`])
    }
    // every row, for the reader (the row's text keeps four per phase)
    fs.writeFileSync(test.info().outputPath(`recovery-transport-${audience}.json`), JSON.stringify(rows, null, 2) + '\n')
    return [...byPhase.entries()].map(([k, v]) => `${v.length} in the ${k} phase: ${v.slice(0, 4).join('; ')}`).join(' | ')
  })
  await steps.run('kept-after-recovery', tier, async () => {
    // named, not judged (see the header): the list a reader goes through
    if (!keptPages.length && !hiddenPages.length) return `no page kept a failure once the answers were back (${driven.length} page(s))`
    return [
      keptPages.length ? `${keptPages.length} page(s) said "none"/"off" after recovery that a fresh load does not: ${keptPages.join(', ')}` : '',
      hiddenPages.length ? `${hiddenPages.length} page(s) missed doors a fresh load shows: ${hiddenPages.join(', ')}` : '',
    ].filter(Boolean).join('; ')
  })
}

function writeFindings(findings: Finding[]): void {
  fs.writeFileSync(test.info().outputPath('recovery.json'), JSON.stringify(findings, null, 2) + '\n')
}

test('recovery_sweep_visitor', async ({ page, steps, capture }) => {
  test.setTimeout(45 * 60_000)
  const findings: Finding[] = []
  try { await recoverySweep(page, steps, capture, 'visitor', 'ui:public', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})

test('recovery_sweep_member', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(60 * 60_000)
  const dev = await registerDeveloper(api, 'recovermember')
  const agent = await createAgentApi(api, dev, 'recovery-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const findings: Finding[] = []
  try { await recoverySweep(page, steps, capture, 'member', 'ui:developer', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})

test('recovery_sweep_admin', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(60 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // the shared frame admin: logged in over the API, never signed out (a sign-out a failing page asks for is answered in
  // the browser and never reaches the registry)
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const findings: Finding[] = []
  try { await recoverySweep(page, steps, capture, 'admin', 'ui:admin', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})
