/**
 * Public wording follows the switches (§FESUITE, for the BaFin letter; agentvault2-81's CHECK (a) list and
 * agentvault2-5b's rules, 2026-10-02): every public page a visitor reaches without a session, read headless in English
 * and in German, holds its text to the word list the frame's own switches call for (/public/registry-config). Rewards
 * off: no APY, yield, reward rate, earning, investment, dividend, share price or veToken (and the German forms).
 * Distributions off: no distribution of rewards, fees or profits. The euro lane off: no euro price, purchase or backer
 * tier, and no euro amount but the one allowlisted licence line. Always: no AVT, JDAY, BVT, utility token, Frame A/B/C
 * or three mainframes.
 *
 * A listed word may stay only in a sentence that negates or disclaims it, allowlisted EXACTLY by page and sentence (5b's
 * rule); every other hit fails, and /token-economy takes no allowlist at all. The legal pages and the whitepaper are
 * checked like any other: text describing rewards as running is a hit to fix, not an exemption. The docs and the operator
 * docs are walked chapter by chapter with their own next control, and the compliance documents are read from the
 * compliance index's own links, so the console decides the set (agentvault2-81, 2026-10-03: the operator chapters and
 * the compliance documents had never been read). An agent's own card (Discovery's grid)
 * is its owner's words, not the console's, and is read apart. Every hit goes to public-wording-<host>.json in the run's
 * record with its phrase and its sentence, for 5b. Read only, as a visitor; the landing page is not driven (WebGL;
 * 81's check reads its served chunks).
 */
import fs from 'node:fs'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { BASE_URL, FRAME_LABEL, ensureOutDir } from '../support/env'
import { currentRoute, openRoute, settle } from '../support/ui'
import { routeLocalBuild, seedReturningVisitor } from '../support/target'
import { EXPECTED_REFUSALS, NOT_DRIVEN, appRoutes, landsOnNotDriven } from '../support/pages'
import { entryMatcher, unitSlotControls } from '../support/allowlistMatch'
import { passReconsentWhenever } from '../support/accounts'

type Tier = 'rewards' | 'distributions' | 'euro' | 'always'
interface Rule { id: string; tier: Tier; re: RegExp }
const W = (alts: string) => new RegExp(`\\b(?:${alts})\\b`, 'gi')

/** 81's list (CHECK (a)), case-insensitive and word-bounded unless marked; "returns" and "shares" only in money phrases. */
const RULES: Rule[] = [
  // (a) staking_rewards_enabled false
  { tier: 'rewards', id: 'apy', re: W('APY|APR') },
  { tier: 'rewards', id: 'yield', re: W('yields?') },
  { tier: 'rewards', id: 'reward-flow', re: W('rewards?\\s(?:distribute|daily|rate)') },
  { tier: 'rewards', id: 'staking-rewards', re: W('staking\\srewards?') },
  { tier: 'rewards', id: 'reward-rate', re: W('reward\\srate') },
  { tier: 'rewards', id: 'earn', re: W('earn\\s(?:AVT|units|tokens?|rewards|interest|yield)|earn\\sthrough|earn\\sadditional') },
  { tier: 'rewards', id: 'interest-rate', re: W('interest\\srate') },
  { tier: 'rewards', id: 'passive-income', re: W('passive\\sincome') },
  { tier: 'rewards', id: 'profit-share', re: W('profit\\sshare') },
  { tier: 'rewards', id: 'invest', re: W('invest(?:s|ed|ing|ment|or)?') },
  { tier: 'rewards', id: 'ipo', re: W('IPO') },
  { tier: 'rewards', id: 'dividend', re: W('dividends?') },
  { tier: 'rewards', id: 'vetoken', re: W('veToken') },
  // 5b's own list names these two; 81's had left them out
  { tier: 'rewards', id: 'bank-stock', re: W('banks?|banking|stocks?') },
  { tier: 'rewards', id: 'returns', re: /\breturns?\son\b|\d+\s?%\s?returns?\b|\bannual\sreturns?\b/gi },
  { tier: 'rewards', id: 'shares', re: W('share\\sprice|shareholders?|org\\sshares|buy\\sshares') },
  { tier: 'rewards', id: 'de-money', re: W('Rendite|Zins(?:en)?|Dividenden?|Belohnung(?:en)?|Aktien?|Börsengang|Erträge?') },
  { tier: 'rewards', id: 'de-verdienen-investieren', re: /\b(?:verdien|investier)\w*/gi },
  // (b) agora_distributions_enabled false
  { tier: 'distributions', id: 'distribution', re: W('distributions?\\sof\\s(?:rewards|fees|profits?)|dividend') },
  { tier: 'distributions', id: 'de-ausschuettung', re: /\bAusschüttung\w*/gi },
  // (c) fiat_onramp_enabled false
  { tier: 'euro', id: 'euro-near-money', re: /\b(?:buy|purchase|price|per month)\b[^.\n]{0,40}\beuros?\b|\beuros?\b[^.\n]{0,40}\b(?:buy|purchase|price|per month)\b/gi },
  { tier: 'euro', id: 'euro-amount', re: /€\s?\d[\d.,]*|\b\d[\d.,]*\s?(?:€|EUR\b)/g },
  { tier: 'euro', id: 'backer', re: W('become\\sa\\sbacker|backer\\stier') },
  // (d) always; case-sensitive, so "frame a" in a sentence and a lower-case word never read as the names
  { tier: 'always', id: 'legacy-unit', re: /\b(?:AVT|JDAY|BVT)\b/g },
  { tier: 'always', id: 'utility-token', re: W('utility\\stoken') },
  // 5b (2026-10-02): "token grant", and "tokens" meaning units; a credential stays allowed (auth, access, bearer, API, ...)
  { tier: 'always', id: 'tokens-as-units', re: /\btoken\s+grants?\b|(?<!\b(?:auth|authentication|access|bearer|refresh|api|jwt|capability|payment|bootstrap|session|csrf|pull|push|device|agent|developer|verification|reset|invite|invitation|signed|spiffe|oauth|id|one-time|join|att_|apt_)[\s-])\btokens\b/gi },
  { tier: 'always', id: 'legacy-frames', re: /\bFrame [ABC]\b|\bthree mainframes\b/g },
]

/**
 * The only text a listed word may stay in lives in e2e/suite/public-wording-allowlist.json: one page (or '*') and one EXACT
 * sentence or line per entry, with who decided and why, entries only on agentvault2-5b's or his written word. A hit is
 * allowed when its whole sentence or its whole line is an entry. /token-economy takes none at all (5b's rule 3), save
 * an entry that names itself the exception (`exception_to_no_allowlist`: 5b, 2026-10-03, for the letter's own sentence);
 * /pricing and /monetize take no entry of their own (5b, 2026-10-02: V0553 fixes them) but keep the '*' lines.
 * One exception to "exact" (agentvault2-17, §BAFIN, 2026-10-04): an entry may hold ONE `{unit}` slot that takes a unit
 * code (2-6 capitals) and nothing else, for the sentences that name the frame's own unit (support/allowlistMatch.ts);
 * a slot entry that accepts a lowercase word or a longer phrase in the slot refuses the run.
 */
interface Allowed { page: string; text: string; by: string; why?: string; exception_to_no_allowlist?: boolean }
const MATCH = new WeakMap<Allowed, (s: string) => boolean>()
function loadAllowlist(): Allowed[] {
  // a missing or broken file fails the run loudly: an allowlist that read empty would quietly change what passes
  const d = JSON.parse(fs.readFileSync(path.resolve(process.cwd(), 'e2e/suite/public-wording-allowlist.json'), 'utf8'))
  if (!Array.isArray(d?.entries)) throw new Error('public-wording-allowlist.json holds no entries list')
  const entries = d.entries as Allowed[]
  for (const e of entries) {
    // a `{unit}` slot must refuse its controls, or the run does not start (agentvault2-17's condition 2)
    const wrong = unitSlotControls(e.text)
    if (wrong.length) throw new Error(`allowlist entry on ${e.page} gets its unit-slot controls wrong: ${wrong.join('; ')}`)
    MATCH.set(e, entryMatcher(e.text))
  }
  return entries
}
const NO_ALLOWLIST = new Set(['/token-economy', '/units-and-fees'])   // V0643 moves the page to /units-and-fees
const NO_OWN_ENTRIES = new Set(['/token-economy', '/units-and-fees', '/pricing', '/monetize'])
/** 5b's code names (2026-10-02): on /docs/*, a hit that is part of a dotted or slashed identifier (exchange.ipo,
 *  /staking/apy-tiers, /ipo/buy, a route list's /dividends) names an API, not a promise; reported apart as such. */
/** The documentation pages, where 5b's code names apply: the docs chapters, the protocol pages, the *-docs pages and
 *  their chapters (/operator-docs/05 is the operator docs' own chapter, walked since 81's coverage widening of
 *  2026-10-03; the rule's `-docs$` had kept them out, so /a2a-payment/my-tokens and exchange.ipo read as prose there:
 *  agentvault2-45, 2026-10-11, fes-20261011T032003Z-17e0). */
const isDocPage = (page: string) => page.startsWith('/docs/') || page === '/a2a-protocol' || /-docs(?:\/|$)/.test(page)
/** Pages whose subject is a credential called a token: there, plural "tokens" is that credential (5b: payment tokens
 *  stay allowed); "token grant" still counts. /a2a-protocol is the A2A payment token (apt_). */
const TOKENS_ARE_CREDENTIALS = new Set(['/a2a-protocol'])
function codeName(page: string, line: string, at: number, phrase: string): boolean {
  if (!isDocPage(page)) return false
  // the whitespace-delimited word the hit sits in, its surrounding punctuation dropped: an identifier carries . / or _
  let a = at
  let b = at + phrase.length
  while (a > 0 && !/\s/.test(line[a - 1])) a--
  while (b < line.length && !/\s/.test(line[b])) b++
  const word = line.slice(a, b).replace(/^[("'`[{]+/, '').replace(/[,;:!?)\]}"'`]+$/, '').replace(/\.+$/, '')
  return word !== phrase && /[./_]/.test(word)
}

/** agentvault2-81's page set, a FLOOR: the run adds every route the console's own router serves a visitor */
const PUBLIC = ['/token-economy', '/units-and-fees', '/pricing', '/monetize', '/trust-reputation', '/governance-docs', '/getting-started', '/whitepaper',
  '/explore', '/status', '/services', '/blueprints', '/operator-docs', '/operator/request-frame', '/frame-commander']
const LEGAL = ['terms', 'privacy', 'cookies', 'disclaimer', 'dpa', 'license', 'sla', 'evaluation', 'operators', 'imprint', 'security',
  'dsa', 'changes'].map((s) => `/legal/${s}`)
/** Text on a page that is not the console's own: an agent's card is its owner's words. */
const NOT_OURS: Record<string, string> = { '/explore': '.disc-agent-card, [data-testid="disc-tr-drawer"]' }

interface Hit { page: string; lang: string; rule: string; tier: Tier; phrase: string; sentence: string; sentence_full?: string; allowed: boolean; allowed_as?: string }
const norm = (s: string) => s.replace(/\s+/g, ' ').trim()

/** Every listed word on one page's text, with the sentence it sits in (per line: a line is a block of the page). */
function scan(page: string, lang: string, text: string, tiers: Set<Tier>, seen: Set<string>, allow: Allowed[]): Hit[] {
  const hits: Hit[] = []
  for (const raw of text.split(/\n+/)) {
    const line = norm(raw)
    if (!line) continue
    const bounds: Array<[number, number, string]> = []
    let from = 0
    for (const s of line.split(/(?<=[.!?])\s+/)) {
      const at = line.indexOf(s, from)
      bounds.push([at, at + s.length, s])
      from = at + s.length
    }
    for (const rule of RULES) {
      if (!tiers.has(rule.tier)) continue
      for (const m of line.matchAll(rule.re)) {
        if (rule.id === 'tokens-as-units' && TOKENS_ARE_CREDENTIALS.has(page) && !/^token\s+grants?$/i.test(m[0])) continue
        const at = m.index ?? 0
        const found = bounds.find(([a, b]) => a <= at && at < b)
        const sentence = found ? found[2] : line
        const key = `${m[0].toLowerCase()}|${sentence}`
        if (seen.has(key)) continue
        seen.add(key)
        const fits = (a: Allowed) => (a.page === '*' || (a.page === page && !NO_OWN_ENTRIES.has(page)))
          && ((m) => m(sentence) || m(line))(MATCH.get(a) ?? entryMatcher(a.text))
        const entry = NO_ALLOWLIST.has(page) ? allow.find((a) => a.exception_to_no_allowlist === true && fits(a)) : allow.find(fits)
        const allowedAs = entry ? `allowlist (${entry.by})` : codeName(page, line, at, m[0]) ? 'code name (agentvault2-5b, 2026-10-02)' : undefined
        // the report shows 400 characters; an allowlist entry must be the WHOLE sentence, so a longer one is kept whole
        // beside it (a 759-character privacy sentence was nearly allowlisted from its cut copy, 2026-10-03)
        hits.push({ page, lang, rule: rule.id, tier: rule.tier, phrase: m[0], sentence: sentence.slice(0, 400),
          ...(sentence.length > 400 ? { sentence_full: sentence } : {}), allowed: !!allowedAs,
          ...(allowedAs ? { allowed_as: allowedAs } : {}) })
      }
    }
  }
  return hits
}

async function pageText(p: Page, exclude = ''): Promise<string> {
  return p.evaluate((ex) => {
    let t = document.body.innerText || ''
    if (ex) for (const el of Array.from(document.querySelectorAll(ex))) { const s = (el as HTMLElement).innerText; if (s) t = t.replace(s, '\n') }
    return t
  }, exclude)
}

const fmt = (h: Hit) => `${h.page} [${h.rule}] "${h.phrase}" in: ${h.sentence.slice(0, 140)}`

test('public_wording_follows_the_switches', async ({ page, browser, steps, api, capture }) => {
  test.setTimeout(15 * 60_000)
  const allow = loadAllowlist()
  const cfg = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const tiers = new Set<Tier>(['always'])
  if (cfg.staking_rewards_enabled === false) tiers.add('rewards')
  if (cfg.agora_distributions_enabled === false) tiers.add('distributions')
  if (cfg.fiat_onramp_enabled === false) tiers.add('euro')
  // one entry per page, phrase and sentence: an untranslated page (the docs) says the same thing in both passes
  const reported = new Map<string, Hit>()
  const record = (h: Hit) => {
    const k = `${h.page}|${h.phrase.toLowerCase()}|${h.sentence}`
    const was = reported.get(k)
    if (!was) reported.set(k, { ...h })
    else if (!was.lang.split('+').includes(h.lang)) was.lang += `+${h.lang}`
  }
  const notPublic: string[] = []

  const german = await browser.newContext({ locale: 'de-DE', timezoneId: 'UTC', serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  await routeLocalBuild(german)
  await seedReturningVisitor(german)
  await german.addInitScript(() => { try { localStorage.setItem('locale', 'de') } catch { /* storage blocked: the browser's locale decides */ } })
  const de = await german.newPage()
  await passReconsentWhenever(de)
  capture.attach(de)

  try {
    // every page a visitor reaches: the console's own router (not a list that a new page can miss), with 81's floor;
    // the WebGL views stay undriven, and a route a guard sends elsewhere is NOT MEASURED where it lands
    await openRoute(page, '/pricing')
    const visitorRoutes = (await appRoutes(page))
      .filter((r) => r.meta.requiresAuth !== true && !r.meta.requiresRole && !r.meta.requiresAdminFlag && !r.meta.requiresMainframe)
    // a route whose registry flag is off here can redirect into the WebGL landing page: left out, with its reason
    const into = new Map(visitorRoutes.map((r) => [r.path, landsOnNotDriven(r, cfg)] as const))
    for (const [p, why] of into) if (why) steps.notMeasured(`wording${p}`, 'ui:public', `not opened headless: ${why}`)
    const fromRouter = visitorRoutes
      .map((r) => r.path)
      .filter((path) => !/^\/(admin|legal|docs)(\/|$)/.test(path) && !NOT_DRIVEN[path] && !into.get(path))
    const pages = [...new Set([...PUBLIC, ...fromRouter])].filter((path) => !into.get(path)).sort()
    // the refusals a public page earns by design, as the route sweep allows them
    for (const e of EXPECTED_REFUSALS.filter((x) => pages.some((r) => x.route.test(r)))) capture.allow(e.call, e.status, e.reason)
    for (const [lang, p] of [['en', page], ['de', de]] as Array<[string, Page]>) {
      // the console must have rendered the language this pass is about, or the pass measured the other one
      await openRoute(p, '/pricing')
      const rendered = await p.evaluate(() => document.documentElement.lang || '')
      if (!rendered.startsWith(lang)) {
        steps.notMeasured(`wording-${lang}`, 'ui:public', `the console rendered "${rendered}", not ${lang}: nothing of this pass would be about ${lang}`)
        continue
      }
      for (const route of [...pages, ...LEGAL]) {
        let text: string | null = null
        let landed = ''
        let err: unknown = null
        try {
          landed = await openRoute(p, route)
          await settle(p)
          if (landed.split('?')[0] === route) text = await pageText(p, NOT_OURS[route] || '')
        } catch (e) { err = e }
        if (!err && text === null) {
          // a path that lands on another checked page is that page under another name (81: the backer and /buy-avt paths
          // redirect to /pricing where the euro lane is off): its words are counted once, where it lands
          const target = landed.split('?')[0]
          const checkedThere = pages.includes(target) || LEGAL.includes(target)
          notPublic.push(`${route} (a visitor lands on ${landed})`)
          steps.notMeasured(`wording-${lang}${route}`, 'ui:public', checkedThere
            ? `redirects to ${target}, which is checked as itself`
            : `not a public page here: a visitor lands on ${landed}`)
          continue
        }
        await steps.check(`wording-${lang}${route}`, 'ui:public', async () => {
          if (err) throw err
          const hits = scan(route, lang, text!, tiers, new Set(), allow)
          hits.forEach(record)
          const bad = hits.filter((h) => !h.allowed)
          expect(bad.map(fmt), `${bad.length} listed word(s) outside an allowlisted sentence`).toEqual([])
          return `${hits.length} listed word(s)${hits.length ? `, all in allowlisted sentences` : ''}`
        })
      }
      // the docs, chapter by chapter, with their own next control (the console decides the set)
      await steps.check(`wording-${lang}/docs`, 'ui:public', async () => {
        const landed = await openRoute(p, '/docs/00')
        expect(landed, 'the docs are public').toMatch(/^\/docs/)
        const chapters: string[] = []
        const hits: Hit[] = []
        const docSeen = new Set<string>()
        const undrawn: string[] = []
        for (let i = 0; i < 80; i++) {
          await settle(p)
          const chapter = (await currentRoute(p)).replace(/^\/docs\/?/, '') || '00'
          // a chapter's mermaid diagrams are drawn after the page settles (composables/docs/useMermaidRenderer.ts marks
          // each data-processed), and their labels are text a visitor reads: read once every one is drawn, bounded. Read
          // too early, /docs/07's sequence diagram gave seven findings on one image and none on the next from the same
          // file (V0553 and V0556 against V0554 and V0555, 2026-10-03)
          const drawn = await p.waitForFunction(() => Array.from(document.querySelectorAll('.orc-mermaid'))
            .every((n) => n.getAttribute('data-processed') === 'true'), undefined, { timeout: 20_000 }).then(() => true, () => false)
          if (!drawn) undrawn.push(chapter)
          chapters.push(chapter)
          hits.push(...scan(`/docs/${chapter}`, lang, await pageText(p), tiers, docSeen, allow))
          const next = p.locator('button.orc-chapter-next')
          if (!(await next.count())) break
          await next.first().click()
          await expect.poll(async () => (await currentRoute(p)).replace(/^\/docs\/?/, ''), { timeout: 15_000 }).not.toBe(chapter)
        }
        hits.forEach(record)
        if (undrawn.length) {
          steps.notMeasured(`wording-${lang}/docs-diagrams`, 'ui:public',
            `the diagrams of ${undrawn.length} chapter(s) were not drawn within 20 s, so their labels were not read: ${undrawn.join(', ')}`)
        }
        const bad = hits.filter((h) => !h.allowed)
        expect(bad.map(fmt), `${bad.length} listed word(s) in ${chapters.length} chapters, outside an allowlisted sentence`).toEqual([])
        return `${chapters.length} chapters, ${hits.length} listed word(s)${hits.length ? ', all allowlisted' : ''}`
          + (undrawn.length ? `; diagrams not drawn in ${undrawn.join(', ')}` : '; every diagram drawn before its chapter was read')
      })
      // the operator docs' chapters, walked with their own next control as /docs is (agentvault2-81's coverage gap,
      // 2026-10-03: 51 read /operator-docs and never one of its chapters). The index is read above as a page of its own.
      await steps.check(`wording-${lang}/operator-docs-chapters`, 'ui:public', async () => {
        const landed = await openRoute(p, '/operator-docs')
        expect(landed, 'the operator docs are public').toMatch(/^\/operator-docs/)
        const chapters: string[] = []
        const hits: Hit[] = []
        const seen = new Set<string>()
        const undrawn: string[] = []
        for (let i = 0; i < 60; i++) {
          await settle(p)
          const here = await currentRoute(p)
          const drawn = await p.waitForFunction(() => Array.from(document.querySelectorAll('.opd-mermaid'))
            .every((n) => n.getAttribute('data-processed') === 'true'), undefined, { timeout: 20_000 }).then(() => true, () => false)
          if (here !== '/operator-docs') {
            if (!drawn) undrawn.push(here)
            chapters.push(here)
            hits.push(...scan(here, lang, await pageText(p), tiers, seen, allow))
          }
          const next = p.locator('button.opd-chapter-next')
          if (!(await next.count())) break
          await next.first().click()
          await expect.poll(() => currentRoute(p), { timeout: 15_000 }).not.toBe(here)
        }
        hits.forEach(record)
        if (undrawn.length) {
          steps.notMeasured(`wording-${lang}/operator-docs-diagrams`, 'ui:public',
            `the diagrams of ${undrawn.length} chapter(s) were not drawn within 20 s, so their labels were not read: ${undrawn.join(', ')}`)
        }
        expect(chapters.length, 'the operator docs walk past their index').toBeGreaterThan(0)
        const bad = hits.filter((h) => !h.allowed)
        expect(bad.map(fmt), `${bad.length} listed word(s) in ${chapters.length} operator chapters, outside an allowlisted sentence`).toEqual([])
        return `${chapters.length} operator chapters, ${hits.length} listed word(s)${hits.length ? ', all allowlisted' : ''}`
      })
      // the compliance documents the compliance index links to (81's coverage gap: 51 read /compliance, never a document)
      await steps.check(`wording-${lang}/compliance-docs`, 'ui:public', async () => {
        await openRoute(p, '/compliance')
        const hashes = await p.evaluate(() => Array.from(document.querySelectorAll('a[href]'))
          .map((a) => { try { return new URL((a as HTMLAnchorElement).href, location.href).hash } catch { return '' } }))
        const docs = [...new Set(hashes.map((h) => h.replace(/^#/, '').split('?')[0]).filter((x) => /^\/compliance\/doc\/[^/?#]+$/.test(x)))]
        expect(docs.length, 'the compliance index links its documents').toBeGreaterThan(0)
        const hits: Hit[] = []
        const read: string[] = []
        for (const d of docs) {
          const at = await openRoute(p, d)
          if (at.split('?')[0] !== d) continue
          read.push(d)
          hits.push(...scan(d, lang, await pageText(p), tiers, new Set(), allow))
        }
        hits.forEach(record)
        expect(read.length, 'compliance documents read').toBeGreaterThan(0)
        const bad = hits.filter((h) => !h.allowed)
        expect(bad.map(fmt), `${bad.length} listed word(s) in ${read.length} compliance documents, outside an allowlisted sentence`).toEqual([])
        return `${read.length} compliance documents, ${hits.length} listed word(s)${hits.length ? ', all allowlisted' : ''}`
      })
    }
  } finally {
    const report = [...reported.values()]
    const out = path.join(ensureOutDir(), `public-wording-${new URL(BASE_URL).hostname}.json`)
    fs.writeFileSync(out, JSON.stringify({
      target: BASE_URL, frame: FRAME_LABEL, at: new Date().toISOString(),
      switches: { staking_rewards_enabled: cfg.staking_rewards_enabled, agora_distributions_enabled: cfg.agora_distributions_enabled,
        fiat_onramp_enabled: cfg.fiat_onramp_enabled },
      tiers: [...tiers], allowlist: allow, not_public: notPublic,
      failing: report.filter((h) => !h.allowed).length, allowlisted: report.filter((h) => h.allowed).length, hits: report,
    }, null, 2) + '\n')
    // "off on the production frames" is the phrasing of 81's rewording (V0567): offered as a candidate too (2026-10-04)
    const off = /switched off|abgeschaltet|ausgeschaltet|only where a (?:reward )?programm?e? runs|\b(?:is|are) off\b|\boff on the (?:production|public) frames\b/i
    const negates = /\b(?:not|never|no|nothing|nobody|neither|nor|nicht|kein\w*|nie|niemals|nichts)\b/i
    const bySentence = new Map<string, Hit[]>()
    for (const h of report) {
      if (h.allowed || !/^\/(docs\/|operator-docs\/|whitepaper$|compliance$|compliance\/doc\/|legal\/)/.test(h.page)) continue
      const k = `${h.page}|${h.sentence}`
      bySentence.set(k, [...(bySentence.get(k) || []), h])
    }
    const candidates = [...bySentence.values()]
      .filter((hs) => hs.every((h) => h.tier !== 'always'))
      .map((hs) => ({ hs, kind: hs[0].page.startsWith('/legal/') ? (negates.test(hs[0].sentence) ? 'negation' : '')
        : (off.test(hs[0].sentence) ? 'switched-off' : '') }))
      .filter((c) => c.kind)
      .map(({ hs, kind }) => ({ kind, page: hs[0].page, lang: hs[0].lang, text: hs[0].sentence, words: [...new Set(hs.map((h) => h.phrase))],
        rules: [...new Set(hs.map((h) => h.rule))] }))
    fs.writeFileSync(path.join(ensureOutDir(), `public-wording-candidates-${new URL(BASE_URL).hostname}.json`), JSON.stringify({
      note: 'For agentvault2-5b\'s one-pass approval. switched-off: a docs, whitepaper or /compliance sentence whose only listed '
        + 'words are reward, distribution or euro-lane terms and that says the thing is switched off. negation: a legal-page '
        + 'sentence with no legacy-name hit that negates or disclaims (not, never, no, nothing ...). Not allowlisted until '
        + 'approved; approved entries go to e2e/suite/public-wording-allowlist.json as they stand here.',
      target: BASE_URL, at: new Date().toISOString(), count: candidates.length, candidates,
    }, null, 2) + '\n')
    await german.close().catch(() => {})
  }
  steps.assertChecks()
})
