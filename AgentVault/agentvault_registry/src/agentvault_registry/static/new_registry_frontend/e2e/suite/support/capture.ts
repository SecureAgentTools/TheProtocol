/**
 * Everything a page says while a lifecycle drives it (§FESUITE): console errors, uncaught exceptions, failed
 * transports and every refused or failed call to our own origin. A lifecycle that "passes" while the console logs an
 * error or a call answers 500 has not passed, so the fixture fails the test on anything unexpected at its end.
 *
 * A lifecycle that provokes a refusal on purpose (a negative step) says so with allow(): the pattern, the status it
 * expects and why. An allowance that never matched is reported too: it is a claim the run did not measure. allow() never
 * accepts a 5xx. The one 5xx a lifecycle may provoke is the ledger gate's refusal (§LEDGERGATE: the TEG refuses a new
 * value movement while its ledger cannot record it), and only through allowLedgerRefusal(): it accepts a 503 on a
 * matching call only when the answer IS that refusal, passed on whole (ledgerWord: the TEG's code word first in the
 * detail and a Retry-After on the wire); any other 503 there stays unexpected.
 *
 * Nothing secret is kept: a call is recorded as method, path WITHOUT the query string, status and duration; never a
 * header, never a body.
 */
import type { ConsoleMessage, Page, Request, Response } from '@playwright/test'
import { guardAsk, judgeAdminAsks, sentAsk, type AdminAsk, type OpenAdminCall } from './adminCalls'

export interface NetRow { method: string; path: string; status: number; ms: number | null; failure?: string; route?: string; bearer?: boolean; by?: string; at?: number; seq?: number; ledger?: LedgerWord }
/** What a 503 says of the ledger gate (§LEDGERGATE): 'whole' = its refusal passed on whole (the code word first in the
 *  detail, a Retry-After on the wire), 'no-retry-after' = the code word without the header; absent = not the gate's. */
export type LedgerWord = 'whole' | 'no-retry-after'
export interface MsgRow { type: string; text: string; where: string; route?: string; at?: number }
/** Where a capture stands: what came after it belongs to whatever the page or lifecycle did since (checkpoint(), since(), adminSince()). */
export interface Checkpoint { refused: number; transport: number; pageErrors: number; consoleErrors: number; admin: number; warnings: number }
/** A refusal a page earns by design (support/pages.ts EXPECTED_REFUSALS): on the routes it names the call answers `status`,
 *  and the page reads that as "nothing to show". `everyTest`: the capture fixture holds it in every test, lifecycles included,
 *  not only on the routes a sweep walks. `oncePerCall`: it covers the first answer for each distinct call in a test; the
 *  same call answered again is a finding. */
export interface PageRefusal { route: RegExp; call: RegExp; status: number; reason: string; everyTest?: true; oncePerCall?: true }
/** `route`: only rows on a matching route; `oncePerCall`: only the first row of each call; `standing`: held for the whole
 *  test by the capture fixture (holdPageRefusal), so a test that never meets it does not list it as unused. */
interface Allowance { re: RegExp; statuses: number[] | null; reason: string; hits: number; route?: RegExp; oncePerCall?: boolean; standing?: boolean }
interface ConsoleAllowance { re: RegExp; reason: string; hits: number }

/** Console lines that are the browser's or the toolchain's, never the product's. Each has its reason. */
const BENIGN_CONSOLE: Array<[RegExp, string]> = [
  [/ResizeObserver loop (completed with undelivered notifications|limit exceeded)/i, 'the browser\'s benign ResizeObserver note'],
  [/^Global error: null$/, 'utils/errorHandler.ts prints the ResizeObserver note this way (§MCFOLD)'],
  [/Download the Vue Devtools extension/i, 'devtools hint'],
  [/^Blocked script execution in 'about:srcdoc' because the document's frame is sandboxed/i,
    'axe-core injecting itself into a script-less sandboxed preview frame (the suite\'s instrument, not the page)'],
]

/** V0685 85-LC8: the Downloads page's second read of the signed release document, from the apex's address. A browser that cannot
 *  reach the apex (the proof host has no route to its own public name) logs the transport failure of that one fetch; the page
 *  goes on without it ("where the numbers are"). Only that URL, and only an unreachable address or a connection that timed out. */
export const APEX_RELEASE_DOC_URL = 'https://theprotocol.cloud/downloads/frame-kit/latest.json'
export const APEX_RELEASE_DOC_UNREACHED = /^Failed to load resource: net::ERR_(ADDRESS_UNREACHABLE|CONNECTION_TIMED_OUT)$/

/** Transport failures that are not the product's: a navigation cancels its page's in-flight calls. */
const BENIGN_FAILURE = /net::ERR_ABORTED|NS_BINDING_ABORTED/
/** The host's docker churn makes Chromium drop in-flight calls; it is the environment, counted apart. */
export const ENV_FAILURE = /net::ERR_NETWORK_CHANGED|net::ERR_NETWORK_IO_SUSPENDED|net::ERR_NAME_NOT_RESOLVED|net::ERR_INTERNET_DISCONNECTED/

function short(s: string, n = 300): string {
  const one = s.replace(/\s+/g, ' ').trim()
  return one.length > n ? one.slice(0, n) + '…' : one
}

/** The ledger gate's word on an answer, from its status, its body and its Retry-After header (pure: the capture reads a
 *  503's body for this word alone and keeps nothing of it). */
export function ledgerWord(status: number, body: string, retryAfter: string | undefined): LedgerWord | undefined {
  if (status !== 503) return undefined
  let detail: unknown
  try { detail = (JSON.parse(body) as { detail?: unknown })?.detail } catch { return undefined }
  if (typeof detail !== 'string' || !detail.startsWith('ledger_unavailable:')) return undefined
  return /^\d+$/.test((retryAfter || '').trim()) ? 'whole' : 'no-retry-after'
}

export function pathOf(url: string): string {
  try {
    const u = new URL(url)
    return u.pathname
  } catch {
    return url.split('?')[0]
  }
}

export class Capture {
  readonly consoleErrors: MsgRow[] = []
  readonly consoleWarnings: MsgRow[] = []
  readonly pageErrors: MsgRow[] = []
  readonly refused: NetRow[] = []       // our origin answered >= 400
  readonly transport: NetRow[] = []     // a call that never got an answer (not an abort)
  readonly envDrops: NetRow[] = []      // ERR_NETWORK_CHANGED and friends
  /** Calls to the PEER frame that its CORS refused (the peer does not accept this console's origin). A deployment fact
   *  of the peer, named once by the smoke's peer_accepts_this_console row, not a defect of every page that reads it. */
  readonly peerCors: NetRow[] = []
  /** Every request of ours to an admin route, sent or not answered (V0674 74-AC): the member and visitor sweeps read it (adminSince). */
  readonly adminAsked: AdminAsk[] = []
  requests = 0
  private page: Page | null = null
  private readonly started = new Map<Request, number>()
  private readonly allowances: Allowance[] = []
  private readonly ledgerAllowances: Allowance[] = []
  private readonly consoleAllowances: ConsoleAllowance[] = []

  constructor(private readonly origins: string[], private readonly peerOrigins: string[] = []) {}

  private peer(url: string): boolean {
    try { return this.peerOrigins.includes(new URL(url).origin) } catch { return false }
  }

  /** Exactly our origins: scheme, host AND port (a peer's :8443 federation lane is not its console). */
  private ours(url: string): boolean {
    let o = ''
    try { o = new URL(url).origin } catch { return false }
    return this.origins.includes(o)
  }

  /** Which script asked for each URL (Chromium's own record of the initiator: the bundle chunk names the component). */
  private readonly initiators = new Map<string, string>()
  /** What Chromium itself said of each failed call of ours (Network.loadingFailed): whether the page cancelled it, and a
   *  block reason. Playwright's errorText alone cannot tell a chunk the page cancelled from one the network lost
   *  (2026-10-09: the recovery sweep's stray GET /assets/* net::ERR_FAILED never reached nginx). */
  private readonly cdpUrls = new Map<string, string>()
  private readonly cdpFailed: Array<{ path: string, at: number, canceled: boolean, blocked: string }> = []

  attach(page: Page): void {
    this.page = page
    void this.traceInitiators(page)
    page.on('console', (m: ConsoleMessage) => this.onConsole(m))
    page.on('pageerror', (e: Error) => {
      this.pageErrors.push({ type: 'pageerror', text: short(`${e.name}: ${e.message}`), where: pathOf(page.url()), route: this.routeNow() })
    })
    page.on('request', (r: Request) => {
      if (this.ours(r.url())) {
        this.requests += 1
        this.started.set(r, Date.now())
        const ask = sentAsk(r.method(), pathOf(r.url()), this.routeNow())
        if (ask) this.adminAsked.push(ask)
      }
    })
    page.on('requestfinished', (r: Request) => { void this.onFinished(r) })
    page.on('requestfailed', (r: Request) => this.onFailed(r))
  }

  private async traceInitiators(page: Page): Promise<void> {
    try {
      const cdp = await page.context().newCDPSession(page)
      await cdp.send('Network.enable')
      cdp.on('Network.requestWillBeSent', (e: any) => {
        const url = String(e?.request?.url || '')
        if (!this.ours(url)) return
        this.cdpUrls.set(String(e?.requestId), url)
        // Walk the whole stack, async parents included, to the first frame in a chunk that is not shared plumbing
        // (axios lives in the utils chunk; index and vendor are the app shell): that chunk is the component that asked.
        const frames: any[] = []
        for (let st = e?.initiator?.stack; st; st = st.parent) frames.push(...(st.callFrames || []))
        const chunkOf = (x: any) => String(x?.url || '').split('/').pop()?.replace(/-[A-Za-z0-9_-]{8}\.js$/, '') || ''
        const plumbing = /^(utils|index|vendor|client|axios|runtime-core|runtime-dom|reactivity|pinia|vue-router)$/i
        const f = frames.find((x) => /\/assets\//.test(String(x?.url || '')) && !plumbing.test(chunkOf(x)))
          || frames.find((x) => /\/assets\//.test(String(x?.url || ''))) || frames[0]
        if (!f) return
        this.initiators.set(`${e.request.method} ${pathOf(url)}`, `${chunkOf(f)}${f.functionName ? `:${f.functionName}` : ''}`)
      })
      cdp.on('Network.loadingFinished', (e: any) => { this.cdpUrls.delete(String(e?.requestId)) })
      cdp.on('Network.loadingFailed', (e: any) => {
        const id = String(e?.requestId)
        const url = this.cdpUrls.get(id)
        this.cdpUrls.delete(id)
        if (!url) return
        this.cdpFailed.push({ path: pathOf(url), at: Date.now(), canceled: !!e?.canceled, blocked: String(e?.blockedReason || '') })
      })
    } catch { /* not Chromium, or the session closed: the rows simply carry no initiator */ }
  }

  /** A refusal this lifecycle provokes on purpose. statuses null = any status >= 400. A pattern the capture already holds
   *  for the whole test (holdPageRefusal) stays as narrow as it is: a sweep's allow of the same entry adds nothing. */
  allow(re: RegExp, statuses: number | number[] | null, reason: string): void {
    if (this.allowances.some((a) => a.standing && a.re === re)) return
    const list = statuses === null ? null : Array.isArray(statuses) ? statuses : [statuses]
    this.allowances.push({ re, statuses: list, reason, hits: 0 })
  }

  /** A refusal a page earns whatever drives it (a PageRefusal marked everyTest; the capture fixture holds each for the
   *  whole test): covered only on its routes and, if oncePerCall, only for the first answer to each call. */
  holdPageRefusal(e: PageRefusal): void {
    this.allowances.push({ re: e.call, statuses: [e.status], reason: e.reason, hits: 0, route: e.route, oncePerCall: !!e.oncePerCall, standing: true })
  }

  /** The ledger gate's refusal, provoked on purpose (a store-outage drill): a 503 on a matching call is expected ONLY
   *  when it is that refusal passed on whole (ledgerWord 'whole'). Any other 5xx there stays unexpected. */
  allowLedgerRefusal(re: RegExp, reason: string): void {
    this.ledgerAllowances.push({ re, statuses: [503], reason, hits: 0 })
  }

  /** A console error this lifecycle provokes on purpose (the suite's own controls), with why. */
  allowConsole(re: RegExp, reason: string): void {
    this.consoleAllowances.push({ re, reason, hits: 0 })
  }

  private onConsole(m: ConsoleMessage): void {
    const type = m.type()
    if (type !== 'error' && type !== 'warning') return
    const text = short(m.text())
    if (BENIGN_CONSOLE.some(([re]) => re.test(text))) return
    // A refused call is already recorded as a NetRow; Chromium echoes it as "Failed to load resource".
    if (/^Failed to load resource: the server responded with a status of \d+/.test(text)) return
    // A call the host dropped (docker churn): the environment's, already counted from requestfailed.
    if (ENV_FAILURE.test(text)) return
    const loc = m.location()
    // The peer's CORS refusal, in Chromium's two words for it: the policy line, and the failed load it causes.
    const cors = text.match(/^Access to (?:fetch|XMLHttpRequest) at '([^']+)' from origin '[^']+' has been blocked by CORS policy/)
    if (cors && this.peer(cors[1])) return
    if (/^Failed to load resource: net::ERR_FAILED/.test(text) && loc?.url && this.peer(loc.url)) return
    // the apex's copy of the signed release document, from a browser with no route to the apex (the page reads on without it)
    if (APEX_RELEASE_DOC_UNREACHED.test(text) && loc?.url === APEX_RELEASE_DOC_URL) return
    // the route the page showed (2026-10-11: a console error named only its script, so the operators' render error
    // "translate(undefined, NaN)" could not say which page drew it)
    const row = { type, text, where: loc?.url ? pathOf(loc.url) : '', route: this.routeNow(), at: Date.now() }
    if (type === 'error') this.consoleErrors.push(row)
    else this.consoleWarnings.push(row)
  }

  private async onFinished(r: Request): Promise<void> {
    if (!this.ours(r.url())) return
    let resp: Response | null = null
    try { resp = await r.response() } catch { return }
    if (!resp) return
    // an answer the suite gave in the browser itself (sweeps/failing.spec.ts answers every call 502) is the suite's own,
    // not the registry's: that sweep reads what the page did with it, never the status
    if (resp.headers()['x-fesuite-injected']) return
    const status = resp.status()
    if (status < 400) return
    const t0 = this.started.get(r)
    // Whether the call carried a bearer at all (presence only, never the value): a 401 without one is a call the
    // page made with no session, a 401 with one is a session the server no longer accepts.
    let bearer = false
    try { bearer = /^bearer /i.test((await r.allHeaders()).authorization || '') } catch { /* unknown */ }
    const by = this.initiators.get(`${r.method()} ${pathOf(r.url())}`)
    // a 503's body is read for the ledger gate's word alone (nothing of it is kept)
    let ledger: LedgerWord | undefined
    if (status === 503) {
      try { ledger = ledgerWord(status, await resp.text(), resp.headers()['retry-after']) } catch { /* the body is gone */ }
    }
    this.refused.push({ method: r.method(), path: pathOf(r.url()), status, ms: t0 ? Date.now() - t0 : null, route: this.routeNow(), bearer, by,
      ...(ledger ? { ledger } : {}) })
  }

  private onFailed(r: Request): void {
    if (!this.ours(r.url())) return
    const failure = r.failure()?.errorText || 'unknown'
    if (BENIGN_FAILURE.test(failure)) return
    // seq: how many calls of ours the page had started by then (a failure every ~1000 would point at a connection's
    // request limit, nginx's keepalive_requests)
    const row: NetRow = { method: r.method(), path: pathOf(r.url()), status: 0, ms: null, failure, at: Date.now(), route: this.routeNow(), seq: this.requests }
    if (failure === 'net::ERR_FAILED' && this.peer(r.url())) { this.peerCors.push({ ...row, route: this.routeNow() }); return }
    if (ENV_FAILURE.test(failure)) this.envDrops.push(row)
    else this.transport.push(row)
  }

  /** Chromium's own word on a transport row ("cancelled by the page", a block reason), '' when it said nothing more or
   *  its event was not seen (the two events are matched by path within 5 s). */
  cdpWord(row: NetRow): string {
    const hit = this.cdpFor(row)
    if (!hit) return ''
    return [hit.canceled ? 'cancelled by the page' : 'not cancelled by the page', hit.blocked ? `blocked: ${hit.blocked}` : ''].filter(Boolean).join(', ')
  }

  private cdpFor(row: NetRow): { canceled: boolean, blocked: string } | undefined {
    return this.cdpFailed.find((f) => f.path === row.path && row.at !== undefined && Math.abs(f.at - row.at) < 5000)
  }

  /** A GET of ours that Chromium failed with net::ERR_FAILED, not cancelled by the page and blocked by nothing: what a
   *  request held by the suite's own route interception becomes when its HTTP/2 stream is refused at the connection's
   *  request limit (nginx keepalive_requests, 1000). Without interception Chromium retries such a stream by itself, so a
   *  person never sees it: 2026-10-09, scratchpad h2probe (3,080 calls across three limits, 0 failures without a route,
   *  the call at the limit net::ERR_FAILED with one); the recovery sweep on V0587 lost 12 chunks of one page load in one
   *  millisecond at the connection's 8,000th request, every one answered 200 by nginx. Counted and listed, never judged;
   *  a row Chromium said nothing about stays judged. */
  interceptionDrop(row: NetRow): boolean {
    if (!this.droppedLikeTheLimit(row)) return false
    if (row.method === 'GET') return true
    // A call of another method in the same burst: the same call count (no call of ours began between them) as a GET the
    // rule counts. The refusal takes the streams in flight at once, whatever their method (V0590's deployed proof,
    // fes-20261010T143954Z-5c0d: POST /api/v1/public/directory/graphql beside three GETs, all at call 11,708 of /registries'
    // fresh load); judged alone it was the same event read two ways.
    return this.transport.some((t) => t !== row && t.method === 'GET' && t.seq !== undefined && t.seq === row.seq
      && this.droppedLikeTheLimit(t))
  }

  /** net::ERR_FAILED that Chromium says the page did not cancel and nothing blocked: the shape of a refused stream. */
  private droppedLikeTheLimit(row: NetRow): boolean {
    if (row.failure !== 'net::ERR_FAILED') return false
    const hit = this.cdpFor(row)
    return !!hit && !hit.canceled && !hit.blocked
  }

  /** The in-app route the page showed when a call came back (from the URL, no page round trip). */
  private routeNow(): string {
    try {
      const u = new URL(this.page?.url() || '')
      return (u.hash.replace(/^#/, '') || '/').split('?')[0]
    } catch { return '' }
  }

  /** A 503 that is the ledger gate's whole refusal on a call a lifecycle named with allowLedgerRefusal(). */
  private allowedLedger(row: NetRow, count = true): boolean {
    if (row.status !== 503 || row.ledger !== 'whole') return false
    const a = this.ledgerAllowances.find((x) => x.re.test(`${row.method} ${row.path}`))
    if (!a) return false
    if (count) a.hits += 1
    return true
  }

  /** How an unexpected refusal reads in a verdict: a 503 that carried the ledger gate's code word says how it fell short. */
  private refusedWords(r: NetRow): string {
    return r.ledger === 'no-retry-after' ? "; the ledger gate's code word without a Retry-After on the wire"
      : r.ledger === 'whole' ? "; the ledger gate's refusal, on a call no lifecycle named" : ''
  }

  /** Whether an allowance covers a refused row: its call and status, its route if it names one, and for one that covers
   *  each call once, only the first row of that call it would cover. */
  private covers(a: Allowance, r: NetRow): boolean {
    const fits = (x: NetRow) => a.re.test(`${x.method} ${x.path}`) && (a.statuses === null || a.statuses.includes(x.status))
      && (!a.route || a.route.test(x.route || ''))
    if (!fits(r)) return false
    return !a.oncePerCall || this.refused.find((x) => x.method === r.method && x.path === r.path && fits(x)) === r
  }

  private allowed(row: NetRow): boolean {
    for (const a of this.allowances) {
      if (this.covers(a, row)) {
        a.hits += 1
        return true
      }
    }
    return false
  }

  /** What went wrong that nobody said would. Computed once, at the end of a test. */
  /** Where the capture stands now: what came after it belongs to whatever the lifecycle did since. */
  checkpoint(): Checkpoint {
    return { refused: this.refused.length, transport: this.transport.length, pageErrors: this.pageErrors.length,
      consoleErrors: this.consoleErrors.length, admin: this.adminAsked.length, warnings: this.consoleWarnings.length }
  }

  /** Everything unexpected since a checkpoint (allowances applied), for a per-page row in a sweep. */
  since(cp: Checkpoint): string[] {
    const out: string[] = []
    for (const r of this.refused.slice(cp.refused)) {
      const allowed = (r.status < 500 && this.allowances.some((a) => this.covers(a, r))) || this.allowedLedger(r, false)
      if (!allowed) out.push(`${r.method} ${r.path} answered ${r.status}${r.bearer ? ' (with a bearer' : ' (no bearer'}${r.by ? `, asked by ${r.by}` : ''}${this.refusedWords(r)})`)
    }
    for (const t of this.transport.slice(cp.transport)) {
      if (!this.interceptionDrop(t)) out.push(`${t.method} ${t.path} failed in transport (${t.failure})`)
    }
    for (const e of this.pageErrors.slice(cp.pageErrors)) out.push(`uncaught ${e.text}`)
    // The console's echo of a read the interception dropped: verdict() absorbs one echo per drop of its own path, and so does this
    // (2026-12-20, V0687's console proof: 25 ballot reads on /senate?tab=federation were dropped at the connection's request limit and
    // their 25 echoes were judged here). An echo beyond the drops since the checkpoint stays judged.
    const echoes = new Map<string, number>()
    for (const t of this.transport.slice(cp.transport)) if (this.interceptionDrop(t)) echoes.set(t.path, (echoes.get(t.path) || 0) + 1)
    for (const c of this.consoleErrors.slice(cp.consoleErrors)) {
      if (this.consoleAllowances.some((a) => a.re.test(c.text))) continue
      if (this.absorbsEcho(c, echoes)) continue
      out.push(`console error: ${c.text}${c.route ? ` on ${c.route}` : ''}`)
    }
    return out
  }

  /** Chromium's own line for a read the interception dropped ("Failed to load resource: net::ERR_FAILED", located at that read): one per
   *  drop of the same path. Spends one of the path's echoes and says whether this line was covered by one. */
  private absorbsEcho(c: MsgRow, echoes: Map<string, number>): boolean {
    if (!/^Failed to load resource: net::ERR_FAILED$/.test(c.text) || (echoes.get(c.where) || 0) <= 0) return false
    echoes.set(c.where, (echoes.get(c.where) || 0) - 1)
    return true
  }

  /**
   * The admin routes a page asked since a checkpoint, minus the open list (V0674 74-AC; for a visitor's or a member's page, never the admin's): a request of
   * ours that left the browser to /api/v1/admin/..., and each line of the client guard's refusal ("[admin guard] not sent"), which is the same ask caught before
   * it left. `hits` says how often each open entry was used.
   */
  adminSince(cp: Checkpoint, open: OpenAdminCall[]): { problems: string[]; hits: number[] } {
    const sent = this.adminAsked.slice(cp.admin).map((a) => ({ ...a, by: this.initiators.get(`${a.method} ${a.path}`) }))
    const guard: AdminAsk[] = []
    for (const w of this.consoleWarnings.slice(cp.warnings)) {
      const a = guardAsk(w.text, w.route || '')
      if (a) guard.push(a)
    }
    return judgeAdminAsks([...sent, ...guard], open)
  }

  /** Read-only views for the suite's own controls. */
  seenRefusal(re: RegExp, status: number): boolean {
    return this.refused.some((r) => r.status === status && re.test(`${r.method} ${r.path}`))
  }
  seenConsoleError(re: RegExp): boolean {
    return this.consoleErrors.some((c) => re.test(c.text))
  }

  verdict(): {
    unexpected: string[]
    allowedRefusals: number
    unusedAllowances: string[]
    warnings: string[]
    summary: Record<string, unknown>
  } {
    const unexpected: string[] = []
    let allowedRefusals = 0
    for (const r of this.refused) {
      if ((r.status < 500 && this.allowed(r)) || this.allowedLedger(r)) { allowedRefusals += 1; continue }
      unexpected.push(`${r.method} ${r.path} answered ${r.status}${r.route ? ` (on ${r.route}` : ' ('}${r.bearer ? ', with a bearer' : ', no bearer'}${r.by ? `, asked by ${r.by}` : ''}${this.refusedWords(r)})`)
    }
    const interception: NetRow[] = []
    for (const t of this.transport) {
      if (this.interceptionDrop(t)) { interception.push(t); continue }
      const w = this.cdpWord(t)
      unexpected.push(`${t.method} ${t.path} failed in transport (${t.failure}${w ? `; ${w}` : ''})${t.route ? ` on ${t.route}` : ''}`)
    }
    for (const e of this.pageErrors) unexpected.push(`uncaught ${e.text} on ${e.route || e.where || 'the page'}`)
    // The console's echo of a read the interception dropped (above): Chromium logs "Failed to load resource: net::ERR_FAILED"
    // with that read as its location, the same event, counted once as interception and never as the page's error. Each drop
    // absorbs one echo of its own path, so an echo beyond them is still judged (2026-10-17: the V0619 proof's
    // loading_sweep_member, three polls dropped at the connection's request limit, every one answered 200 by nginx).
    const echoes = new Map<string, number>()
    for (const t of interception) echoes.set(t.path, (echoes.get(t.path) || 0) + 1)
    // ... and the page's OWN log of that failure: the read came back as a network error, so the view may log it
    // ("[Federation] Failed to fetch proposals: AxiosError: Network Error", the V0620 proof's loading_sweep_member on
    // /senate, 2026-10-17). Its text names no URL, so it is tied to a drop by place and time: a network-failure line,
    // on the route a drop happened on, from 1 s before it (the two events reach the test in either order) to 15 s after.
    // Listed in the summary (interception_app_logs), never judged; any other console error, or one with no drop beside
    // it, stays judged. Chromium's own line ("Failed to load resource") is the echo rule's alone: it names its URL, so it
    // is matched by path, one per drop, and a second one for the same drop stays judged.
    const NET_FAILURE = /Network Error|Failed to fetch|net::ERR_FAILED|ERR_NETWORK/
    const besideADrop = (c: MsgRow) => c.at !== undefined && interception.some((t) => t.route !== undefined
      && t.route === c.route && t.at !== undefined && c.at! - t.at >= -1000 && c.at! - t.at <= 15_000)
    const appLogs: string[] = []
    for (const c of this.consoleErrors) {
      const a = this.consoleAllowances.find((x) => x.re.test(c.text))
      if (a) { a.hits += 1; continue }
      if (this.absorbsEcho(c, echoes)) continue
      if (!/^Failed to load resource:/.test(c.text) && NET_FAILURE.test(c.text) && besideADrop(c)) {
        appLogs.push(`${c.text.slice(0, 160)}${c.route ? ` on ${c.route}` : ''}`)
        continue
      }
      unexpected.push(`console error: ${c.text}${c.where ? ` (${c.where})` : ''}${c.route ? ` on ${c.route}` : ''}`)
    }
    const unusedAllowances = [
      ...this.allowances.filter((a) => a.hits === 0 && !a.standing).map((a) => `${a.re} (${a.reason})`),
      ...this.ledgerAllowances.filter((a) => a.hits === 0).map((a) => `ledger refusal ${a.re} (${a.reason})`),
      ...this.consoleAllowances.filter((a) => a.hits === 0).map((a) => `console ${a.re} (${a.reason})`),
    ]
    return {
      unexpected,
      allowedRefusals,
      unusedAllowances,
      warnings: this.consoleWarnings.slice(0, 40).map((w) => `${w.text}${w.where ? ` (${w.where})` : ''}`),
      summary: {
        requests: this.requests,
        refused: this.refused.length,
        allowed_refusals: allowedRefusals,
        transport_failures: this.transport.length - interception.length,
        interception_drops: interception.length,
        interception_dropped: interception.map((t) => `${t.method} ${t.path}${t.route ? ` on ${t.route}` : ''}`).slice(0, 40),
        interception_app_logs: appLogs.slice(0, 20),
        env_drops: this.envDrops.length,
        peer_cors_refused: this.peerCors.length,
        console_errors: this.consoleErrors.length,
        console_warnings: this.consoleWarnings.length,
        page_errors: this.pageErrors.length,
      },
    }
  }
}
