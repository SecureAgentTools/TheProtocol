/**
 * When the registry cannot answer, a page says so and keeps its feet (§FESUITE, 2026-10-03). A roll restarts the
 * registry under every open console, and for a while nginx answers 502 to everything: until V0531 a page load in that
 * minute signed the person out (PART 1, "COULD NOT VERIFY IS NOT INVALID"). Each page is opened while every API call
 * answers 502. The suite answers in the browser itself, so nothing reaches the server: a write the page tries, a
 * sign-out included, is answered 502 too, counted and named (METHOD /path). For WATCH_MS the sweep then reads:
 *   - a crash on the failure path: an uncaught exception, or the console's own "Global error" / "Vue error" (a component
 *     that throws while it draws its error state can blank the page). Fails the row;
 *   - a sign-out: the page asking POST /auth/logout, or the console landing on /login. Fails the row;
 *   - a storm: one path asked more than STORM_CALLS times (a retry with no pause behind it). Fails the row;
 *   - a raw translation key in what the page shows. Fails the row;
 *   - a promise no code handles: the console's global handler prints "Unhandled promise rejection" and shows a second
 *     generic toast over the client's own. Named in the row with its count (one row at the end counts them all);
 *   - where the console landed, when that is not the page (a redirect the route declares, or one a failed read caused:
 *     this sweep cannot tell which, so it names the place and claims no cause);
 *   - an empty-state sentence ("No agents found", "Nothing here", support/pages.ts EMPTY_CLAIM) the page shows while
 *     every read failed: it cannot know it has none ("could not read" is not "none"). Each such page is opened once more
 *     with every answer let through, which splits its sentences in two: those only the failure brings (a FALSE "none":
 *     with its reads the page shows what it has) and those it shows with its reads too (documentation prose, a state of
 *     its URL, or the account's honest emptiness, which the failed read could not know either). Both are named in the
 *     row and listed in one row at the end, not judged yet: a reader tells them apart until the list is clean;
 *   - the same for a sentence saying a feature is switched off (support/pages.ts OFF_CLAIM, since 2026-10-04): a failed
 *     read is not "off" either. Split by the same re-read (a FALSE "off" is gone once the reads answer), one end row.
 * Then every answer is let through again and the next page is opened from a quiet page. A sweep never clicks.
 */
import fs from 'node:fs'
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import type { Steps, Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { currentRoute, hashTo, openRoute, settle } from '../support/ui'
import { EXPECTED_REFUSALS, NOT_DRIVEN, REGISTRY_CALL, appRoutes, audienceOf, emptyClaims, landsOnNotDriven, offClaims, publicConfig, rawKeys, type Audience } from '../support/pages'

/** How long a page is watched while every answer fails: the client retries a 5xx once, 2 s later. */
const WATCH_MS = 6000
/** More calls than this to one path in WATCH_MS is a storm (a 2 s poll and its retries stay well under it). */
const STORM_CALLS = 12
/** What nginx says while the registry behind it restarts. */
const BAD_GATEWAY = '<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center></body></html>'
/** A page the sweep returns to between pages, with every answer let through (it must land there). */
const QUIET: Record<Audience, string> = { visitor: '/contact', member: '/api-keys', admin: '/api-keys' }

/** A run may take some pages only (FESUITE_FAIL_ONLY, a regex on the route path); the rest are one NOT MEASURED row. */
const ONLY = process.env.FESUITE_FAIL_ONLY ? new RegExp(process.env.FESUITE_FAIL_ONLY) : null

/** Console lines that are a crash, by the console's own words for one, or by the error's name. */
const CRASH = /^(Global error|Vue error)\b|\b(TypeError|ReferenceError|RangeError|SyntaxError)\b/
const UNHANDLED = /^Unhandled promise rejection\b/

interface Finding {
  audience: Audience; page: string; crashes: string[]; unhandled: number; storm: string; signout: string; moved: string; keys: string[]
  /** the empty-state sentences the page showed while every read failed (named, not judged) */
  claims: string[]
  /** of those, the ones it does NOT show once its reads answer: a false "none" */
  claimsOnlyFailing: string[]
  /** the sentences saying a feature is switched off that the page showed while every read failed (named, not judged) */
  offClaims: string[]
  /** of those, the ones it does NOT show once its reads answer: a false "off" */
  offOnlyFailing: string[]
  /** the page said its read failed (a read-failed notice: data-testid ending in "read-failed", V0569's /discover first) */
  saysFailed: boolean
  /** the writes the page tried while failing, as "METHOD /path xN" (answered 502 in the browser, never sent) */
  writes: string[]
  /** the page's other console errors while failing (a failure it caught and logged), up to five, for a reader */
  logged: string[]
}

/** Every API call answered 502 in the browser while `on` is true; what the page asked, counted per path. */
function failer(origin: string) {
  const state = { on: false, calls: new Map<string, number>(), logout: 0, writes: 0, wrote: new Map<string, number>() }
  // every call the registry answers, not only its API (support/pages.ts REGISTRY_CALL)
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const handler = async (route: Route) => {
    if (!state.on) return route.fallback()
    const req = route.request()
    const path = new URL(req.url()).pathname
    state.calls.set(path, (state.calls.get(path) || 0) + 1)
    if (/\/auth\/logout$/.test(path)) state.logout += 1
    if (!['GET', 'HEAD', 'OPTIONS'].includes(req.method())) {
      state.writes += 1
      const k = `${req.method()} ${path}`
      state.wrote.set(k, (state.wrote.get(k) || 0) + 1)
    }
    await route.fulfill({ status: 502, contentType: 'text/html', headers: { 'x-fesuite-injected': '502' }, body: BAD_GATEWAY })
  }
  return { state, match, handler }
}

async function failSweep(page: Page, steps: Steps, capture: Capture, audience: Audience, tier: Tier, findings: Finding[]): Promise<void> {
  await openRoute(page, audience === 'visitor' ? '/login' : '/mission-control')
  const all = await appRoutes(page)
  const cfg = await publicConfig(page)
  const quiet = QUIET[audience]
  const driven = all.filter((r) => audienceOf(r) === audience).filter((r) => {
    if (NOT_DRIVEN[r.path]) { steps.notMeasured(`fail${r.path}`, tier, `not opened headless: ${NOT_DRIVEN[r.path]}`); return false }
    const away = landsOnNotDriven(r, cfg)
    if (away) { steps.notMeasured(`fail${r.path}`, tier, `not opened headless: ${away}`); return false }
    if (r.path === quiet) { steps.notMeasured(`fail${r.path}`, tier, 'the sweep\'s quiet page (it must answer between pages)'); return false }
    return true
  })
  if (ONLY) {
    const out = driven.filter((r) => !ONLY.test(r.path))
    if (out.length) steps.notMeasured('fail-others', tier, `${out.length} page(s) left out of this run by FESUITE_FAIL_ONLY=${ONLY.source}`)
    driven.splice(0, driven.length, ...driven.filter((r) => ONLY.test(r.path)))
  }
  if (!driven.length) {
    // a filter that leaves this audience no page measured nothing here: say so, and do not fail the sweep's own check
    steps.notMeasured('fail-pages', tier, `no page of this audience in this run${ONLY ? ` (FESUITE_FAIL_ONLY=${ONLY.source})` : ''}`)
    return
  }
  // While every read fails, a page that logs a failure it caught is doing its job, and the crashes and unhandled
  // rejections among those lines are this sweep's findings, read per page below: at the end of the test none of them
  // is a second failure. An uncaught exception still is (the capture keeps no allowance for those).
  capture.allowConsole(/[\s\S]*/, 'the failing-reads sweep makes every read fail; it reads crashes and unhandled rejections per page')
  const f = failer(new URL(BASE_URL).origin)
  await page.route(f.match, f.handler)
  await steps.run('quiet-page', tier, async () => {
    const landed = await openRoute(page, quiet)
    expect(landed, `the quiet page ${quiet}`).toBe(quiet)
    return `${quiet}, with every answer let through, between pages`
  })
  let unhandledTotal = 0
  const unhandledPages: string[] = []
  const claimPages: string[] = []
  const falsePages: string[] = []
  const offPages: string[] = []
  const falseOffPages: string[] = []
  const saidFailedPages: string[] = []
  let asked = 0
  try {
    for (const r of driven) {
      await steps.check(`fail${r.path}`, tier, async () => {
        if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
        const cp = capture.checkpoint()
        f.state.calls.clear()
        f.state.logout = 0
        f.state.writes = 0
        f.state.wrote.clear()
        f.state.on = true
        let at = ''
        let keys: string[] = []
        let claims: string[] = []
        let offs: string[] = []
        let saysFailed = false
        try {
          await hashTo(page, r.path)
          await page.waitForTimeout(WATCH_MS)
          at = await currentRoute(page)
          keys = await rawKeys(page)
          claims = await emptyClaims(page)
          offs = await offClaims(page)
          saysFailed = (await page.locator('[data-testid$="read-failed"]:visible, [data-read-failed]:visible').count()) > 0
        } finally {
          f.state.on = false
        }
        const consoleNow = capture.consoleErrors.slice(cp.consoleErrors).map((c) => c.text)
        const crashes = [...capture.pageErrors.slice(cp.pageErrors).map((e) => `uncaught ${e.text}`), ...consoleNow.filter((t) => CRASH.test(t))]
        const unhandled = consoleNow.filter((t) => UNHANDLED.test(t)).length
        const calls = [...f.state.calls.values()].reduce((a, b) => a + b, 0)
        asked += calls
        const [stormPath, stormN] = [...f.state.calls.entries()].sort((a, b) => b[1] - a[1])[0] || ['', 0]
        const storm = stormN > STORM_CALLS ? `${stormPath} asked ${stormN} times in ${WATCH_MS / 1000} s` : ''
        // only a session can be lost: a visitor has none, and /login itself lands on /login
        const hasSession = audience !== 'visitor'
        const signout = !hasSession ? ''
          : f.state.logout ? `the page asked POST /auth/logout ${f.state.logout}x`
            : at.startsWith('/login') && !r.path.startsWith('/login') ? 'the console landed on /login' : ''
        const moved = at && at !== r.path && !signout ? at : ''
        const logged = consoleNow.filter((t) => !CRASH.test(t) && !UNHANDLED.test(t)).slice(0, 5).map((t) => t.slice(0, 240))
        // a sign-out or a move puts another page's words on screen: only the page's own claims are named
        const ownClaims = signout || moved ? [] : claims
        const ownOffs = signout || moved ? [] : offs
        // the same page with every answer let through: a sentence it shows then too is not one the failure brought
        let onlyFailing: string[] = []
        let offOnlyFailing: string[] = []
        if (ownClaims.length || ownOffs.length) {
          for (const e of EXPECTED_REFUSALS.filter((x) => x.route.test(r.path))) capture.allow(e.call, e.status, e.reason)
          await openRoute(page, quiet)
          await hashTo(page, r.path)
          await settle(page)
          const withReads = new Set(await emptyClaims(page))
          const offWithReads = new Set(await offClaims(page))
          onlyFailing = ownClaims.filter((c) => !withReads.has(c))
          offOnlyFailing = ownOffs.filter((c) => !offWithReads.has(c))
        }
        const writes = [...f.state.wrote.entries()].map(([k, n]) => `${k} x${n}`)
        findings.push({ audience, page: r.path, crashes, unhandled, storm, signout, moved, keys, logged, claims: ownClaims, claimsOnlyFailing: onlyFailing, offClaims: ownOffs, offOnlyFailing, saysFailed, writes })
        // the sign-out never reached the registry (answered in the browser), so the session is still good there: a load
        // gives it back (support/accounts.ts seedSession seeds a document that holds none), and the sweep goes on
        if (signout) await page.reload({ waitUntil: 'domcontentloaded' })
        if (unhandled) { unhandledTotal += unhandled; unhandledPages.push(`${r.path} (${unhandled})`) }
        if (ownClaims.length) claimPages.push(`${r.path} ("${ownClaims[0].slice(0, 80)}"${ownClaims.length > 1 ? ` +${ownClaims.length - 1}` : ''})`)
        if (saysFailed && !moved && !signout) saidFailedPages.push(r.path)
        if (ownOffs.length) offPages.push(`${r.path} ("${ownOffs[0].slice(0, 80)}"${ownOffs.length > 1 ? ` +${ownOffs.length - 1}` : ''})`)
        if (offOnlyFailing.length) falseOffPages.push(`${r.path} ("${offOnlyFailing[0].slice(0, 80)}"${offOnlyFailing.length > 1 ? ` +${offOnlyFailing.length - 1}` : ''})`)
        if (onlyFailing.length) falsePages.push(`${r.path} ("${onlyFailing[0].slice(0, 80)}"${onlyFailing.length > 1 ? ` +${onlyFailing.length - 1}` : ''})`)
        const problems: string[] = []
        if (crashes.length) problems.push(`it crashed: ${crashes.slice(0, 2).join(' | ')}`)
        if (signout) problems.push(`a failed read signed the person out: ${signout}`)
        if (storm) problems.push(`a storm: ${storm}`)
        if (keys.length) problems.push(`raw keys: ${keys.slice(0, 5).join(', ')}`)
        const said = [
          `${calls} call(s) answered 502${f.state.writes ? ` (${f.state.writes} of them writes: ${writes.slice(0, 3).join(', ')})` : ''}`,
          ...(unhandled ? [`${unhandled} rejection(s) no code handles`] : []),
          ...(moved ? [`the console showed ${moved}`] : []),
          ...(saysFailed && !moved && !signout ? ['it said its read failed'] : []),
          ...(onlyFailing.length ? [`a FALSE "none" (gone once its reads answer): "${onlyFailing.slice(0, 2).map((c) => c.slice(0, 120)).join('" | "')}"`] : []),
          ...(offOnlyFailing.length ? [`a FALSE "off" (gone once its reads answer): "${offOnlyFailing.slice(0, 2).map((c) => c.slice(0, 120)).join('" | "')}"`] : []),
          ...(ownOffs.length > offOnlyFailing.length ? [`it said "off" while every read failed, as it does with its reads: "${ownOffs.filter((c) => !offOnlyFailing.includes(c)).slice(0, 2).map((c) => c.slice(0, 120)).join('" | "')}"`] : []),
          ...(ownClaims.length > onlyFailing.length ? [`it said "none" while every read failed, as it does with its reads: "${ownClaims.filter((c) => !onlyFailing.includes(c)).slice(0, 2).map((c) => c.slice(0, 120)).join('" | "')}"`] : []),
        ].join('; ')
        if (problems.length) throw new Error(`${problems.join(' | ')} | ${said}`)
        return said
      })
    }
  } finally {
    f.state.on = false
    await page.unroute(f.match, f.handler)
  }
  await steps.run('the-failing-answers-were-asked', tier, async () => {
    // a sweep whose pages asked nothing while failing measured nothing: the route, not the pages
    expect(asked, 'API calls the pages made while every answer failed').toBeGreaterThan(0)
    return `${asked} call(s) answered 502 across ${driven.length} page(s)`
  })
  await steps.check('every-failed-read-is-handled', tier, async () => {
    if (unhandledTotal) throw new Error(`${unhandledTotal} rejection(s) no code handles, on ${unhandledPages.length} page(s): ${unhandledPages.join(', ')}`)
    return 'every page handled its own failed reads'
  })
  await steps.run('empty-claims-while-failing', tier, async () => {
    // named, not judged (see the header): the list a reader goes through, page by page
    const said = saidFailedPages.length ? `; ${saidFailedPages.length} said their read failed: ${saidFailedPages.join(', ')}` : ''
    if (!claimPages.length) return `no page said it has nothing while its reads failed (${driven.length} page(s))${said}`
    return `${claimPages.length} of ${driven.length} page(s) said they have nothing while every read failed`
      + `${falsePages.length ? `; a FALSE "none" (gone once the reads answer) on ${falsePages.length}: ${falsePages.join(', ')}` : '; none of them false (each says so with its reads too)'}`
      + `; all: ${claimPages.join(', ')}${said}`
  })
  await steps.run('off-claims-while-failing', tier, async () => {
    // named, not judged: a page that says a feature is switched off with no answer in hand
    if (!offPages.length) return `no page said a feature is switched off while its reads failed (${driven.length} page(s))`
    return `${offPages.length} of ${driven.length} page(s) said a feature is switched off while every read failed`
      + `${falseOffPages.length ? `; a FALSE "off" (gone once the reads answer) on ${falseOffPages.length}: ${falseOffPages.join(', ')}` : '; none of them false (each says so with its reads too)'}`
      + `; all: ${offPages.join(', ')}`
  })
}

function writeFindings(findings: Finding[]): void {
  fs.writeFileSync(test.info().outputPath('failing.json'), JSON.stringify(findings, null, 2) + '\n')
}

test('fail_sweep_visitor', async ({ page, steps, capture }) => {
  test.setTimeout(30 * 60_000)
  const findings: Finding[] = []
  try {
    await failSweep(page, steps, capture, 'visitor', 'ui:public', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})

test('fail_sweep_member', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  const dev = await registerDeveloper(api, 'failmember')
  const agent = await createAgentApi(api, dev, 'fail-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const findings: Finding[] = []
  try {
    await failSweep(page, steps, capture, 'member', 'ui:developer', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})

test('fail_sweep_admin', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // The frame admin is shared (the MCP tester signs in as it): logged in over the API, never signed out. While a page
  // fails, a sign-out it asks for is answered in the browser and never reaches the registry.
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const findings: Finding[] = []
  try {
    await failSweep(page, steps, capture, 'admin', 'ui:admin', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})
