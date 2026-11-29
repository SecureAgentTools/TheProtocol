/**
 * Leaving a page stops what it started (§FESUITE, 2026-10-03). A page that polls starts a timer when it mounts and must
 * clear it when it unmounts; a page that streams opens a socket and must close it. One that does not keeps asking the
 * registry from every page the person opens next, for as long as the tab stays open: the admin sweep of sbx-beta on
 * V0561 met EigenTrust Command's simulation reads, answering 503, on two LATER pages (fes-20261003T141336Z-8c41). A page
 * that awaits its first read before it starts its timers starts them after it is gone when the person leaves during that
 * await: onUnmounted has already run, and nothing will ever clear them (EigenTrust Command until V0562 (7)).
 *
 * The console's own intervals, sockets and window or document listeners are counted in the page (support/live.ts). A
 * listener left behind keeps answering keys, scrolls and resizes on every later page. For each page of an audience:
 *   - settled: open it, let it settle, go back to a quiet page, and look at what the page made and still holds;
 *   - hurried, for a page that made anything at all: open it with every API answer held for 2 s, leave after 300 ms,
 *     let the answers land, and look again: what is made after the page was left is code that ran after its unmount.
 * Something still held 5 s after the look (a toast's timer ends by itself sooner) is visited for a SECOND time the same
 * way. Held again, with a new one of the same kind, it grows with every visit: a leak, and the row fails, naming the
 * bundle chunk that made it, its period, URL or event, where it was made and whether it still fires. Not made again, it
 * was made once and stays for the tab's life (a module's singleton wired on first use): named in the row, not failed. A
 * leak met again on a later page (the layout's, made each time the layout mounts) fails the first page that shows it and
 * is named on the rest. A page that moves the console after it was left fails too. A sweep never clicks.
 */
import fs from 'node:fs'
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import type { Steps, Tier } from '../support/steps'
import { cleanError } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { currentRoute, hashTo, openRoute, settle } from '../support/ui'
import { EXPECTED_REFUSALS, NOT_DRIVEN, REGISTRY_CALL, appRoutes, audienceOf, landsOnNotDriven, publicConfig, type Audience } from '../support/pages'
import { clearPlanted, describe, leaked, liveNow, madeBetween, ownerOf, plant, plantListener, recurring, removePlantedListener, signature, trackLive, type Live, type LiveSnapshot } from '../support/live'

/** How long the hurried pass holds each API answer, and when it leaves the page. */
const HOLD_MS = 2000
const LEAVE_AFTER_MS = 300
/** How long a record must outlive the departure, after the first look, to be reported. */
const LINGER_MS = 5000

/**
 * Pages likely to hold nothing of their own, per audience, in the order tried. The sweep takes the first one that makes
 * no timer and no socket when it mounts; failing that, the one that makes the fewest, whose own records then cancel
 * out (what a page loses when it unmounts and makes again when it remounts has the same signature).
 */
const QUIET: Record<Audience, string[]> = {
  visitor: ['/contact', '/pricing', '/forgot-password', '/login'],
  member: ['/settings', '/api-keys', '/webhooks', '/export-import', '/support'],
  admin: ['/settings', '/api-keys', '/webhooks', '/export-import', '/support'],
}

interface Finding {
  audience: Audience; page: string; pass: 'settled' | 'hurried'; owner: string; record: string
  /** grows: held again on a second visit (a leak) · once: made once, the tab's for good · moved: the console moved */
  verdict: 'grows' | 'once' | 'moved'; moved?: string; first_on?: string
}

/** One visit and the look after it: what the page made while shown, what is still held, and where the console is. */
interface Trip { made: Live[]; held: Live[]; leftAt: number; now: number; moved: string; asked: number }

/** A run may take some pages only (FESUITE_LEAVE_ONLY, a regex on the route path); the rest are one NOT MEASURED row. */
const ONLY = process.env.FESUITE_LEAVE_ONLY ? new RegExp(process.env.FESUITE_LEAVE_ONLY) : null

/** The quiet page: from the last candidate, each candidate in turn, and what it made when it mounted. */
async function chooseQuiet(page: Page, audience: Audience): Promise<{ path: string; note: string }> {
  const cands = QUIET[audience]
  await openRoute(page, cands[cands.length - 1])
  let prev = await liveNow(page)
  let best: { path: string; made: Live[] } | null = null
  const tried: string[] = []
  for (const c of cands) {
    const landed = await openRoute(page, c)
    await page.waitForTimeout(1000)
    const now = await liveNow(page)
    const made = madeBetween(prev, now)
    prev = now
    if (landed !== c) { tried.push(`${c} landed on ${landed}`); continue }
    if (!made.length) return { path: c, note: `${c} makes no timer and no socket of its own` }
    tried.push(`${c} makes ${made.length}`)
    if (!best || made.length < best.made.length) best = { path: c, made }
  }
  if (!best) throw new Error(`no quiet page could be reached (${tried.join('; ')})`)
  await openRoute(page, best.path)
  return { path: best.path, note: `no candidate makes nothing (${tried.join('; ')}): ${best.path}'s own ${best.made.length} cancel out (${best.made.map((r) => describe(r)).join('; ')})` }
}

/**
 * The instrument's own control: an interval and a document listener planted on a page and left behind must be reported
 * on the way back, and the pair removed before leaving must not. A detector that finds nothing it was handed measures
 * nothing.
 */
async function control(page: Page, steps: Steps, tier: Tier, quiet: string, via: string): Promise<void> {
  await steps.run('control-what-is-planted-is-found', tier, async () => {
    if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
    const before = await liveNow(page)
    await openRoute(page, via)
    const kept = await plant(page, 4321)
    const stopped = await plant(page, 4322)
    await clearPlanted(page, stopped)
    await plantListener(page, 'fesuite-kept', false)
    await plantListener(page, 'fesuite-removed', true)
    await openRoute(page, quiet)
    const after = await liveNow(page)
    const found = leaked(before, after).filter((r) => r.control).map((r) => r.what).sort()
    await clearPlanted(page, kept)
    await removePlantedListener(page)
    expect(found, 'what was left behind is reported, what was removed is not').toEqual(['document fesuite-kept', 'every 4321 ms'])
    return `an interval and a document listener planted on ${via} and left behind are reported on the way back; the pair removed before leaving is not`
  })
}

/** Records still held LINGER_MS after a first look (by serial): a toast's timer ends by itself before that. */
async function lingering(page: Page, first: Live[]): Promise<{ held: Live[]; now: number }> {
  if (!first.length) return { held: [], now: 0 }
  await page.waitForTimeout(LINGER_MS)
  const later = await liveNow(page)
  const still = new Set(later.live.map((r) => r.n))
  return { held: later.live.filter((r) => first.some((f) => f.n === r.n) && still.has(r.n)), now: later.now }
}

/** Back on the quiet page: '' if the console stayed, else where it went (and it is brought back). */
async function movedFrom(page: Page, quiet: string): Promise<string> {
  const at = await currentRoute(page)
  if (at === quiet) return ''
  await openRoute(page, quiet)
  return at
}

/**
 * The settled visit, from the quiet page: open the page, let it settle, go back, look. `opened` is the snapshot taken on
 * the quiet page when the caller has already opened the page (the first visit opens it to see where it lands).
 */
async function settledTrip(page: Page, path: string, quiet: string, opened?: LiveSnapshot): Promise<Trip> {
  let s0 = opened
  if (!s0) {
    if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
    s0 = await liveNow(page)
    await openRoute(page, path)
  }
  const atPage = await liveNow(page)
  const made = madeBetween(s0, atPage)
  const leftAt = await page.evaluate(() => performance.now())
  await openRoute(page, quiet)
  await page.waitForTimeout(1000)
  const moved = await movedFrom(page, quiet)
  const after = await liveNow(page)
  const { held, now } = await lingering(page, leaked(s0, after))
  return { made, held, leftAt, now: now || after.now, moved, asked: 0 }
}

/**
 * The hurried visit: every API answer held HOLD_MS, the page left LEAVE_AFTER_MS after the router arrived, the answers
 * let land, the console settled. What is held afterwards and was not before, minus the quiet page's own, is the look.
 */
async function hurriedTrip(page: Page, path: string, quiet: string): Promise<Trip> {
  const origin = new URL(BASE_URL).origin
  let holding = true
  let inflight = 0
  let asked = 0
  // every call the registry answers, not only its API (support/pages.ts REGISTRY_CALL)
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const hold = async (route: Route) => {
    if (!holding) return route.fallback()
    asked += 1
    inflight += 1
    try {
      await new Promise((r) => setTimeout(r, HOLD_MS))
      await route.fallback()
    } catch { /* the request went away with its page: nothing to answer */ } finally {
      inflight -= 1
    }
  }
  if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
  const before = await liveNow(page)
  await page.route(match, hold)
  let leftAt = 0
  try {
    await hashTo(page, path)
    await page.waitForTimeout(LEAVE_AFTER_MS)
    holding = false
    leftAt = await page.evaluate(() => performance.now())
    await hashTo(page, quiet)
    const until = Date.now() + HOLD_MS + 5000
    while (inflight > 0 && Date.now() < until) await page.waitForTimeout(100)
    await page.waitForTimeout(1000)
    await settle(page)
  } finally {
    holding = false
    await page.unroute(match, hold)
  }
  const moved = await movedFrom(page, quiet)
  const after = await liveNow(page)
  const { held, now } = await lingering(page, leaked(before, after))
  return { made: [], held, leftAt, now: now || after.now, moved, asked }
}

async function leaveSweep(page: Page, steps: Steps, capture: Capture, audience: Audience, tier: Tier, findings: Finding[]): Promise<void> {
  await openRoute(page, audience === 'visitor' ? '/login' : '/mission-control')
  const all = await appRoutes(page)
  const cfg = await publicConfig(page)
  const mine = all.filter((r) => audienceOf(r) === audience)
  const driven = mine.filter((r) => {
    if (NOT_DRIVEN[r.path]) { steps.notMeasured(`leave${r.path}`, tier, `not opened headless: ${NOT_DRIVEN[r.path]}`); return false }
    const away = landsOnNotDriven(r, cfg)
    if (away) { steps.notMeasured(`leave${r.path}`, tier, `not opened headless: ${away}`); return false }
    return true
  })
  if (ONLY) {
    const out = driven.filter((r) => !ONLY.test(r.path))
    if (out.length) steps.notMeasured('leave-others', tier, `${out.length} page(s) left out of this run by FESUITE_LEAVE_ONLY=${ONLY.source}`)
    driven.splice(0, driven.length, ...driven.filter((r) => ONLY.test(r.path)))
  }
  const quiet = await steps.run('quiet-page', tier, () => chooseQuiet(page, audience))
  const via = QUIET[audience].find((p) => p !== quiet.path) || '/'
  await control(page, steps, tier, quiet.path, via)
  let madeTotal = 0
  // a leak or a once-made record already named on an earlier page (by signature): named again, failed once
  const named = new Map<string, string>()
  for (const r of driven) {
    if (r.path === quiet.path) { steps.notMeasured(`leave${r.path}`, tier, `the sweep's quiet page: ${quiet.note}`); continue }
    for (const e of EXPECTED_REFUSALS.filter((x) => x.route.test(r.path))) capture.allow(e.call, e.status, e.reason)
    let s0: LiveSnapshot
    let landed = ''
    try {
      if ((await currentRoute(page)) !== quiet.path) await openRoute(page, quiet.path)
      s0 = await liveNow(page)
      landed = await openRoute(page, r.path)
    } catch (e) {
      const why = cleanError(e)
      await steps.check(`leave${r.path}`, tier, async () => { throw new Error(`the page could not be opened: ${why}`) })
      await openRoute(page, quiet.path).catch(() => '')
      continue
    }
    if (landed.split('?')[0] !== r.path) {
      steps.notMeasured(`leave${r.path}`, tier, `landed on ${landed} (the route sweep judges where a page lands): nothing of this page to leave`)
      await openRoute(page, quiet.path)
      continue
    }
    await steps.check(`leave${r.path}`, tier, async () => {
      const cp = capture.checkpoint()
      const problems: string[] = []
      const notes: string[] = []
      const judge = async (pass: 'settled' | 'hurried', first: Trip, again: () => Promise<Trip>) => {
        const tag = pass === 'hurried' ? 'left in a hurry: ' : ''
        if (first.moved) {
          problems.push(`${tag}after it was left, the console moved to ${first.moved}`)
          findings.push({ audience, page: r.path, pass, owner: '', record: '', verdict: 'moved', moved: first.moved })
        }
        if (!first.held.length) return
        // all of it already judged on an earlier page (a layout's leak, met again on every page in that layout): named
        // again, and no second visit is spent on it
        if (first.held.every((x) => named.has(signature(x)))) {
          for (const x of first.held) notes.push(`${tag}again ${ownerOf(x)}'s ${x.kind} ${x.what} (judged on ${named.get(signature(x))})`)
          return
        }
        const second = await again()
        const { grows, once } = recurring(first.held, second.held)
        for (const x of grows) {
          const line = describe(x, second.leftAt, second.now)
          const seen = named.get(signature(x))
          findings.push({ audience, page: r.path, pass, owner: ownerOf(x), record: line, verdict: 'grows', ...(seen ? { first_on: seen } : {}) })
          if (seen) { notes.push(`${tag}again ${ownerOf(x)}'s ${x.kind} ${x.what} (failed on ${seen})`); continue }
          named.set(signature(x), r.path)
          problems.push(`${tag}${line}, held again after a second visit: it grows with every visit`)
        }
        for (const x of once) {
          if (named.has(signature(x))) continue
          named.set(signature(x), r.path)
          const line = describe(x)
          findings.push({ audience, page: r.path, pass, owner: ownerOf(x), record: line, verdict: 'once' })
          notes.push(`${tag}made once, kept for the tab's life: ${line}`)
        }
      }
      const t1 = await settledTrip(page, r.path, quiet.path, s0)
      madeTotal += t1.made.length
      await judge('settled', t1, () => settledTrip(page, r.path, quiet.path))
      let hurriedNote = ''
      if (t1.made.length) {
        const h1 = await hurriedTrip(page, r.path, quiet.path)
        await judge('hurried', h1, () => hurriedTrip(page, r.path, quiet.path))
        hurriedNote = h1.asked ? `; left in a hurry (${h1.asked} answer(s) held ${HOLD_MS} ms, left after ${LEAVE_AFTER_MS} ms)`
          : '; left in a hurry: the page asked nothing in its first moment'
      }
      const noise = capture.since(cp)
      if (noise.length) problems.push(...noise.slice(0, 4))
      if (problems.length) throw new Error([...problems, ...notes].join(' | '))
      const said = notes.length ? ` | ${notes.join(' | ')}` : ''
      if (!t1.made.length) return `made no timer, socket or listener${said}`
      const kinds = t1.made.map((x) => `${ownerOf(x)} ${x.kind === 'interval' ? x.what : x.kind === 'listener' ? x.what : x.kind}`)
      return `held ${t1.made.length} while shown (${kinds.slice(0, 4).join(', ')}${kinds.length > 4 ? ', ...' : ''}); `
        + `nothing that grows kept after leaving${hurriedNote}${said}`
    })
  }
  // a sweep that saw the console make nothing measured nothing: the counter, not the pages
  await steps.run('the-counter-saw-the-console', tier, async () => {
    expect(madeTotal, 'timers, sockets and listeners the pages made while shown, across the sweep').toBeGreaterThan(0)
    return `${madeTotal} timer(s), socket(s) and listener(s) made by ${driven.length} page(s) while shown`
  })
}

function writeFindings(findings: Finding[]): void {
  fs.writeFileSync(test.info().outputPath('leaks.json'), JSON.stringify(findings, null, 2) + '\n')
}

test('leave_sweep_visitor', async ({ page, steps, capture }) => {
  test.setTimeout(30 * 60_000)
  await trackLive(page)
  const findings: Finding[] = []
  try {
    await leaveSweep(page, steps, capture, 'visitor', 'ui:public', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})

test('leave_sweep_member', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  await trackLive(page)
  const dev = await registerDeveloper(api, 'leavemember')
  const agent = await createAgentApi(api, dev, 'leave-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const findings: Finding[] = []
  try {
    await leaveSweep(page, steps, capture, 'member', 'ui:developer', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})

test('leave_sweep_admin', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  await trackLive(page)
  // The frame admin is shared (the MCP tester signs in as it): logged in over the API, never signed out.
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const findings: Finding[] = []
  try {
    await leaveSweep(page, steps, capture, 'admin', 'ui:admin', findings)
  } finally {
    writeFindings(findings)
  }
  steps.assertChecks()
})
