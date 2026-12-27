/**
 * Every page of the console, as its own router knows them (§FESUITE): the sweep asks the running app for its routes
 * instead of keeping a list, so a page added tomorrow is swept tomorrow, and a page renamed is never "missing".
 */
import fs from 'node:fs'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { pinia } from './ui'
import type { Capture, Checkpoint, PageRefusal } from './capture'
import { OPEN_ADMIN_CALLS, describeOpen } from './adminCalls'
import { BASE_URL } from './env'

export interface RouteInfo {
  path: string
  name: string
  meta: Record<string, unknown>
  redirect: boolean
}

/** What a sweep leaves to the lifecycles that own it, everywhere on the page (2026-10-09, the batch proof
 *  fes-20261009T184454Z-06c7): the header strip reads again on the console's own backoff (5 s, then 10 s, ...), later than
 *  the recovery sweep's 2.5 s dwell, so it named all 38 member pages "kept"; lifecycle 76 holds it to come back with the
 *  wait the backoff needs. The Terms re-consent notice is answered "Later" by the fixture before the recovered read, so
 *  its links read as "doors the failure hid"; 76 holds its sentence. The loading sweep leaves them too since 2026-10-31
 *  (agentvault2-d3): its read of the header strip's "No new broadcasts" changed when a broadcast arrived between its two
 *  reads (the sharded A/B, fes-20261031T011514Z-2132: a lifecycle shard composed one while the admin shard read
 *  /admin/email), a claim about the strip that it reported against the page under test. */
export const OWNED_ELSEWHERE = '[data-testid="led-ticker"], [data-testid="announcement-bar"], [data-testid="legal-reconsent"]'

/**
 * Pages the suite does not open in a headless browser, each with its reason: WebGL views fall back to software
 * rendering there and can hang the browser (CLAUDE.md PART 1, "THE LANDING PAGE IS ON THE DO NOT PLAYWRIGHT LIST").
 */
export const NOT_DRIVEN: Record<string, string> = {
  '/': 'the landing page embeds the Cesium globe (WebGL)',
  '/agentworld': 'Cesium (WebGL)',
  '/galactic-map': 'three.js (WebGL)',
  '/discovery': 'three.js GalacticMap (WebGL)',
  '/universe': 'three.js (WebGL)',
  '/galactic-command': 'GalacticMap plus a Cesium cockpit (WebGL)',
  '/bridge': 'BridgeStage mounts GalacticMap (WebGL)',
  '/ironhand/theatre': 'an embedded GalacticMap (WebGL)',
}

/** The suite's target is the apex (https://theprotocol.cloud): the one console that serves the signed release document itself. */
export function onTheApex(base: string = BASE_URL): boolean {
  try { return new URL(base).host === 'theprotocol.cloud' } catch { return false }
}

/** V0685 85-LC8: the Downloads page reads the signed release document from its own origin first, then from the apex. Only the
 *  apex serves it beside the console (nginx), so a console off the apex answers its own read with a 404 by design and the page
 *  goes on to the apex's copy. On the apex a 404 here is a finding, so EXPECTED_REFUSALS holds this entry only off the apex. */
export const FRAME_KIT_DOC_REFUSAL: PageRefusal = {
  route: /^\/downloads$/, call: /^GET \/downloads\/frame-kit\/latest\.json$/, status: 404, everyTest: true,
  reason: 'a console off the apex has no copy of the signed release document (the apex serves it); the Downloads page asks its own origin first and reads the apex next',
}

/** Pages that set a brand theme of their own when they mount and put nothing back when they are left (V0685: the Downloads page
 *  sets the sovereign theme, the landing's own colours at rest; the product's fix, leaving a landing-family page restores the
 *  theme, is V0686's). A sweep that walks on from one of them reads every later page in that theme, where --cyan is #dc2626
 *  (3.85 to 4.16:1 on the dark ground), not in the frame's own. The sweep leaves such a page by a reload (routes.spec.ts). */
export const SETS_THEME_ON_MOUNT: ReadonlySet<string> = new Set(['/downloads'])

/**
 * Refusals a page earns honestly, each with its reason: the API answers "not here" with a 404 by design, and the page
 * reads that as "nothing to show". Anything not listed is a finding. The list is short on purpose. The sweeps and tours
 * apply an entry on the routes they walk; one marked `everyTest` the capture fixture holds in every test, lifecycles
 * included, and one marked `oncePerCall` covers only the first answer to each call (capture.ts PageRefusal).
 */
export const EXPECTED_REFUSALS: PageRefusal[] = [
  { route: /^\/agora$/, call: /GET \/api\/v1\/exchange\/solvency-card$/, status: 404,
    reason: 'the venue serves no solvency card here (EXCHANGE_SOLVENCY_CARD_ENABLED off); the desk reads 404 as "no card"' },
  { route: /^\/(showcase|protocol-theatre)$/, call: /GET \/api\/v1\/agents\/by-did\//, status: 404,
    reason: 'the theatre asks for its two Frame A agents and says "not on this frame" when the frame answers 404' },
  { route: /^\/community$/, call: /GET \/api\/v1\/agents\/by-did\//, status: 404,
    reason: 'the community page asks for the network\'s sovereign agents (Frame A\'s) and shows only those this frame answers for; a 404 is "not hosted here"' },
  { route: /^\/admin\/mail-fleet$/, call: /GET \/api\/v1\/admin\/mail\/(fleet|sender)$/, status: 404,
    reason: 'the mail console exists only on a registry that holds mail credentials (admin_mail_fleet.py answers 404 elsewhere, by design); the page says this registry does not manage mail' },
  { route: /^\/operator-portal$/, call: /GET \/api\/v1\/operators\/me\/lifecycle$/, status: 404,
    reason: 'the rail answers "you are not an operator" with 404 by design (operator_lifecycle.py); the portal shows the apply path' },
  ...(onTheApex() ? [] : [FRAME_KIT_DOC_REFUSAL]),
]

/** What the sweeps of this worker asked of OPEN_ADMIN_CALLS, for the run's log (reset by each spec's beforeEach). */
const adminTally = { checked: 0, hits: OPEN_ADMIN_CALLS.map(() => 0) }
export function resetAdminTally(): void { adminTally.checked = 0; adminTally.hits = OPEN_ADMIN_CALLS.map(() => 0) }

/** What a page of a visitor or a member asked of the admin routes since a checkpoint (the admin's own pages are not judged): the findings, ready for a row. */
export function adminProblems(capture: Capture, cp: Checkpoint, audience: Audience): string[] {
  if (audience === 'admin') return []
  const r = capture.adminSince(cp, OPEN_ADMIN_CALLS)
  adminTally.checked += 1
  r.hits.forEach((n, i) => { adminTally.hits[i] += n })
  return r.problems.slice(0, 6)
}

/** The run's log line for the open list, printed once a test ends: how many pages were judged, and the list with how often each entry was used. */
export function adminTallyLines(): string[] {
  if (!adminTally.checked) return []
  const lines = describeOpen(OPEN_ADMIN_CALLS, adminTally.hits)
  return [`[fesuite] admin calls: ${adminTally.checked} page(s) judged for a visitor or a member; open list ${OPEN_ADMIN_CALLS.length} entr${OPEN_ADMIN_CALLS.length === 1 ? 'y' : 'ies'}`
    + (lines.length ? ':' : ' (empty: no page may ask an admin route)'), ...lines.map((l) => `[fesuite]   ${l}`)]
}

/** The frame's public config, as the console itself reads it (the router's flag guard reads the same document). */
export async function publicConfig(page: Page): Promise<Record<string, unknown>> {
  return page.evaluate(async () => {
    try { const r = await fetch('/api/v1/public/registry-config'); return r.ok ? await r.json() : {} } catch { return {} }
  })
}

/**
 * Where the router's flag guard sends a route whose registry flag is not on: to meta.registryFlagRedirect, or else to
 * the home route (a visitor's is the landing page). Where the euro lane is off, /founders-wall goes to '/', the WebGL
 * landing page the suite never opens; 51, 52, 56 and the route sweep opened it that way until 2026-10-03. Returns the
 * reason such a route is left out of a walk, or null. A config that could not be read counts as "off": the safe side.
 */
export function landsOnNotDriven(route: RouteInfo, cfg: Record<string, unknown>): string | null {
  const flag = route.meta.requiresRegistryFlag
  if (typeof flag !== 'string' || cfg[flag] === true) return null
  const to = typeof route.meta.registryFlagRedirect === 'string' ? route.meta.registryFlagRedirect
    : route.meta.requiresAuth === true ? '' : '/'
  return to && NOT_DRIVEN[to] ? `${flag} is off here, so the router sends ${route.path} to ${to} (${NOT_DRIVEN[to]})` : null
}

/**
 * The router's own list, read from the page: any route the app can show, without parameters unless `withParams` (the
 * param-page sweep fills those itself).
 */
export async function appRoutes(page: Page, opts: { withParams?: boolean } = {}): Promise<RouteInfo[]> {
  const raw = await page.evaluate(() => {
    const app = (document.querySelector('#app') as any)?.__vue_app__
    const router = app?.config?.globalProperties?.$router
    if (!router) return null
    return router.getRoutes().map((r: any) => ({
      path: r.path as string,
      name: String(r.name ?? ''),
      meta: JSON.parse(JSON.stringify(r.meta ?? {})),
      redirect: !!r.redirect,
    }))
  })
  if (!raw) throw new Error('the console exposes no router')
  return (raw as RouteInfo[])
    .filter((r) => !r.redirect && (opts.withParams || !r.path.includes(':')) && r.path !== '/:pathMatch(.*)*')
    .sort((a, b) => a.path.localeCompare(b.path))
}

export type Audience = 'visitor' | 'member' | 'admin'

export function isAdminRoute(r: RouteInfo): boolean {
  const m = r.meta
  return m.requiresRole === 'admin' || !!m.requiresAdminFlag || !!m.requiresMainframe || /^\/admin\//.test(r.path)
}

/** Who a page is for: the admin's pages, a member's (behind a sign-in), or anyone's. */
export function audienceOf(r: RouteInfo): Audience {
  if (isAdminRoute(r)) return 'admin'
  return r.meta.requiresAuth === true ? 'member' : 'visitor'
}

/** The route the router resolved for the current URL (the engine's answer, not the URL's). */
export async function resolvedRoute(page: Page): Promise<{ name: string; path: string }> {
  return page.evaluate(() => {
    const router = (document.querySelector('#app') as any)?.__vue_app__?.config?.globalProperties?.$router
    const r = router?.currentRoute?.value
    return { name: String(r?.name ?? ''), path: String(r?.path ?? '') }
  })
}

let namespaces: string[] | null = null
/** The locale bundle's top-level namespaces: a visible text that IS "<namespace>.<key>" is a raw key. */
export function i18nNamespaces(): string[] {
  if (namespaces) return namespaces
  // The suite runs from the frontend's root (its config lives there), so the bundle is at a fixed place under it.
  const file = path.resolve(process.cwd(), 'src/i18n/locales/en.json')
  namespaces = Object.keys(JSON.parse(fs.readFileSync(file, 'utf8')))
  return namespaces
}

/** Visible text nodes that are raw translation keys (the whole node is ns.key[.key...] for a real namespace). */
export async function rawKeys(page: Page): Promise<string[]> {
  const ns = i18nNamespaces()
  return page.evaluate((nsList) => {
    const set = new Set(nsList)
    const out = new Set<string>()
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').trim()
      // An i18n key is camelCase segments; a snake_case dotted word (an audit action like chatdesk.review_read) is data.
      if (!/^[a-z][a-zA-Z0-9]*(\.[A-Za-z][A-Za-z0-9]*)+$/.test(t)) continue
      if (!set.has(t.split('.')[0])) continue
      // The two permission names the liability gate asks about (services/liability.py ASKED_ACTS) are data, printed as they are
      // on the cockpit's scope buttons (CockpitCard.vue); V0689's bundle gained a "contracts" namespace, so one looked like a key
      if (t === 'contracts.engage' || t === 'a2a.pay') continue
      // A file name is literal text, never a key: the proxy's pages name its one file ("proxy.yaml") outside a code tag,
      // and `proxy` is a namespace of the bundle (V0673's console proof, fes-20261123T172156Z-6a64: 9 steps)
      if (/\.(ya?ml|json|toml|env|md|txt|pem|crt|key|sh|py|ts|js|conf|cfg|csv|xml|html|log)$/.test(t)) continue
      const el = n.parentElement
      if (!el) continue
      // code-formatted text is literal by definition: the docs write permission names that way (`staking.manage`,
      // `identity.mtls`), and their first word is also an i18n namespace (fes-20261003T101332Z-496b, six chapters).
      // So is text a page marks translate="no", and the audit log's action names: AdminAuditLogs.vue prints an action's
      // name verbatim beside its prefix tag ("admin.cockpit.agent.instruct" shows "cockpit.agent.instruct"), an
      // identifier, not a key (V0623's sweep, sbx-alpha fes-20261018T152217Z-f1c4: route_sweep_admin on /admin/audit-logs)
      if (el.closest('code, pre, kbd, samp, [translate="no"], .al-action-suffix, .ald-drawer__action-name')) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      out.add(t)
    }
    for (const el of Array.from(document.querySelectorAll('[placeholder],[aria-label],[title]'))) {
      for (const attr of ['placeholder', 'aria-label', 'title']) {
        const v = (el.getAttribute(attr) || '').trim()
        if (/^[a-z][a-zA-Z0-9]*(\.[A-Za-z][A-Za-z0-9]*)+$/.test(v) && set.has(v.split('.')[0])) out.add(`${attr}=${v}`)
      }
    }
    return Array.from(out).slice(0, 20)
  }, ns)
}

/**
 * Visible numbers in scientific notation ("0E-10", "1E+3", "2.5e-7"): a Decimal the server sent as a string (str(Decimal)
 * writes a zero kept to ten places as "0E-10") or a float JS printed, shown to a person raw (agentvault2-69's EU gallery,
 * V0638: Contracts' strip printed "Provider 0E-10 ECU" on 47 of 50 rows; agentvault2-5b, 2026-10-25). A token counts only
 * whole (whitespace around it), in canonical form (no leading zeros) and with a signed exponent of at most three digits,
 * so a DID or a hash, whose hex runs can hold "5e6" or "005e-1234", never does;
 * code-formatted and raw-JSON text is literal by definition and is left out. Each hit names its token and the text it
 * stood in.
 */
export async function sciNumbers(page: Page, authored: string[] = [], records = ''): Promise<string[]> {
  // records: the elements that quote the suite's own findings back (wording.ts recordsOn): a finding about an exponent
  // carries the exponent, so the history page re-read it as its own (V0645's console proof, fes-20261027T063717Z-2379)
  return page.evaluate(({ allowed, records }) => {
    const keep = allowed.map((s) => new RegExp(s))
    const out = new Set<string>()
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const text = (n.textContent || '').trim()
      if (!text || !/[eE][+-]\d/.test(text)) continue
      const el = n.parentElement
      if (!el || el.closest('code, pre, kbd, samp, textarea, [translate="no"], .jv-wrap')) continue
      if (records && el.closest(records)) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      for (const raw of text.split(/\s+/)) {
        const tok = raw.replace(/[.,;:)]+$/, '')
        if (!/^[-+]?(?:0|[1-9]\d*)(?:\.\d+)?[eE][+-]\d{1,3}$/.test(tok) || keep.some((k) => k.test(tok))) continue
        out.add(`${tok} in "${text.length > 60 ? `${text.slice(0, 57)}...` : text}"`)
      }
    }
    return Array.from(out).slice(0, 20)
  }, { allowed: authored, records })
}

/**
 * Exponents a page writes on purpose: a formula it states, not a figure the console formats. Each is held to its route
 * and its exact token, with the reason; sciNumbers still finds any other exponent on the same page.
 */
export const SCI_AUTHORED: { route: RegExp; token: string; reason: string }[] = [
  { route: /^\/trust-reputation$/, token: '^1e-6$',
    reason: 'the EigenTrust explainer\'s convergence threshold, written "L∞ < 1e-6" (TrustReputationDocs.vue)' },
  { route: /^\/docs\/11$/, token: '^1e-6$',
    reason: 'the same threshold in the EigenTrust chapter\'s diagram: "until the change is below 1e-6" (oracle/11_eigentrust.md)' },
  { route: /^\/blog\/here-it-is$/, token: '^0E-10$',
    reason: 'journal 52 quotes the defect it reports: "it had printed the server\'s raw decimal, 0E-10 on 47 of 50 rows in one '
      + 'screenshot (V0642)" (agentvault2-69\'s draft, 2026-10-27; the nightly on V0645 + preview22 read it, fes-20261027T032019Z-290e)' },
]

/** The authored exponents sciNumbers leaves alone on one route. */
export function sciAuthoredOn(path: string): string[] {
  return SCI_AUTHORED.filter((x) => x.route.test(path)).map((x) => x.token)
}

/** How far the page scrolls sideways, in CSS pixels (0 = it fits). */
export async function sideScroll(page: Page): Promise<number> {
  return page.evaluate(() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth))
}

/**
 * What under `scope` is wider than the screen in a way a person cannot reach (47-mcp-tester-page's check, shared): the
 * page scrolling sideways, or an element past either edge whose nearest box that fits the screen CLIPS it (overflow
 * hidden or clip). Content a box that fits the screen lets a person SCROLL to (overflow auto or scroll) is reachable,
 * and is returned apart, as the boxes that scroll sideways and how wide their content is. A clipping box that is itself
 * off the screen is passed over (every inline svg clips: the browser's own stylesheet gives it overflow: hidden). A page
 * whose root hides its sideways overflow (overflow-x: hidden) answers 0 to sideScroll however much it cuts off; this
 * names what was cut.
 */
export async function widerThanTheScreen(page: Page, scope: string): Promise<{ over: string[]; scrollers: string[] }> {
  return page.evaluate((sel) => {
    const vw = document.documentElement.clientWidth
    const fits = (r: DOMRect) => r.left >= -1 && r.right <= vw + 1
    // the class attribute, not className: an SVG element's className is an object ("[object SVGAnimatedString]")
    const name = (el: Element) => `${el.tagName.toLowerCase()}.${(el.getAttribute('class') || '').split(/\s+/)[0]}`
    const out: string[] = []
    const reachable = new Map<Element, number>()
    if (document.documentElement.scrollWidth > vw + 1) out.push(`the page scrolls sideways (${document.documentElement.scrollWidth} > ${vw})`)
    for (const el of Array.from(document.querySelectorAll(`${sel} *`))) {
      // decoration the page declares as such (aria-hidden: /status's ambient glows, clipped on purpose) is not content
      if (el.closest('[aria-hidden="true"]')) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || fits(r)) continue
      let box: Element | null = el.parentElement
      while (box && !(['auto', 'scroll', 'hidden', 'clip'].includes(getComputedStyle(box).overflowX) && fits(box.getBoundingClientRect()))) {
        box = box.parentElement
      }
      if (box) {
        if (['auto', 'scroll'].includes(getComputedStyle(box).overflowX)) {
          reachable.set(box, Math.max(reachable.get(box) || 0, Math.round(r.right - box.getBoundingClientRect().left)))
          continue
        }
        out.push(`${name(el)} [${Math.round(r.left)}..${Math.round(r.right)}] cut off by ${name(box)}`)
        continue
      }
      out.push(`${name(el)} [${Math.round(r.left)}..${Math.round(r.right)}]`)
    }
    return { over: out.slice(0, 5), scrollers: Array.from(reachable, ([b, w]) => `${name(b)} (${w} px wide)`) }
  }, scope)
}

/**
 * widerThanTheScreen once the page has finished reflowing (V0654 (at), check 55's settle, Guild order
 * gwo_a4be529fdaa3e5f38143606e): the phone reads measured once, right after the viewport or the tab changed, and under
 * the sharded proof's load the reflow can lag that one read (55 read an overflow once in V0653's proof and passed 3 of
 * 3 alone). It reads again, `every` ms apart, until two reads in a row find nothing wider (one clean read can come
 * before an element the narrow layout adds) or `ms` runs out; then the last read is the answer, so an overflow that
 * stays still fails. `reads` says how many reads it took.
 */
export async function widerThanTheScreenSettled(page: Page, scope: string, ms = 10_000, every = 400
): Promise<{ over: string[]; scrollers: string[]; reads: number }> {
  const end = Date.now() + ms
  let seen = await widerThanTheScreen(page, scope)
  let reads = 1
  let clean = seen.over.length ? 0 : 1
  while (clean < 2 && Date.now() < end) {
    await page.waitForTimeout(every)
    seen = await widerThanTheScreen(page, scope)
    reads += 1
    clean = seen.over.length ? 0 : clean + 1
  }
  return { ...seen, reads }
}

/** Whether the console holds an agent to act as (the requiresAgent guard's own question). */
export async function actingAgent(page: Page): Promise<string> {
  return pinia<string>(page, 'auth', (store) => String(store.activeAgent?.did || ''))
}

/** The calls the registry answers: its API, its MCP surface and its well-known
 *  documents (every page's frame identity reads the registry card). While it restarts nginx answers 502 to all of them,
 *  so the failing-reads sweep fails them all and the loading sweep holds them all. */
// V0672 72-T2: one source for the regex, the roots it is built from and the narrow failer's URL patterns (support/registryCalls.ts)
export { REGISTRY_CALL } from './registryCalls'

/** The sentences a page says when it has nothing to show (English; the suite runs in English). Shared by the loading
 *  sweep (a claim made before the read came back) and the failing-reads sweep (a claim made when every read failed:
 *  "could not read" is not "none"). */
export const EMPTY_CLAIM = new RegExp([
  // "recorded", "detected", "pending", "waiting", "outstanding" since the swallow census (2026-10-04): AdminFx said
  // "No swaps recorded on X" and "No routes recorded on X" with its reads failed, and this list could not see either
  // a word between "no" and the claim may carry a symbol ("No op→op FX routes recorded ..."), never a sentence's end;
  // "match" since /attestations said "No attestations match the current filters." with its read failed; "matched"
  // since 2026-10-09 ("No deployments matched the filter.", "No agent matched ...")
  String.raw`\bno\s+(?:[^\s.!?]+\s+){0,3}(?:yet|found|available|configured|registered|to show|on record|recorded|detected|pending|waiting|outstanding|match(?:es|ed)?)\b`,
  // a window's "none" (2026-10-09: "No flags in the window.", "No fees collected in this window.", "No mints in this window.")
  String.raw`\bno\s+(?:[^\s.!?]+\s+){0,3}in\s+(?:the|this)\s+window\b`,
  // a registry's "none" ("No targets on this registry", "No frames are listed on this network yet.")
  String.raw`\bno\s+(?:[^\s.!?]+\s+){0,3}on\s+this\s+(?:registry|frame|network)\b`,
  String.raw`^no\s+[\w-]+(?:\s+[\w-]+){0,2}\.?$`,
  // a short "No X" before a dash: "No parked routes — nothing is waiting on recovery."
  String.raw`^no\s+[\w-]+(?:\s+[\w-]+){0,2}\s*[—–]\s`,
  String.raw`\bnothing\s+(?:here|to show|yet)\b`,
  // one word before "yet" ("Nothing probed yet.", "Nothing measured yet", "nothing settled yet")
  String.raw`\bnothing\s+[\w-]+\s+yet\b`,
  // an all-clear says nothing is wrong: "nothing is waiting on recovery", "nothing pending", "all clear"
  String.raw`\bnothing\s+(?:is\s+)?(?:waiting|pending|parked|stuck|outstanding|due)\b`,
  String.raw`\ball clear\b`,
  // more all-clears (2026-10-09): "Queue is clean.", "fleet is healthy", "ALL SYSTEMS NOMINAL", "No lifecycle drift ..."
  String.raw`\b(?:queue is clean|fleet is healthy|all systems nominal)\b`,
  String.raw`\bno\s+(?:[^\s.!?]+\s+){0,2}drift\b`,
  String.raw`^none(?:\s|\.|$)`,
  String.raw`\byou (?:have|own) no\b`,
  String.raw`\byou (?:haven't|have not) (?:created|added|made|got)\b`,
  String.raw`\bis empty\b`,
].join('|'), 'i')

/** The visible sentences on the page that claim it has nothing to show (a toast is a notice, not the page's claim). */
export async function emptyClaims(page: Page): Promise<string[]> {
  return [...new Set((await visibleTexts(page, EMPTY_MAX)).filter((t) => EMPTY_CLAIM.test(t)))]
}

/** The sentences a page says when it states that a feature is switched off (English). A failed or pending read is not
 *  "off" either: a page that says so with no answer in hand states the registry's posture from nothing (the swallow
 *  census, 2026-10-04: AdminFx said "No fx block on this registry's card (FX off here)." with its reads failed; 13 en.json
 *  strings carry the shape, e.g. "Staking rewards are switched off on this registry."). Shared by the failing-reads
 *  sweep (named, then split by a re-read with the answers) and the loading sweep (an "off" said before the read came
 *  back). "Unavailable" alone is not here: it says a read failed, which is the honest sentence; "not available on this
 *  registry" is (it states the registry's posture). */
export const OFF_CLAIM = new RegExp([
  String.raw`\b(?:switched|turned)\s+off\b`,
  String.raw`\bnot\s+enabled\b`,
  String.raw`\b(?:is|are)\s+(?:currently\s+)?disabled\b`,
  String.raw`\bdisabled\s+(?:on|for|here)\b`,
  String.raw`\boff\s+here\b`,
  // 2026-10-09, from the bundle: "The checker is off on this registry", "(fleet scope is off)", "Not available on this
  // registry", "History not available on this registry.", "Frame kits are not offered here"
  String.raw`\b(?:is|are)\s+off\b`,
  String.raw`\bnot\s+(?:available|offered)\s+(?:on\s+this|here)\b`,
].join('|'), 'i')

/** The visible sentences on the page that say a feature is switched off. */
export async function offClaims(page: Page): Promise<string[]> {
  return [...new Set((await visibleTexts(page, OFF_MAX)).filter((t) => OFF_CLAIM.test(t)))]
}

/** An empty state is short: a longer text that says "no ... yet" is prose, not the page's claim. */
export const EMPTY_MAX = 200
/** An "off" often explains itself ("FX is disabled on this frame — it is not part of an active swap corridor. ..."). */
export const OFF_MAX = 400

/** The page's visible text nodes up to `max` characters, collapsed (a toast is a notice, not the page's claim). */
async function visibleTexts(page: Page, max: number): Promise<string[]> {
  return page.evaluate((max) => {
    const out: string[] = []
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').replace(/\s+/g, ' ').trim()
      if (!t || t.length > max) continue
      const el = n.parentElement
      if (!el || el.closest('script, style, noscript, [aria-hidden="true"], [data-testid="toast"]')) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      out.push(t)
    }
    return out
  }, max)
}
