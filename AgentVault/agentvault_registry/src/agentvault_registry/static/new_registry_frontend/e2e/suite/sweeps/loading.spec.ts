/**
 * A page that is still reading says so; it never claims "empty" before its read came back (§FESUITE, 2026-10-03). PART 1
 * holds the rule from both sides: a zero is a claim, and a first-run card claims 0 agents only after its OWN read. Each
 * page is opened while every API answer is held HOLD_MS (the browser waits; nothing is changed), read at LOOK_MS, then
 * read again once every answer has landed and the console settled:
 *   - an empty-state sentence ("No agents yet", "Nothing here", "You have no ...") on the first read that is gone on the
 *     second is a false claim, made while the answer was still out. Fails the row;
 *   - a figure that read "0" on the first read and another number on the second, in the same place, is a zero the page
 *     showed before it knew. Named in the row (a skeleton or a dash says "not known yet"; a 0 says "none");
 *   - an empty-state sentence on both reads is the page's honest answer (the account has none), and is not judged.
 * Visitors, a member with one agent, and the frame admin (whose sandbox account holds real lists) are each swept, so an
 * empty claim is falsifiable wherever the account has something. A sweep never clicks.
 */
import fs from 'node:fs'
import type { Page, Route } from '@playwright/test'
import { test, expect } from '../support/fixtures'
import type { Steps, Tier } from '../support/steps'
import type { Capture } from '../support/capture'
import { createAgentApi, registerDeveloper, seedActiveAgent, seedSession } from '../support/accounts'
import { BASE_URL, adminCredentials } from '../support/env'
import { currentRoute, hashTo, openRoute, settle } from '../support/ui'
import { EMPTY_CLAIM, EMPTY_MAX, EXPECTED_REFUSALS, NOT_DRIVEN, OFF_CLAIM, OFF_MAX, OWNED_ELSEWHERE, REGISTRY_CALL, appRoutes, audienceOf, landsOnNotDriven, publicConfig, type Audience } from '../support/pages'

/** How long each API answer is held, and when the first read is taken. */
const HOLD_MS = 3000
const LOOK_MS = 1500
const QUIET: Record<Audience, string> = { visitor: '/contact', member: '/api-keys', admin: '/api-keys' }
/** A run may take some pages only (FESUITE_LOADING_ONLY, a regex on the route path). */
const ONLY = process.env.FESUITE_LOADING_ONLY ? new RegExp(process.env.FESUITE_LOADING_ONLY) : null

/** The sentences a page says when it has nothing to show: one list, shared with the failing-reads sweep. */
const EMPTY = EMPTY_CLAIM

interface Node { text: string; at: string }
interface Finding { audience: Audience; page: string; claims: string[]; zeros: string[]; offs: string[] }

/** Every visible text node of the page, each with a short path to where it stands (to match a figure across reads); the
 *  header strip, the ticker and the re-consent notice are their lifecycles' to judge (support/pages.ts OWNED_ELSEWHERE). */
async function readPage(page: Page): Promise<Node[]> {
  // read up to OFF_MAX (an "off" often explains itself); an empty claim still counts only up to EMPTY_MAX
  return page.evaluate(([max, owned]) => {
    const out: Array<{ text: string; at: string }> = []
    const where = (el: Element): string => {
      const parts: string[] = []
      for (let e: Element | null = el, i = 0; e && e !== document.body && i < 7; e = e.parentElement, i++) {
        const p = e.parentElement
        const nth = p ? Array.from(p.children).filter((c) => c.tagName === e!.tagName).indexOf(e) + 1 : 1
        parts.unshift(`${e.tagName.toLowerCase()}:${nth}`)
      }
      return parts.join('>')
    }
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').replace(/\s+/g, ' ').trim()
      if (!t || t.length > max) continue
      const el = n.parentElement
      // a toast is a notice about something that happened (often on the page before), not this page's claim
      if (!el || el.closest('script, style, noscript, [aria-hidden="true"], [data-testid="toast"]') || el.closest(owned)) continue
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) continue
      out.push({ text: t, at: where(el) })
    }
    return out
  }, [OFF_MAX, OWNED_ELSEWHERE] as const)
}

/** Every API answer held HOLD_MS while `on`; the number of answers still held. */
function holder(origin: string) {
  const state = { on: false, inflight: 0, held: 0 }
  // every call the registry answers, not only its API (support/pages.ts REGISTRY_CALL)
  const match = (u: URL) => u.origin === origin && REGISTRY_CALL.test(u.pathname)
  const handler = async (route: Route) => {
    if (!state.on) return route.fallback()
    state.held += 1
    state.inflight += 1
    try {
      await new Promise((r) => setTimeout(r, HOLD_MS))
      await route.fallback()
    } catch { /* the page went away: nothing to answer */ } finally {
      state.inflight -= 1
    }
  }
  return { state, match, handler }
}

async function loadingSweep(page: Page, steps: Steps, capture: Capture, audience: Audience, tier: Tier, findings: Finding[]): Promise<void> {
  await openRoute(page, audience === 'visitor' ? '/login' : '/mission-control')
  const all = await appRoutes(page)
  const cfg = await publicConfig(page)
  const quiet = QUIET[audience]
  const driven = all.filter((r) => audienceOf(r) === audience).filter((r) => {
    if (NOT_DRIVEN[r.path]) { steps.notMeasured(`loading${r.path}`, tier, `not opened headless: ${NOT_DRIVEN[r.path]}`); return false }
    const away = landsOnNotDriven(r, cfg)
    if (away) { steps.notMeasured(`loading${r.path}`, tier, `not opened headless: ${away}`); return false }
    if (r.path === quiet) { steps.notMeasured(`loading${r.path}`, tier, 'the sweep\'s quiet page'); return false }
    return true
  })
  if (ONLY) {
    const out = driven.filter((r) => !ONLY.test(r.path))
    if (out.length) steps.notMeasured('loading-others', tier, `${out.length} page(s) left out by FESUITE_LOADING_ONLY=${ONLY.source}`)
    driven.splice(0, driven.length, ...driven.filter((r) => ONLY.test(r.path)))
  }
  if (!driven.length) {
    // a filter that leaves this audience no page measured nothing here: say so, and do not fail the sweep's own check
    steps.notMeasured('loading-pages', tier, `no page of this audience in this run${ONLY ? ` (FESUITE_LOADING_ONLY=${ONLY.source})` : ''}`)
    return
  }
  const h = holder(new URL(BASE_URL).origin)
  await page.route(h.match, h.handler)
  let looked = 0
  let claimsTotal = 0
  let offsTotal = 0
  try {
    for (const r of driven) {
      // a refusal the page earns by design is the route sweep's business (support/pages.ts EXPECTED_REFUSALS)
      for (const e of EXPECTED_REFUSALS.filter((x) => x.route.test(r.path))) capture.allow(e.call, e.status, e.reason)
      await steps.check(`loading${r.path}`, tier, async () => {
        if ((await currentRoute(page)) !== quiet) await openRoute(page, quiet)
        h.state.held = 0
        h.state.on = true
        let first: Node[] = []
        let at = ''
        try {
          at = await hashTo(page, r.path)
          await page.waitForTimeout(LOOK_MS)
          first = await readPage(page)
        } finally {
          h.state.on = false
        }
        const asked = h.state.held
        const until = Date.now() + HOLD_MS + 8000
        while (h.state.inflight > 0 && Date.now() < until) await page.waitForTimeout(100)
        await settle(page)
        await page.waitForTimeout(800)
        const second = await readPage(page)
        if (at !== r.path) return `landed on ${at}: not judged`
        if (!asked) return 'asked nothing in its first moment: nothing to judge'
        looked += 1
        const after = new Set(second.map((n) => n.text))
        const claims = [...new Set(first.filter((n) => n.text.length <= EMPTY_MAX && EMPTY.test(n.text) && !after.has(n.text)).map((n) => n.text))]
        // §FESUITE (2026-10-04): an "off" said before the read came back states the registry's posture from no answer
        const offs = [...new Set(first.filter((n) => OFF_CLAIM.test(n.text) && !after.has(n.text)).map((n) => n.text))]
        const now = new Map(second.map((n) => [n.at, n.text]))
        const zeros = first.filter((n) => /^0(?:\s|$)/.test(n.text) && now.has(n.at) && /^\d/.test(now.get(n.at)!) && now.get(n.at) !== n.text)
          .map((n) => `"${n.text}" became "${now.get(n.at)}"`)
        if (claims.length || zeros.length || offs.length) findings.push({ audience, page: r.path, claims, zeros, offs })
        claimsTotal += claims.length
        offsTotal += offs.length
        const said = `${asked} answer(s) held ${HOLD_MS} ms, read at ${LOOK_MS} ms and after${zeros.length ? `; a 0 shown before it knew: ${zeros.slice(0, 3).join(', ')}` : ''}`
        if (claims.length || offs.length) {
          throw new Error([
            ...(claims.length ? [`claimed empty while its read was out: ${claims.slice(0, 3).map((c) => `"${c}"`).join(', ')}`] : []),
            ...(offs.length ? [`said "off" while its read was out: ${offs.slice(0, 3).map((c) => `"${c.slice(0, 160)}"`).join(', ')}`] : []),
          ].join('; ') + ` (gone once the answers landed) | ${said}`)
        }
        return said
      })
    }
  } finally {
    h.state.on = false
    // let every answer still held land before the interception goes: a request left paused when the route is removed
    // fails as net::ERR_FAILED at the page's close, and reads as the page's transport failure (V0565, member pass)
    const until = Date.now() + HOLD_MS + 5000
    while (h.state.inflight > 0 && Date.now() < until) await page.waitForTimeout(100)
    await page.unroute(h.match, h.handler)
  }
  await steps.run('the-held-pages-were-read', tier, async () => {
    expect(looked, 'pages read while their answers were held').toBeGreaterThan(0)
    return `${looked} page(s) read while their answers were held; ${claimsTotal} empty claim(s) and ${offsTotal} "off" claim(s) made too early`
  })
}

function writeFindings(findings: Finding[]): void {
  fs.writeFileSync(test.info().outputPath('loading.json'), JSON.stringify(findings, null, 2) + '\n')
}

test('loading_sweep_visitor', async ({ page, steps, capture }) => {
  test.setTimeout(30 * 60_000)
  const findings: Finding[] = []
  try { await loadingSweep(page, steps, capture, 'visitor', 'ui:public', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})

test('loading_sweep_member', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  const dev = await registerDeveloper(api, 'loadmember')
  const agent = await createAgentApi(api, dev, 'loading-sweep')
  await seedSession(context, dev.token)
  await seedActiveAgent(context, agent.did)
  const findings: Finding[] = []
  try { await loadingSweep(page, steps, capture, 'member', 'ui:developer', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})

test('loading_sweep_admin', async ({ page, context, steps, capture, api }) => {
  test.setTimeout(45 * 60_000)
  const admin = adminCredentials()
  if (!admin) {
    steps.notMeasured('admin-pages', 'ui:admin', 'no admin credentials were given to this run (FESUITE_ADMIN_EMAIL)')
    test.skip(true, 'no admin credentials')
  }
  // The frame admin is shared (the MCP tester signs in as it): logged in over the API, never signed out.
  const token = await api.login(admin!.email, admin!.password)
  await seedSession(context, token)
  const findings: Finding[] = []
  try { await loadingSweep(page, steps, capture, 'admin', 'ui:admin', findings) } finally { writeFindings(findings) }
  steps.assertChecks()
})
