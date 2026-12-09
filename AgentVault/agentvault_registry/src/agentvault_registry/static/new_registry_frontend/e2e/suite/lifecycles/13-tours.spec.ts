/**
 * The guided tours (§FESUITE; §TOURTRUTH's lesson: drive the tour engine, never re-implement it). A developer with an
 * acting agent opens the Tutorials hub, starts the first tour from its card, then every tour a member may take is walked
 * through the store the overlay itself uses: each step is entered the way the engine enters it, and a step whose anchor
 * the page never showed (and which is not marked optional) is a dangling promise. For the member the operator series is
 * locked, and the hub must show it locked; the frame admin then walks the operator series the same way. Tours that lead
 * into the WebGL views the suite never drives are named as not measured.
 *
 * V0680 80-TK: the tour census of 79-TR (scratchpad/tours79/tour_census.mjs) is this lifecycle's own reading, so a tour
 * that dangles fails a proof rather than a visitor: every step entered, the optional ones the engine skipped named, and a
 * routed step that lands somewhere else than its route fails beside a dangling one. Its controls run last in the member
 * test, through the same walk and the same judgement: four steps are put into the live API Keys tour one at a time and
 * taken out again. A step on a missing anchor and one on a route that redirects must come back named and fail the tour;
 * one on a present anchor must pass; an optional one on a missing anchor must come back skipped. It runs wherever the
 * lifecycles run: the nightly and the release proof, in their shard (scripts/fesuite/run_sharded.py splits the folder).
 */
import fs from 'node:fs'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession, seedVault } from '../support/accounts'
import { adminCredentials } from '../support/env'
import { openRoute, pinia, settle } from '../support/ui'
import { EXPECTED_REFUSALS, NOT_DRIVEN } from '../support/pages'

interface TourFacts { id: string; routes: string[]; admin: boolean; registryFlag: string; regulatorFrame: boolean }

/** The hub's own reading of a switch it has not been told (TutorialHub.vue FLAG_DEFAULT_ON): closed unless said on,
 *  except staking, which is on unless said off. */
const FLAG_DEFAULT_ON: Record<string, boolean> = { fiat_onramp_enabled: false, staking_enabled: true, cockpit_desk_enabled: false }

function tourFiles(): TourFacts[] {
  const dir = path.resolve(process.cwd(), 'src/views/Tutorials/guided/tours')
  return fs.readdirSync(dir).filter((f) => f.endsWith('.tour.ts')).flatMap((f) => {
    const file = fs.readFileSync(path.join(dir, f), 'utf8')
    // V0681 80-RT: a file may export more than one tour (regulator.tour.ts: the visitor's and the officials'; codeChanges.tour.ts: the
    // changes and the Backlog), and each is read on its own: read whole, the officials' lock and the Backlog's routes were the first tour's
    const blocks = file.split(/\nexport const \w+\s*:\s*GuidedTour\s*=\s*/).slice(1)
    return (blocks.length ? blocks : [file]).map((src) => {
      const id = /\bid:\s*'([^']+)'/.exec(src)?.[1] || f
      const routes = [...src.matchAll(/\broute:\s*'([^']+)'/g)].map((m) => m[1])
      const admin = /\brequireAdmin:\s*true/.test(src) || /\brequireFlag:\s*'/.test(src)
      // V0681 80-F1: the tour's own switch, at the tour's indentation; a STEP can name one too (stepFlags.ts: token economics' fiat
      // step), and read anywhere it made the whole tour "not offered" where only that step is
      const registryFlag = /^  requiresRegistryFlag:\s*'([^']+)'/m.exec(src)?.[1] || ''
      const regulatorFrame = /\brequiresRegulatorFrame:\s*true/.test(src)
      return { id, routes, admin, registryFlag, regulatorFrame }
    })
  })
}

const webgl = (route: string) => Object.keys(NOT_DRIVEN).some((r) => route === r || route.startsWith(r + '?') || route.startsWith(r + '/'))

/** V0681 80-RT: does the frame state the role the tour walks (the hub's frameLock.ts rule)? A tour that needs a regulator frame is shown
 *  greyed elsewhere, for everyone, with "This frame is not a regulator". */
const NOT_A_REGULATOR = 'This frame is not a regulator'
function frameAllows(cfg: Record<string, unknown>) {
  return (t: TourFacts) => !t.regulatorFrame || cfg.regulator_role_enabled === true
}

/** Is the tour offered on this registry (its registry switch, read the way the hub reads it)? */
function offeredBy(cfg: Record<string, unknown>) {
  return (t: TourFacts) => !t.registryFlag || (cfg[t.registryFlag] === undefined ? FLAG_DEFAULT_ON[t.registryFlag] === true : cfg[t.registryFlag] === true)
}

/** The deliberate refusals the route sweeps already name, allowed for the pages these tours open. */
function allowRefusalsOf(capture: { allow: (call: RegExp, status: number, reason: string) => void }, tours: TourFacts[]): void {
  for (const e of EXPECTED_REFUSALS.filter((x) => tours.some((t) => t.routes.some((r) => x.route.test(r))))) {
    capture.allow(e.call, e.status, e.reason)
  }
}

interface Walk { walked: string[]; dangling: string[]; late: string[]; skipped: string[]; offRoute: string[] }
interface Injected { at: number; step: Record<string, unknown> }

/** Where the page is, as a route: the hash without '#', its query or a trailing slash. */
const landedOn = (hash: string) => hash.replace(/^#/, '').split('?')[0].replace(/\/+$/, '') || '/'
const onRoute = (landed: string, route: string) => {
  const want = route.split('?')[0].replace(/\/+$/, '') || '/'
  return landed === want || landed.startsWith(want + '/')
}

/** Walk one tour through the store the overlay uses and read every step it enters (V0680 80-TK: the census of 79-TR,
 *  scratchpad/tours79/tour_census.mjs, as the lifecycle's own reading). A step whose anchor the page never showed (and
 *  which is not optional) is dangling; one the engine skipped is named (only an optional step whose anchor is absent is
 *  skipped, tourStore._skipOptional); a routed step that lands somewhere else than its route is off its route. `inject`
 *  puts control steps into the live tour and takes them out again before the tour ends: the engine walks the registry's
 *  own tour object, so a step left in would be in every later walk of that tour on this page. */
async function walk(page: Page, t: TourFacts, actingAgent: boolean, inject: Injected[] = []): Promise<Walk> {
  await openRoute(page, '/tutorials')
  await pinia(page, 'guidedTour', (s: any, id: string) => s.start(id), t.id)
  if (inject.length) {
    // the steps array is kept on the page: the tour's last Next ends it (tour = null), and the cleanup must still find it
    await pinia(page, 'guidedTour', (s: any, inj: Injected[]) => {
      ;(window as any).__tkTourSteps = s.tour.steps
      for (const k of inj) s.tour.steps.splice(k.at, 0, k.step)
    }, inject)
  }
  const out: Walk = { walked: [], dangling: [], late: [], skipped: [], offRoute: [] }
  try {
    const ids: string[] = await pinia(page, 'guidedTour', (s: any) => (s.tour?.steps || []).map((x: any) => x.id))
    let prev = -1
    for (let i = 0; i < 80; i++) {
      // wait until the engine has entered the step (it navigates, then hunts for the anchor)
      await expect.poll(() => pinia(page, 'guidedTour', (s: any) => !s.isPreparing), { timeout: 20_000 }).toBe(true)
      const st = await pinia(page, 'guidedTour', (s: any) => ({
        active: !!s.isActive, index: s.stepIndex as number, id: s.currentStep?.id || '', optional: !!s.currentStep?.optional,
        anchor: s.currentStep?.anchor || '', missing: !!s.anchorMissing, needsAgent: !!s.needsAgent,
        cta: (s.currentStep?.cta?.do as string) || '', route: (s.currentStep?.route as string) || '', hash: location.hash,
      }))
      if (!st.active) break
      out.walked.push(st.id)
      for (let k = prev + 1; k < st.index; k++) out.skipped.push(ids[k] || `#${k}`)
      prev = st.index
      if (st.route && !onRoute(landedOn(st.hash), st.route)) out.offRoute.push(`${st.id}: routes to ${st.route}, landed on ${landedOn(st.hash)}`)
      if (st.needsAgent) out.dangling.push(actingAgent ? `${st.id}: needs an agent although one acts` : `${st.id}: an operator step needs an acting agent`)
      else if (st.missing && !st.optional && !st.anchor) {
        // an anchorless step reads missing when the engine did not land on its route (tourStore._enterStep: a redirect
        // or a refusal shows the explanation centred): a landing failure, named once
        if (!out.offRoute.some((x) => x.startsWith(`${st.id}:`))) out.offRoute.push(`${st.id}: the engine did not land on ${st.route || 'its page'}`)
      } else if (st.missing && !st.optional) {
        // The engine blocks only briefly (1.2-2.5 s), shows the step's text, and keeps looking for the step's whole
        // budget, snapping the spotlight on when the element arrives; a person reads meanwhile. Late is named,
        // never-anchored is dangling.
        const t0 = Date.now()
        const arrived = await expect.poll(() => pinia(page, 'guidedTour', (s: any, idx: number) => s.stepIndex === idx && !s.anchorMissing, st.index),
          { timeout: 10_000 }).toBe(true).then(() => true, () => false)
        if (arrived) out.late.push(`${st.id} (+${Date.now() - t0} ms)`)
        else out.dangling.push(`${st.id} (anchor ${st.anchor})`)
      }
      // forward the way the coach card's own button goes (GuidedTour.vue onCta): a call to action presses the anchored
      // control (opens the form, switches the tab) before the next stop, which lives behind it
      if (st.cta === 'click-anchor') await pinia(page, 'guidedTour', (s: any) => s.clickAnchorThenNext())
      else if (st.cta === 'open-runner') break  // the step leaves the tour for a track runner: the walk ends here
      else await pinia(page, 'guidedTour', (s: any) => s.next())
    }
  } finally {
    if (inject.length) {
      await pinia(page, 'guidedTour', (_s: any, gone: string[]) => {
        const steps = (window as any).__tkTourSteps
        if (steps) for (let i = steps.length - 1; i >= 0; i--) if (gone.includes(steps[i].id)) steps.splice(i, 1)
        delete (window as any).__tkTourSteps
      }, inject.map((k) => String(k.step.id)))
    }
    await pinia(page, 'guidedTour', (s: any) => s.isActive && s.end())
    await settle(page)
  }
  return out
}

/** The judgement of one walk: every step entered, none dangling, every routed step on its route. Throws naming the steps. */
function judge(t: TourFacts, w: Walk): void {
  expect(w.walked.length, `tour ${t.id}: the engine entered no step`).toBeGreaterThan(0)
  expect(w.dangling, `tour ${t.id}: steps the page never anchored`).toEqual([])
  expect(w.offRoute, `tour ${t.id}: steps that landed off their route`).toEqual([])
}

/** One tour, walked and judged. */
async function walkTour(page: Page, t: TourFacts, actingAgent: boolean): Promise<string> {
  const w = await walk(page, t, actingAgent)
  judge(t, w)
  return `${w.walked.length} step(s), every anchor found, every route reached` +
    `${w.skipped.length ? `; skipped (optional, absent): ${w.skipped.join(', ')}` : ''}${w.late.length ? `; late: ${w.late.join(', ')}` : ''}`
}

test('guided_tours_walk_clean', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const dev = await registerDeveloper(api, 'tourdev')
  const a = await createAgentApi(api, dev, 'tour-a')
  await seedSession(context, dev.token)
  await seedVault(context, api, dev, [a])
  await seedActiveAgent(context, a.did)
  // a tour visits pages that read optional resources; the page-clean row judges each of them on its own run
  capture.allowConsole(/\[guidedTour\]/, 'the tour engine reports a step it could not anchor; the step rows judge it')

  const all = tourFiles()
  const cfg: Record<string, unknown> = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const offered = offeredBy(cfg)
  for (const t of all.filter((t) => !t.admin && !offered(t))) {
    steps.notMeasured(`tour-${t.id}`, 'ui:developer', `not offered on this registry: ${t.registryFlag} is off (the hub shows no card for it)`)
  }
  // V0681 80-RT: a member's tour that walks a frame's role (the public regulator page's) is greyed where the frame does not state it
  const frameOk = frameAllows(cfg)
  const memberGreyed = all.filter((t) => !t.admin && offered(t) && !frameOk(t))
  const runnable = all.filter((t) => !t.admin && !t.routes.some(webgl) && offered(t) && frameOk(t))
  // the tours visit pages whose deliberate refusals the route sweeps already name (the solvency card's 404 on /agora where
  // the card is off); the same allowance here, scoped to the pages these tours open
  allowRefusalsOf(capture, runnable)
  for (const t of all.filter((t) => !t.admin && t.routes.some(webgl))) {
    steps.notMeasured(`tour-${t.id}`, 'ui:developer', `leads into a WebGL view the suite never drives headless (${t.routes.filter(webgl).join(', ')})`)
  }

  await steps.run('the-hub-starts-a-tour', 'ui:developer', async () => {
    await openRoute(page, '/tutorials')
    const cards = page.locator('.th-tour-card:not([disabled])')
    expect(await cards.count(), 'the hub offers tours').toBeGreaterThan(5)
    await cards.first().click()
    await expect.poll(() => pinia(page, 'guidedTour', (s: any) => !!s.isActive), { message: 'the card starts its tour' }).toBe(true)
    await pinia(page, 'guidedTour', (s: any) => s.end())
    return `${await cards.count()} tour card(s); the first one starts`
  })

  // The operator series is locked for a member: every one of its cards is shown, disabled, with its lock label, and a
  // press starts nothing. The frame admin walks the series in guided_tours_operator_series_walk_clean below.
  const opOffered = all.filter((t) => t.admin && offered(t))
  if (opOffered.length) {
    await steps.check('operator-series-locked-for-a-member', 'ui:developer', async () => {
      await openRoute(page, '/tutorials')
      const locked = page.locator('.th-tour-card.tour-card--locked')
      // the operator series, and a member's tour the frame greys (80-RT)
      await expect.poll(() => locked.count(), { message: 'the hub shows the operator series locked' }).toBe(opOffered.length + memberGreyed.length)
      const n = await locked.count()
      for (let i = 0; i < n; i++) {
        await expect(locked.nth(i), 'a locked card is disabled').toBeDisabled()
        // a card the person's lock holds names what it needs; one the frame greys says the frame is not a regulator (80-RT)
        await expect(locked.nth(i), 'a locked card names what it needs').toContainText(/Requires |This frame is not a regulator/)
      }
      await locked.first().click({ force: true })
      await settle(page)
      expect(await pinia(page, 'guidedTour', (s: any) => !!s.isActive), 'a locked card starts no tour').toBe(false)
      return `${n} card(s) locked (${opOffered.length} of the operator series` +
        `${memberGreyed.length ? `, ${memberGreyed.length} greyed by the frame` : ''}), each with its lock label; a press starts nothing`
    })
  }

  for (const t of memberGreyed) {
    await steps.check(`tour-${t.id}`, 'ui:developer', async () => {
      await openRoute(page, '/tutorials')
      const card = page.locator(`.th-tour-card[data-tour-card="${t.id}"]`)
      await expect(card, 'the frame greys the card').toBeDisabled()
      await expect(card, 'the card says why').toContainText(NOT_A_REGULATOR)
      await card.click({ force: true })
      await settle(page)
      expect(await pinia(page, 'guidedTour', (s: any) => !!s.isActive), 'a greyed card starts no tour').toBe(false)
      return `greyed on this frame (regulator_role_enabled is not true): "${NOT_A_REGULATOR}", and a press starts nothing`
    })
  }

  for (const t of runnable) {
    await steps.check(`tour-${t.id}`, 'ui:developer', () => walkTour(page, t, true))
  }

  // V0680 80-TK: the census's controls (79-TR's TR_CONTROL), through the same walk the tours above were judged by, so a
  // tour that dangles provably fails this lifecycle with its step named. Each control is a step put into the live API
  // Keys tour after its first step and taken out again before the tour ends; they run after every real tour.
  const ctl = runnable.find((t) => t.id === 'api-keys')
  const control = (id: string, more: Record<string, unknown>): Injected[] =>
    [{ at: 1, step: { id, title: 'control', body: 'control', placement: 'bottom', ...more } }]
  if (!ctl) {
    steps.notMeasured('census-controls', 'ui:developer', 'the API Keys tour is not offered here: the controls are put into it')
  } else {
    await steps.check('census-control-a-missing-anchor-is-named', 'ui:developer', async () => {
      const w = await walk(page, ctl, true, control('tk-control-missing', { anchor: 'tk-control-missing', route: '/api-keys' }))
      expect(w.walked, 'the walk entered the control step').toContain('tk-control-missing')
      expect(w.dangling, 'the walk names the step on an anchor no page has, and only that step').toEqual(['tk-control-missing (anchor tk-control-missing)'])
      // and the judgement every real tour gets refuses it, naming the step
      expect(() => judge(ctl, w), 'the judgement fails the tour').toThrow(/tk-control-missing/)
      return 'a step on an anchor no page has is named dangling, and the judgement fails the tour with it'
    })
    await steps.check('census-control-a-present-anchor-is-found', 'ui:developer', async () => {
      const w = await walk(page, ctl, true, control('tk-control-present', { anchor: 'key-list', route: '/api-keys' }))
      expect(w.walked, 'the walk entered the control step').toContain('tk-control-present')
      expect(w.dangling, 'a step on an anchor the page has is not dangling').toEqual([])
      judge(ctl, w)
      return 'a step on an anchor the page has is found, and the tour passes'
    })
    await steps.check('census-control-an-optional-absent-step-is-skipped', 'ui:developer', async () => {
      // an optional step whose anchor is absent is skipped by the engine (tourStore._skipOptional) and named, never failed
      const w = await walk(page, ctl, true, control('tk-control-optional', { anchor: 'tk-control-optional', optional: true, route: '/api-keys' }))
      expect(w.skipped, 'the walk names the optional step the engine skipped').toEqual(['tk-control-optional'])
      expect(w.walked, 'the engine never stops on it').not.toContain('tk-control-optional')
      judge(ctl, w)
      return 'an optional step on an absent anchor is skipped and named, and the tour passes'
    })
    await steps.check('census-control-a-redirected-route-is-named', 'ui:developer', async () => {
      // /token-economy redirects to /units-and-fees (router/index.ts): a step routed there lands somewhere else
      const w = await walk(page, ctl, true, control('tk-control-route', { route: '/token-economy' }))
      expect(w.walked, 'the walk entered the control step').toContain('tk-control-route')
      expect(w.offRoute, 'the walk names the step that landed off its route').toEqual(['tk-control-route: routes to /token-economy, landed on /units-and-fees'])
      expect(() => judge(ctl, w), 'the judgement fails the tour').toThrow(/tk-control-route/)
      return 'a step whose route lands elsewhere is named, and the judgement fails the tour with it'
    })
    await steps.check('census-controls-leave-the-tour-as-it-was', 'ui:developer', async () => {
      const w = await walk(page, ctl, true)
      expect(w.walked.filter((id) => id.startsWith('tk-control-')), 'no control step stays in the tour').toEqual([])
      expect(w.dangling).toEqual([])
      return `the API Keys tour walks clean again, ${w.walked.length} step(s)`
    })
  }
  steps.assertChecks()
})

test('guided_tours_operator_series_walk_clean', async ({ page, context, steps, api, capture }) => {
  test.setTimeout(10 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('operator-series', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // The admin is SHARED (the MCP tester signs in as it): logged in over the API, never signed out, never changed. A tour
  // presses only what its own call to action presses (an "Open ..." tab or panel), never a form's submit.
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  capture.allowConsole(/\[guidedTour\]/, 'the tour engine reports a step it could not anchor; the step rows judge it')

  const all = tourFiles()
  const cfg: Record<string, unknown> = (await api.json('GET', '/api/v1/public/registry-config')).body || {}
  const offered = offeredBy(cfg)
  for (const t of all.filter((t) => t.admin && !offered(t))) {
    steps.notMeasured(`tour-${t.id}`, 'ui:admin', `not offered on this registry: ${t.registryFlag} is off (the hub shows no card for it)`)
  }
  const ops = all.filter((t) => t.admin && offered(t))
  for (const t of ops.filter((t) => t.routes.some(webgl))) {
    steps.notMeasured(`tour-${t.id}`, 'ui:admin', `leads into a WebGL view the suite never drives headless (${t.routes.filter(webgl).join(', ')})`)
  }
  // V0681 80-RT: a tour that walks the regulator role is greyed for the admin too where the frame does not state the role
  const frameOk = frameAllows(cfg)
  const greyed = ops.filter((t) => !frameOk(t))
  const memberGreyed = all.filter((t) => !t.admin && offered(t) && !frameOk(t))   // greyed for the admin too, in the members' section
  const runnable = ops.filter((t) => !t.routes.some(webgl) && frameOk(t))
  allowRefusalsOf(capture, runnable)

  await steps.run('the-hub-unlocks-the-operator-series', 'ui:admin', async () => {
    await openRoute(page, '/tutorials')
    // the hub knows it is an admin once the restored session's profile has loaded (the auth store's user)
    await expect.poll(() => pinia<boolean>(page, 'auth', (st: any) => !!st.user && !!st.isAdmin), { message: 'the console knows the admin' }).toBe(true)
    await expect.poll(() => page.locator('.th-tour-card.tour-card--locked').count(), { message: 'no operator card stays locked for the admin but the ones the frame greys' }).toBe(greyed.length + memberGreyed.length)
    return `${ops.length} operator tour(s) offered, none locked for the admin` +
      (greyed.length + memberGreyed.length ? `; greyed by the frame: ${[...greyed, ...memberGreyed].map((t) => t.id).join(', ')}` : '')
  })

  for (const t of greyed) {
    await steps.check(`tour-${t.id}`, 'ui:admin', async () => {
      const card = page.locator(`.th-tour-card[data-tour-card="${t.id}"]`)
      await expect(card, 'the frame greys the card').toBeDisabled()
      await expect(card, 'the card says why').toContainText(NOT_A_REGULATOR)
      await card.click({ force: true })
      await settle(page)
      expect(await pinia(page, 'guidedTour', (s: any) => !!s.isActive), 'a greyed card starts no tour').toBe(false)
      return `greyed on this frame (regulator_role_enabled is not true): "${NOT_A_REGULATOR}", and a press starts nothing`
    })
  }

  for (const t of runnable) {
    await steps.check(`tour-${t.id}`, 'ui:admin', () => walkTour(page, t, false))
  }
  steps.assertChecks()
})
