/**
 * Every page, as three people see it (§FESUITE): a visitor, a member with an agent, and the frame's admin. The pages
 * come from the console's own router, not from a list. Each page is a row: where it landed (never NotFound, never a
 * bounce to the login form for someone allowed in), what it said (no console error, no refused call), what it showed
 * (no raw translation key, no sideways scroll) and whether axe finds anything serious. A sweep never clicks: it reads.
 */
import fs from 'node:fs'
import { test, expect } from '../support/fixtures'
import type { Page } from '@playwright/test'
import type { Steps, Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { currentRoute, navigationSince, openRoute, pageNow, recordNavigation, recordToasts, routerArrives, settle, toastsSince } from '../support/ui'
import { EXPECTED_REFUSALS, NOT_DRIVEN, SETS_THEME_ON_MOUNT, actingAgent, adminProblems, adminTallyLines, appRoutes, audienceOf, landsOnNotDriven, publicConfig, rawKeys, resetAdminTally, sciAuthoredOn, sciNumbers, resolvedRoute, sideScroll, type Audience } from '../support/pages'
import { TAB_VIEWS, VISITOR_PARAM_PAGES, diagramsDrawn, linkedPaths, walkedPaths, type ParamSeen, type ParamSource } from '../support/routeSources'
import { WORDING_ON, criticalWording, liveHits, recordsOn, wordingProblem, type WordingHit } from '../support/wording'

/** With FESUITE_WORDING=1 each page the sweeps open is also held to the critical wording (support/wording.ts), in a row
 *  of its own, <the page's row>.wording: the page's row stays about the page, so a word still waiting for its rewording
 *  hides no other regression there, and the history shows each page's wording apart. Each test's hits, all of them, go
 *  to its output folder as wording.json: the inventory the wording work reads page by page. */
const WORDING_LOG: { who: string; page: string; hits: WordingHit[] }[] = []
test.beforeEach(() => { WORDING_LOG.length = 0; resetAdminTally() })
test.afterEach(async ({}, info) => {
  // V0674 74-AC: the open admin list and what each entry was used for, in the run's log
  for (const l of adminTallyLines()) console.log(l)
  if (WORDING_ON) fs.writeFileSync(info.outputPath('wording.json'), JSON.stringify(WORDING_LOG, null, 2) + '\n')
})
/** The page's words, read while the page row has it open (logged for the inventory); [] with the check off. */
async function wordingOf(page: Page, who: string, path: string): Promise<WordingHit[]> {
  if (!WORDING_ON) return []
  const hits = await criticalWording(page, path)
  if (hits.length) WORDING_LOG.push({ who, page: path, hits })
  return hits
}
/** The page's wording row, after its page row: null hits = the page row ended before its words were read. */
async function wordingRow(steps: Steps, tier: Tier, row: string, hits: WordingHit[] | null): Promise<void> {
  if (!WORDING_ON) return
  if (hits === null) {
    steps.notMeasured(`${row}.wording`, tier, 'the page row ended before the page\'s words were read')
    return
  }
  const found = hits
  await steps.check(`${row}.wording`, tier, async () => {
    if (liveHits(found).length) throw new Error(wordingProblem(found))
    const kept = found.length
    return kept ? `no critical word (${kept} in a kept sense: ${[...new Set(found.map((h) => h.kept))].join('; ').slice(0, 300)})` : 'no critical word'
  })
}


async function sweep(page: Page, steps: Steps, capture: Capture, a11y: (p: Page, l: string, o?: { whole?: boolean }) => Promise<unknown[]>,
  audience: Audience, tier: Tier, variant = ''): Promise<void> {
  // a variant (the phone) keeps its own accessibility labels: the ratchet's baseline is per label
  const who = variant ? `${audience}-${variant}` : audience
  const home = audience === 'visitor' ? '/login' : '/mission-control'
  await openRoute(page, home)
  const all = await appRoutes(page)
  const mine = all.filter((r) => audienceOf(r) === audience)
  for (const r of all.filter((x) => audienceOf(x) === audience && NOT_DRIVEN[x.path])) {
    steps.notMeasured(`page${r.path}`, tier, `not opened headless: ${NOT_DRIVEN[r.path]}`)
  }
  // a route whose registry flag is off here can redirect into a WebGL view: left out, with its reason
  const cfg = await publicConfig(page)
  const into = new Map(mine.map((x) => [x.path, landsOnNotDriven(x, cfg)] as const))
  for (const [p, why] of into) if (why) steps.notMeasured(`page${p}`, tier, `not opened headless: ${why}`)
  for (const r of mine.filter((x) => !NOT_DRIVEN[x.path] && !into.get(x.path))) {
    for (const e of EXPECTED_REFUSALS.filter((x) => x.route.test(r.path))) capture.allow(e.call, e.status, e.reason)
    let words: WordingHit[] | null = null
    await steps.check(`page${r.path}`, tier, async () => {
      const cp = capture.checkpoint()
      const t0 = audience === 'admin' ? await pageNow(page) : 0
      let landed = await openRoute(page, r.path)
      // an admin page not reached yet may still be on its way (a walk carried out after the first navigation): ask the
      // router, bounded, before calling it a refusal
      if (audience === 'admin' && landed.split('?')[0] !== r.path) landed = (await routerArrives(page, r.path, 10_000)) || landed
      const resolved = await resolvedRoute(page)
      const problems: string[] = []
      if (/notfound|not-found|404/i.test(resolved.name)) problems.push(`landed on NotFound (${resolved.path})`)
      if (audience !== 'visitor' && landed.startsWith('/login')) problems.push('bounced to the login form')
      // worker C: the admin may open every admin page; landing elsewhere is a refusal unless the route declares where
      // it sends a frame that lacks it (a mainframe-only page, a page behind a registry flag)
      if (audience === 'admin' && landed.split('?')[0] !== r.path) {
        const declared = !!r.meta.requiresMainframe || !!r.meta.requiresRegistryFlag || !!r.meta.registryFlagRedirect
        const said = declared ? [] : await toastsSince(page, t0)
        // what moved it (kept across reloads; the whole log goes to the output folder)
        const moved = declared ? [] : await navigationSince(page, t0)
        if (moved.length) fs.writeFileSync(test.info().outputPath(`navigation${r.path.replace(/\W+/g, '-')}.txt`), moved.join('\n') + '\n')
        if (!declared) problems.push(`the admin was refused: landed on ${landed}${said.length ? ` (the console said: ${said.join(' | ')})` : ''}`
          + `${moved.length ? `; the route moved: ${moved.filter((x) => !/ auth: /.test(x)).slice(-6).join(' | ')}` : ''}`)
      }
      const keys = await rawKeys(page)
      if (keys.length) problems.push(`raw keys: ${keys.slice(0, 5).join(', ')}`)
      const sci = await sciNumbers(page, sciAuthoredOn(r.path), recordsOn(r.path))
      if (sci.length) problems.push(`numbers in scientific notation: ${sci.slice(0, 5).join(' | ')}`)
      words = await wordingOf(page, who, r.path)
      const side = await sideScroll(page)
      if (side > 1) problems.push(`scrolls sideways by ${side}px`)
      const noise = capture.since(cp)
      if (noise.length) problems.push(...noise.slice(0, 6))
      problems.push(...adminProblems(capture, cp, audience))
      const label = r.path.replace(/^\//, '').replace(/\W+/g, '-') || 'root'
      await a11y(page, `${who}-${label}`, { whole: true })
      if (problems.length) throw new Error(problems.join(' | '))
      return landed === r.path ? 'landed' : `landed on ${landed} (a redirect the route declares)`
    })
    await wordingRow(steps, tier, `page${r.path}`, words)
    // a page that sets its own theme on mount leaves it set (support/pages.ts SETS_THEME_ON_MOUNT): walk off it and reload, so the
    // pages after it are read as a visitor arrives, in the frame's own theme (the same URL again reloads, openRoute)
    if (SETS_THEME_ON_MOUNT.has(r.path)) { await openRoute(page, home); await openRoute(page, home) }
  }
  for (const r of mine.filter((x) => TAB_VIEWS[x.path] && !NOT_DRIVEN[x.path] && !into.get(x.path))) {
    for (const v of TAB_VIEWS[r.path]) {
      let words: WordingHit[] | null = null
      await steps.check(`page${r.path}?tab=${v.tab}`, tier, async () => {
        const cp = capture.checkpoint()
        const landed = await openRoute(page, `${r.path}?tab=${v.tab}`)
        const problems: string[] = []
        if (landed.split('?')[0] !== r.path) problems.push(`landed on ${landed}`)
        const selected = (await page.locator('[role="tab"][aria-selected="true"]').allInnerTexts()).join(' | ')
        if (!v.shows.test(selected)) problems.push(`the ${v.tab} tab is not the one shown (selected: ${selected || 'none'})`)
        const keys = await rawKeys(page)
        if (keys.length) problems.push(`raw keys: ${keys.slice(0, 5).join(', ')}`)
        const sci = await sciNumbers(page, sciAuthoredOn(r.path), recordsOn(r.path))
        if (sci.length) problems.push(`numbers in scientific notation: ${sci.slice(0, 5).join(' | ')}`)
        words = await wordingOf(page, who, `${r.path}?tab=${v.tab}`)
        const side = await sideScroll(page)
        if (side > 1) problems.push(`scrolls sideways by ${side}px`)
        const noise = capture.since(cp)
        if (noise.length) problems.push(...noise.slice(0, 6))
        problems.push(...adminProblems(capture, cp, audience))
        await a11y(page, `${who}-${r.path.replace(/^\//, '').replace(/\W+/g, '-')}-${v.tab}`, { whole: true })
        if (problems.length) throw new Error(problems.join(' | '))
        const held = v.counts ? `: ${await page.locator(v.counts[0]).count()} ${v.counts[1]}` : ''
        return `the ${v.tab} tab shown${held}`
      })
      await wordingRow(steps, tier, `page${r.path}?tab=${v.tab}`, words)
    }
  }
}

test('route_sweep_visitor @firefox', async ({ page, steps, capture, a11y }) => {
  test.setTimeout(30 * 60_000)
  await sweep(page, steps, capture, a11y, 'visitor', 'ui:public')
  steps.assertChecks()
})

/**
 * Every public page at a phone's width and touch (the phone project, a Pixel 7): the same checks as the desktop sweep,
 * where a layout most often breaks. The desktop sweep measures sideways scroll at 1440 px only.
 */
test('route_sweep_visitor_phone @phone-only', async ({ page, steps, capture, a11y }) => {
  test.setTimeout(30 * 60_000)
  await sweep(page, steps, capture, a11y, 'visitor', 'ui:public', 'phone')
  steps.assertChecks()
})

test('route_sweep_member @firefox', async ({ page, context, steps, capture, a11y, api }) => {
  test.setTimeout(45 * 60_000)
  const dev = await registerDeveloper(api, 'sweepmember')
  const agent = await createAgentApi(api, dev, 'route-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  await steps.run('member-acts-as-its-agent', 'ui:developer', async () => {
    await openRoute(page, '/my-agents')
    await expect.poll(() => actingAgent(page), { timeout: 30_000 }).toBe(agent.did)
    return 'the console acts as the member\'s own agent'
  })
  await sweep(page, steps, capture, a11y, 'member', 'ui:developer')
  steps.assertChecks()
})

test('route_sweep_admin @firefox', async ({ page, context, steps, capture, a11y, api }) => {
  test.setTimeout(45 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // The frame admin is shared (the MCP tester signs in as it): the suite logs in over the API and never signs out,
  // because a sign-out revokes the account's tokens everywhere.
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  await recordToasts(page)
  await recordNavigation(page)
  await sweep(page, steps, capture, a11y, 'admin', 'ui:admin')
  steps.assertChecks()
})


/** One concrete page, held to the sweep's checks; its diagrams drawn before it is read (bounded, as 51 does). */
async function checkPath(page: Page, steps: Steps, capture: Capture, a11y: (p: Page, l: string, o?: { whole?: boolean }) => Promise<unknown[]>,
  audience: Audience, tier: Tier, step: string, path: string, label: string): Promise<void> {
  let words: WordingHit[] | null = null
  await steps.check(step, tier, async () => {
    const cp = capture.checkpoint()
    const landed = await openRoute(page, path)
    await diagramsDrawn(page)
    const resolved = await resolvedRoute(page)
    const problems: string[] = []
    if (/notfound|not-found|404/i.test(resolved.name)) problems.push(`landed on NotFound (${resolved.path})`)
    if (audience !== 'visitor' && landed.startsWith('/login')) problems.push('bounced to the login form')
    const bare = (x: string) => { try { return decodeURIComponent(x.split('?')[0]) } catch { return x.split('?')[0] } }
    if (bare(landed) !== bare(path)) problems.push(`landed on ${landed}`)
    const keys = await rawKeys(page)
    if (keys.length) problems.push(`raw keys: ${keys.slice(0, 5).join(', ')}`)
    const sci = await sciNumbers(page, sciAuthoredOn(path.split('?')[0]), recordsOn(path.split('?')[0]))
    if (sci.length) problems.push(`numbers in scientific notation: ${sci.slice(0, 5).join(' | ')}`)
    words = await wordingOf(page, label, path.split('?')[0])
    const side = await sideScroll(page)
    if (side > 1) problems.push(`scrolls sideways by ${side}px`)
    const noise = capture.since(cp)
    if (noise.length) problems.push(...noise.slice(0, 6))
    problems.push(...adminProblems(capture, cp, audience))
    await a11y(page, label, { whole: true })
    if (problems.length) throw new Error(problems.join(' | '))
    return 'landed'
  })
  await wordingRow(steps, tier, step, words)
}

/** Fill each source, then check its pages; a route left out (headless, a flag that sends it to a WebGL view) says why. */
async function sweepParamPages(page: Page, steps: Steps, capture: Capture, a11y: (p: Page, l: string, o?: { whole?: boolean }) => Promise<unknown[]>,
  audience: Audience, tier: Tier, sources: ParamSource[], variant = ''): Promise<number> {
  const who = variant ? `${audience}-${variant}` : audience
  await openRoute(page, audience === 'visitor' ? '/login' : '/mission-control')
  const routes = await appRoutes(page, { withParams: true })
  const cfg = await publicConfig(page)
  let n = 0
  for (const src of sources) {
    const info = routes.find((r) => r.path === src.route)
    if (!info) { steps.notMeasured(`params${src.route}`, tier, 'the router no longer has this route'); continue }
    const away = NOT_DRIVEN[src.route] || landsOnNotDriven(info, cfg)
    if (away) { steps.notMeasured(`params${src.route}`, tier, `not opened headless: ${away}`); continue }
    let paths: string[] = []
    const seen: ParamSeen = { found: 0, dropped: [], more: false }
    await steps.check(`params${src.route}`, tier, async () => {
      paths = 'links' in src ? await linkedPaths(page, src.links, src.match, src.cap, seen)
        : await walkedPaths(page, src.start, src.next, src.match, src.cap, seen)
      const of = seen.found > paths.length ? ` of ${seen.found} linked (the cap is ${src.cap})` : ''
      return paths.length ? `${paths.length} page(s)${of}: ${paths.join(', ')}` : 'none'
    })
    // a cap that cuts is a gap in what was measured, said where every gap is counted (2026-10-26: the blueprints' cap of
    // 20 left seven of 27 unswept and nothing said so)
    if (seen.dropped.length) {
      steps.notMeasured(`params${src.route}-past-the-cap`, tier, `${seen.dropped.length} linked page(s) past the cap of ${src.cap}, `
        + `not opened: ${seen.dropped.slice(0, 12).join(', ')}${seen.dropped.length > 12 ? ', ...' : ''}`)
    }
    if (seen.more) {
      steps.notMeasured(`params${src.route}-past-the-cap`, tier, `the walk stopped at its cap of ${src.cap} while the page still `
        + 'offers its next control: the chapters after it were not opened')
    }
    if (!paths.length) {
      steps.notMeasured(`params${src.route}-pages`, tier, 'its source yielded no page (an index with no links to it, or no next control)')
      continue
    }
    for (const e of EXPECTED_REFUSALS.filter((x) => paths.some((p) => x.route.test(p)))) capture.allow(e.call, e.status, e.reason)
    for (const p of paths) {
      await checkPath(page, steps, capture, a11y, audience, tier, `page${p}`, p, `${who}-${p.replace(/^\//, '').replace(/\W+/g, '-')}`)
      n++
    }
  }
  return n
}

/** An agent's public page, for agents the public discovery lists (this frame's own, the first three). */
async function sweepPublicAgents(page: Page, steps: Steps, capture: Capture, a11y: (p: Page, l: string, o?: { whole?: boolean }) => Promise<unknown[]>,
  api: { json: (m: string, p: string, o?: any) => Promise<{ status: number; body: any }> }, who: string): Promise<number> {
  const listed = await api.json('GET', '/api/v1/agent-cards/discover?limit=20')
  const dids = (Array.isArray(listed.body?.items) ? listed.body.items : [])
    .filter((x: any) => x?.is_local !== false && (x?.did || x?.agent_did)).map((x: any) => String(x.did || x.agent_did)).slice(0, 3)
  if (!dids.length) steps.notMeasured('params/explore/agent/:did', 'ui:public', 'the public discovery lists no agent of this frame')
  for (const [i, did] of dids.entries()) {
    await checkPath(page, steps, capture, a11y, 'visitor', 'ui:public', `page/explore/agent#${i + 1}`, `/explore/agent/${encodeURIComponent(did)}`, `${who}-explore-agent-${i + 1}`)
  }
  return dids.length
}

test('route_sweep_visitor_param_pages', async ({ page, steps, capture, a11y, api }) => {
  test.setTimeout(30 * 60_000)
  const n = await sweepParamPages(page, steps, capture, a11y, 'visitor', 'ui:public', VISITOR_PARAM_PAGES)
  const agents = await sweepPublicAgents(page, steps, capture, a11y, api, 'visitor')
  expect(n + agents, 'pages behind a parameter, swept').toBeGreaterThan(0)
  steps.assertChecks()
})

/** The same pages at a phone's width and touch (the phone project): wide tables, code and carousels meet 412 px here. */
test('route_sweep_visitor_param_pages_phone @phone-only', async ({ page, steps, capture, a11y, api }) => {
  test.setTimeout(30 * 60_000)
  const n = await sweepParamPages(page, steps, capture, a11y, 'visitor', 'ui:public', VISITOR_PARAM_PAGES, 'phone')
  const agents = await sweepPublicAgents(page, steps, capture, a11y, api, 'visitor-phone')
  expect(n + agents, 'pages behind a parameter, swept at a phone\'s width').toBeGreaterThan(0)
  steps.assertChecks()
})

test('route_sweep_member_param_pages', async ({ page, context, steps, capture, a11y, api }) => {
  test.setTimeout(20 * 60_000)
  const dev = await registerDeveloper(api, 'sweepparams')
  const agent = await createAgentApi(api, dev, 'param-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const did = encodeURIComponent(agent.did)
  // the member's own agent, on each page that takes one; the rest are opened by the lifecycles that make their objects
  for (const [step, path, label] of [
    ['page/agent/:own', `/agent/${did}`, 'member-agent-own'],
    ['page/agent-profile/:own', `/agent-profile/${did}`, 'member-agent-profile-own'],
    ['page/agent/:own/ci-cd', `/agent/${did}/ci-cd`, 'member-agent-cicd-own'],
  ] as const) {
    await checkPath(page, steps, capture, a11y, 'member', 'ui:developer', step, path, label)
  }
  for (const [route, by] of [['/bundles/:bundleId', '31-bundles'], ['/tutorials/:trackId', '13-tours and the tutorials hub (it opens tracks by script, not links)'],
    ['/pocket/ourchat/:id', '34-ourchat'], ['/organizations/invitations/:token/accept', '05-organizations']] as const) {
    steps.notMeasured(`params${route}`, 'ui:developer', `opened by ${by}, which makes the object it needs`)
  }
  steps.assertChecks()
})
