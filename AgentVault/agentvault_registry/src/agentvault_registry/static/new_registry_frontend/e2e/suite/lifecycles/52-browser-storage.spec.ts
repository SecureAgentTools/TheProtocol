/**
 * What a browser keeps from this site, held to the Cookie and Browser Storage Policy (§FESUITE; §COOKIES: the census the
 * policy was rewritten from, sessionlogs2026/FINDINGS_2026-10-02_COOKIES.md, suggestion B). The policy states facts a
 * page can lose without anyone noticing: one font or tag from another company makes "nothing on our pages loads from
 * another company's servers" false, one new key makes its list incomplete. This lifecycle measures them the way that
 * census did, in a browser new to the site, first as a visitor and then signed in:
 *   - no cookies: none in the browser, no Set-Cookie on any answer (cookie NAMES only, never a value)
 *   - nothing from another company: every host the pages reach (requests and websockets) is the site's own (§ 2)
 *   - every entry the site writes (local and session storage, IndexedDB, Cache Storage) is one the policy names, in the
 *     storage it names (e2e/suite/browser-storage-inventory.json maps each to its section; § 1)
 *   - the service worker keeps the site's own files and never the registry's answers (§ 1.7)
 *   - signed in without Remember me, the tokens stay in session storage (§ 1.1); signing out removes the sign-in, the
 *     account details, the list of notifications and the assistant's Anthropic key (§ 1.1, § 5)
 * It runs twice: on the desktop console, and at a phone's width and touch, where the member lives in Pocket (the
 * biometric lock, hiding amounts, Pocket's settings: keys the desktop never writes) and signs out from More.
 * The service worker is part of what the policy describes, so it runs here (the suite blocks it everywhere else). A
 * local build (FESUITE_DIST) is served by routes a worker goes around, so with one the worker stays blocked and its leg
 * is NOT MEASURED. The WebGL views stay undriven (support/pages.ts NOT_DRIVEN): the landing page and the globe are
 * outside what this measures. Key names and hosts are recorded; no stored value is ever read out.
 */
import fs from 'node:fs'
import path from 'node:path'
import { devices, type Browser, type Page } from '@playwright/test'
import { test, expect, type Api } from '../support/fixtures'
import { BASE_URL, DIST_DIR, ensureOutDir } from '../support/env'
import { routeLocalBuild } from '../support/target'
import { passReconsentWhenever, registerDeveloper, type Developer } from '../support/accounts'
import { pathOf, type Capture } from '../support/capture'
import { EXPECTED_REFUSALS, NOT_DRIVEN, appRoutes, landsOnNotDriven, publicConfig } from '../support/pages'
import { currentRoute, openRoute, settle, signedIn } from '../support/ui'
import type { Steps } from '../support/steps'

type Store = 'local' | 'session' | 'indexeddb' | 'cache'
interface Entry { key?: string; prefix?: string; storage: Store[]; section: string; what: string }
interface Kept { store: Store; name: string }
type Leg = 'visitor' | 'member'
type Device = 'desktop' | 'phone'

const STORE_WORDS: Record<Store, string> = { local: 'local storage', session: 'session storage', indexeddb: 'IndexedDB', cache: 'Cache Storage' }

/** The public pages every run reads at least (the census's own two, the sign-in doors, the policy itself, the docs). */
const FLOOR = ['/explore', '/status', '/pricing', '/login', '/register', '/legal/cookies', '/legal/privacy', '/docs/00']
/** A member's everyday pages, where the router serves them: the desktop console's, and Pocket's on a phone. */
const MEMBER_PAGES: Record<Device, string[]> = {
  desktop: ['/my-agents', '/settings', '/notifications', '/support'],
  phone: ['/pocket/home', '/pocket/agents', '/pocket/earn', '/pocket/activity', '/pocket/notifications', '/pocket/assistant', '/pocket/needs-you', '/pocket/menu', '/pocket/settings', '/pocket/customize'],
}
/** What signing out must remove (§ 1.1 "Signing out removes all of it", § 5 "Until you sign out"), in either storage. */
const SIGN_OUT_REMOVES = ['sovereign_auth_token', 'sovereign_refresh_token', 'sovereign_user', 'user', 'tp_hub_sessions',
  'theprotocol:notifications:history', 'tp_byok']
const SIGN_OUT_REMOVES_PREFIX = ['gcc_refresh:']

function loadInventory(): Entry[] {
  // a missing inventory fails loudly: an empty one would call every entry undeclared, a skipped one none
  const file = path.resolve(process.cwd(), 'e2e/suite/browser-storage-inventory.json')
  const d = JSON.parse(fs.readFileSync(file, 'utf8'))
  if (!Array.isArray(d.entries) || d.entries.length === 0) throw new Error('browser-storage-inventory.json holds no entries')
  return d.entries as Entry[]
}

/** Each entry the browser holds, against the inventory: named (with its section), or a finding that says what is wrong. */
function judge(kept: Kept[], inventory: Entry[]): { named: Array<Kept & { section: string }>; findings: string[] } {
  const named: Array<Kept & { section: string }> = []
  const findings: string[] = []
  for (const k of kept) {
    const e = inventory.find((x) => (x.key !== undefined && x.key === k.name) || (x.prefix !== undefined && k.name.startsWith(x.prefix)))
    if (!e) { findings.push(`${STORE_WORDS[k.store]} "${k.name}" is in no section of the policy`); continue }
    if (!e.storage.includes(k.store)) {
      findings.push(`"${k.name}" is in ${STORE_WORDS[k.store]}; § ${e.section} names ${e.storage.map((s) => STORE_WORDS[s]).join(' or ')}`)
      continue
    }
    named.push({ ...k, section: e.section })
  }
  return { named, findings }
}

function summary(named: Array<Kept & { section: string }>): string {
  const by = new Map<Store, string[]>()
  for (const n of named) by.set(n.store, [...(by.get(n.store) || []), `§ ${n.section}`])
  const parts = [...by].map(([s, secs]) => `${STORE_WORDS[s]} ${secs.length} (${[...new Set(secs)].sort().join(', ')})`)
  return `${named.length} entries, each named by the policy: ${parts.join('; ') || 'none'}`
}

/** Every entry the site keeps in this browser, by name only (no value is read). */
async function census(page: Page): Promise<Kept[]> {
  return page.evaluate(async () => {
    const out: Array<{ store: string; name: string }> = []
    try { for (let i = 0; i < localStorage.length; i++) out.push({ store: 'local', name: String(localStorage.key(i)) }) } catch { /* blocked */ }
    try { for (let i = 0; i < sessionStorage.length; i++) out.push({ store: 'session', name: String(sessionStorage.key(i)) }) } catch { /* blocked */ }
    try { for (const d of await indexedDB.databases()) if (d.name) out.push({ store: 'indexeddb', name: d.name }) } catch { /* blocked */ }
    try { if ('caches' in self) for (const n of await caches.keys()) out.push({ store: 'cache', name: n }) } catch { /* blocked */ }
    return out
  }) as Promise<Kept[]>
}

/** Which of the sign-in entries are present, as "<storage> <key>" (presence only). */
async function signInEntries(page: Page): Promise<string[]> {
  return page.evaluate(([keys, prefixes]) => {
    const out: string[] = []
    for (const [store, s] of [['local', localStorage], ['session', sessionStorage]] as Array<[string, Storage]>) {
      for (let i = 0; i < s.length; i++) {
        const k = String(s.key(i))
        if (keys.includes(k) || prefixes.some((p) => k.startsWith(p))) out.push(`${store} ${k}`)
      }
    }
    return out.sort()
  }, [SIGN_OUT_REMOVES, SIGN_OUT_REMOVES_PREFIX] as const)
}

/**
 * The site's own hosts: the console's host and every host under the same registrable name (its last two labels, so
 * sandbox-a.example.org and docs.example.org are one site). An address or a single-label name is only itself. A target
 * under a two-label public suffix (example.co.uk) would need the public suffix list; this network has none.
 */
/**
 * The first-visit banner and a tour that started, answered as a person answers them (01- and 44-onboarding's way): the
 * tour first, since its dim covers the banner's close; a press the dim takes is tried again on the next round.
 */
async function clearFirstVisit(page: Page): Promise<string> {
  const skip = page.locator('.gt-skip')
  const beta = page.locator('[data-testid="beta-dismiss"]')
  const seen: string[] = []
  for (let i = 0; i < 4; i++) {
    await settle(page)
    if (await skip.first().isVisible().catch(() => false)) {
      await skip.first().click({ timeout: 5_000 })
      seen.push('tour skipped')
    } else if (await beta.first().isVisible().catch(() => false)) {
      if (await beta.first().click({ timeout: 3_000 }).then(() => true, () => false)) seen.push('beta banner dismissed')
    } else break
  }
  return seen.length ? seen.join(', ') : 'neither the banner nor a tour stood in the way'
}

function siteOf(hostname: string): string {
  const h = hostname.toLowerCase()
  if (/^[\d.]+$/.test(h) || h.includes(':') || h.startsWith('[') || !h.includes('.')) return h
  return h.split('.').slice(-2).join('.')
}

interface Fx { browser: Browser; steps: Steps; api: Api; capture: Capture }

async function storageCensus({ browser, steps, api, capture }: Fx, device: Device): Promise<void> {
  const inventory = loadInventory()
  const allowWorker = !DIST_DIR
  const ourSite = siteOf(new URL(BASE_URL).hostname)
  const origin = new URL(BASE_URL).origin

  const shape = device === 'phone' ? { ...devices['Pixel 7'] } : { viewport: { width: 1440, height: 900 } }
  const ctx = await browser.newContext({
    ...shape, locale: 'en-US', timezoneId: 'UTC',
    serviceWorkers: allowWorker ? 'allow' : 'block',
  })
  // no seeds: a first visit, as the policy describes it
  await routeLocalBuild(ctx)

  let leg: Leg = 'visitor'
  const hosts: Record<Leg, Map<string, { n: number; first: string }>> = { visitor: new Map(), member: new Map() }
  const setCookie: Record<Leg, string[]> = { visitor: [], member: [] }
  const answers: Record<Leg, number> = { visitor: 0, member: 0 }
  const headerReads: Promise<unknown>[] = []
  const note = (raw: string, kind: string) => {
    let u: URL
    try { u = new URL(raw) } catch { return }
    if (!/^(https?|wss?):$/.test(u.protocol)) return // data: and blob: never leave the browser
    const cur = hosts[leg].get(u.hostname) || { n: 0, first: `${kind} ${u.origin}${u.pathname}`.slice(0, 140) }
    cur.n += 1
    hosts[leg].set(u.hostname, cur)
  }
  ctx.on('request', (r) => note(r.url(), r.resourceType()))
  ctx.on('response', (r) => {
    const at = leg
    answers[at] += 1
    headerReads.push(r.headerValue('set-cookie').then((v) => {
      if (v) setCookie[at].push(`${pathOf(r.url())} sets ${v.split('\n').map((c) => c.split('=')[0].trim()).join(', ')}`)
    }).catch(() => { /* the answer went with its page */ }))
  })

  const page = await ctx.newPage()
  page.on('websocket', (ws) => note(ws.url(), 'websocket'))
  await passReconsentWhenever(page)
  capture.attach(page)

  const report: Record<string, unknown> = { target: origin, site: ourSite, device, worker: allowWorker ? 'allowed' : 'blocked (local build)' }
  const cookiesCheck = async (l: Leg) => {
    await Promise.allSettled(headerReads)
    const jar = (await ctx.cookies()).map((c) => `${c.name} (${c.domain})`)
    report[`${l}_cookies`] = { jar, set_cookie: setCookie[l], answers: answers[l] }
    expect(jar, 'cookies in the browser (the policy: "This site sets no cookies")').toEqual([])
    expect(setCookie[l], 'answers that set a cookie').toEqual([])
    return `0 cookies in the browser; none of ${answers[l]} answers carried Set-Cookie`
  }
  const hostsCheck = async (l: Leg) => {
    const all = [...hosts[l]]
    report[`${l}_hosts`] = Object.fromEntries(all.map(([h, v]) => [h, v.n]))
    const theirs = all.filter(([h]) => siteOf(h) !== ourSite).map(([h, v]) => `${h}: ${v.n} (first ${v.first})`)
    expect(theirs, `hosts outside ${ourSite} (§ 2: nothing on our pages loads from another company's servers)`).toEqual([])
    const n = all.reduce((a, [, v]) => a + v.n, 0)
    return `${n} requests and websockets, all to ${all.map(([h]) => h).sort().join(', ')}`
  }
  const storageCheck = async (label: string) => {
    const { named, findings } = judge(await census(page), inventory)
    report[`${label}_storage`] = { named: named.map((n) => `${n.store} ${n.name} (§ ${n.section})`), findings }
    expect(findings, 'entries the policy does not name, or not where it says').toEqual([])
    return summary(named)
  }

  try {
    let pages: string[] = []
    await steps.run('visitor-reads-the-public-pages', 'ui:public', async () => {
      await openRoute(page, '/legal/cookies')
      // what this lifecycle holds the site to must still be what the site says
      await expect(page.getByText(/This site sets no cookies/).first()).toBeVisible()
      const cfg = await publicConfig(page)
      const visitorRoutes = (await appRoutes(page))
        .filter((r) => r.meta.requiresAuth !== true && !r.meta.requiresRole && !r.meta.requiresAdminFlag && !r.meta.requiresMainframe)
      // a route whose registry flag is off here can redirect into the WebGL landing page: left out, with its reason
      const into = new Map(visitorRoutes.map((r) => [r.path, landsOnNotDriven(r, cfg)] as const))
      const fromRouter = visitorRoutes.map((r) => r.path)
        .filter((p) => !/^\/(admin|legal|docs)(\/|$)/.test(p) && !NOT_DRIVEN[p] && !into.get(p))
      pages = [...new Set([...FLOOR, ...fromRouter])].filter((p) => !into.get(p)).sort()
      report.left_out = [...into].filter(([, why]) => why).map(([p, why]) => `${p}: ${why}`)
      // the refusals a public page earns by design (the theatre asks for Frame A's agents), as the route sweep allows them
      for (const e of EXPECTED_REFUSALS.filter((x) => pages.some((r) => x.route.test(r)))) capture.allow(e.call, e.status, e.reason)
      const missed: string[] = []
      for (const route of pages) {
        try { await openRoute(page, route) } catch (e) { missed.push(`${route} (${String(e).split('\n')[0].slice(0, 60)})`) }
      }
      // the registry's own API documentation (§ 2: "the scripts of the API documentation come from this site itself")
      const docs: string[] = []
      for (const [doc, mark] of [['/docs', '.swagger-ui .info'], ['/redoc', '.api-content, [role="navigation"]']]) {
        await page.goto(`${BASE_URL}${doc}`, { waitUntil: 'domcontentloaded' })
        const shown = await page.locator(mark).first().waitFor({ state: 'visible', timeout: 20_000 }).then(() => true, () => false)
        await settle(page)
        docs.push(`${doc} ${shown ? 'rendered' : 'did NOT render'}`)
      }
      report.visitor_pages = { pages, missed, docs }
      expect(missed, 'public pages that did not open').toEqual([])
      return `${pages.length} console pages and the API documentation (${docs.join(', ')}), as a first-time visitor`
    })

    await steps.check('visitor-no-cookies', 'ui:public', () => cookiesCheck('visitor'))
    await steps.check('visitor-nothing-from-another-company', 'ui:public', () => hostsCheck('visitor'))
    await steps.check('visitor-storage-named-by-the-policy', 'ui:public', () => storageCheck('visitor'))

    if (!allowWorker) {
      steps.notMeasured('service-worker-keeps-the-sites-files-only', 'ui:public',
        'a local build (FESUITE_DIST) is served by routes a service worker goes around, so the worker stayed blocked')
    } else {
      // looked for from a console page, among every registration of the origin: the visit ended on /redoc, which the
      // worker's scope need not cover (navigator.serviceWorker.ready never settles outside it)
      await openRoute(page, '/status')
      const script = await page.evaluate(async () => {
        const sw = navigator.serviceWorker
        if (!sw) return ''
        const t0 = Date.now()
        while (Date.now() - t0 < 20_000) {
          const active = (await sw.getRegistrations()).map((r) => r.active?.scriptURL || '').find(Boolean)
          if (active) return active
          await new Promise((resolve) => setTimeout(resolve, 500))
        }
        return ''
      }).catch(() => '')
      if (!script) {
        steps.notMeasured('service-worker-keeps-the-sites-files-only', 'ui:public',
          'no service worker was active after the visit, so there were no copies to look at (the policy\'s § 1.7 says the first visit installs one)')
      } else {
        await steps.check('service-worker-keeps-the-sites-files-only', 'ui:public', async () => {
          // a page the worker controls fetches the console through it: a reload fills its copies
          await page.reload({ waitUntil: 'domcontentloaded' })
          await settle(page)
          const copies = await page.evaluate(async () => {
            const out: Array<{ cache: string; url: string }> = []
            for (const name of await caches.keys()) {
              const c = await caches.open(name)
              for (const req of await c.keys()) out.push({ cache: name, url: req.url })
            }
            return out
          })
          const notOurs = copies.filter((c) => {
            const u = new URL(c.url)
            const query = [...u.searchParams.keys()].filter((k) => k !== '__WB_REVISION__')
            return u.origin !== origin || /^\/(api\/|mcp|auth\/|\.well-known\/)/.test(u.pathname) || query.length > 0
          }).map((c) => `${c.cache}: ${pathOf(c.url)}${new URL(c.url).search ? ' (with a query)' : ''}`)
          const byCache: Record<string, number> = {}
          for (const c of copies) byCache[c.cache] = (byCache[c.cache] || 0) + 1
          report.worker_copies = { script: pathOf(script), by_cache: byCache, not_ours: notOurs }
          expect(notOurs, 'copies that are not the site\'s own files (§ 1.7: it never keeps the registry\'s answers)').toEqual([])
          expect(copies.length, 'the worker kept no copy at all, so nothing here measured § 1.7').toBeGreaterThan(0)
          return `${pathOf(script)} keeps ${copies.length} copies (${Object.entries(byCache).map(([k, v]) => `${k} ${v}`).join(', ')}), all the site's own files`
        })
      }
    }

    // ── signed in: a member of this frame, created for the run, signing in through the page without Remember me ──
    leg = 'member'
    let created = null as Developer | null
    await steps.run('setup-member', 'ui:developer', async () => {
      created = await registerDeveloper(api, 'storage')
      return created.name
    })
    if (!created) throw new Error('the member was not created')
    const member: Developer = created

    await steps.run('sign-in-without-remember-me', 'ui:developer', async () => {
      await openRoute(page, '/login')
      await expect(page.locator('form .nc-checkbox-input').first(), 'the "Maintain session" box starts unticked').not.toBeChecked()
      await page.locator('input[autocomplete="username"]').fill(member.email)
      await page.locator('input[autocomplete="current-password"]').fill(member.password)
      await page.locator('form button[type="submit"]').click()
      await page.waitForFunction(() => !/^#\/login/.test(location.hash), undefined, { timeout: 30_000 })
      await settle(page)
      expect(await signedIn(page)).toBe(true)
      return `landed on ${await currentRoute(page)}`
    })

    await steps.run('first-visit-banner-and-tour', 'ui:developer', async () => clearFirstVisit(page))

    await steps.check('tokens-kept-for-the-tab', 'ui:developer', async () => {
      const where = await page.evaluate(() => {
        const at = (k: string) => [localStorage.getItem(k) !== null ? 'local' : '', sessionStorage.getItem(k) !== null ? 'session' : ''].filter(Boolean)
        return { access: at('sovereign_auth_token'), refresh: at('sovereign_refresh_token'), remember: localStorage.getItem('rememberMe') !== null }
      })
      report.member_tokens = where
      expect(where.access, 'the access token (§ 1.1: session storage, for the current tab)').toEqual(['session'])
      expect(where.refresh, 'the renewing token without Remember me (§ 1.1: local storage only with Remember me)').not.toContain('local')
      expect(where.remember, 'a Remember me entry for a sign-in without it').toBe(false)
      return `access token in session storage; renewing token in ${where.refresh.join(' and ') || 'neither (none issued)'}`
    })

    await steps.run('member-uses-the-console', 'ui:developer', async () => {
      const served = new Set((await appRoutes(page)).map((r) => r.path))
      const visited: string[] = []
      for (const route of MEMBER_PAGES[device].filter((r) => served.has(r))) visited.push(await openRoute(page, route))
      return visited.join(', ')
    })

    await steps.check('member-storage-named-by-the-policy', 'ui:developer', () => storageCheck('signed_in'))

    await steps.check('sign-out-removes-the-sign-in', 'ui:developer', async () => {
      // the assistant's own-key mode keeps the key where this puts a stand-in (never a real key; nothing here sends a
      // message), so its removal at sign-out is measured too (§ 4, § 5)
      await page.evaluate(() => { try { localStorage.setItem('tp_byok', 'fesuite-stand-in-not-a-key') } catch { /* blocked */ } })
      const before = await signInEntries(page)
      // the control: a removal is only measured where something was there to remove
      expect(before, 'the sign-in this leg made').toContain('session sovereign_auth_token')
      if (device === 'phone') {
        // a phone signs out from Pocket's Menu (44-phone-onboarding)
        await openRoute(page, '/pocket/menu')
        await clearFirstVisit(page)
        const out = page.locator('button.pm-out')
        await out.scrollIntoViewIfNeeded()
        await out.click()
      } else {
        await clearFirstVisit(page)
        await page.locator('.sidebar-logout').first().click()
      }
      await page.waitForFunction(() => location.hash.startsWith('#/login'), undefined, { timeout: 20_000 })
      await settle(page)
      expect(await signedIn(page)).toBe(false)
      const after = await signInEntries(page)
      report.sign_out = { before, after }
      expect(after, 'left after signing out (§ 5: "Until you sign out: your sign-in data, your account details, the list of notifications and the assistant\'s Anthropic API key")').toEqual([])
      return `removed all ${before.length}: ${before.join(', ')}`
    })

    await steps.check('member-no-cookies', 'ui:developer', () => cookiesCheck('member'))
    await steps.check('member-nothing-from-another-company', 'ui:developer', () => hostsCheck('member'))
    await steps.check('after-sign-out-storage-named-by-the-policy', 'ui:developer', () => storageCheck('signed_out'))
  } finally {
    fs.writeFileSync(path.join(ensureOutDir(), `browser-storage-${new URL(BASE_URL).hostname}-${device}.json`), JSON.stringify(report, null, 2))
    await ctx.close().catch(() => {})
  }
  steps.assertChecks()
}

test('browser_storage_matches_the_cookie_policy @first-visit', async ({ browser, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  await storageCensus({ browser, steps, api, capture }, 'desktop')
})

test('phone_browser_storage_matches_the_cookie_policy @phone-only @first-visit', async ({ browser, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  await storageCensus({ browser, steps, api, capture }, 'phone')
})
