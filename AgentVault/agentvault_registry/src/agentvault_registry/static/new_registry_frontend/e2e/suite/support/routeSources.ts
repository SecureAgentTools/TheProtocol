/**
 * Where the sweeps find their pages beyond the router's own list (§FESUITE): the views a route keeps behind a query tab,
 * and the pages behind a route parameter, each filled the way a person reaches it. Shared by the route sweep and the
 * camera (sweeps/shots), so both walk the same pages. Moved out of sweeps/routes.spec.ts unchanged, 2026-10-13.
 */
import { expect, type Page } from '@playwright/test'
import { currentRoute, openRoute, settle } from './ui'

/**
 * Views a route keeps behind a query tab. A sweep never clicks, so it opens their URLs, each as a page of its own: the
 * Senate floor opens on Staking where staking is on (on Governance where it is off, and the Staking tab is absent there,
 * from V0564; agentvault2-33), and its governance and federation tabs (V0557's federal ballot panel) render only
 * there; fes-20261003T085522Z-1f15 swept /senate and never saw the panel. `shows` is the selected tab's label (the sweep
 * runs in English): a query the view ignored would sweep the default tab twice. `counts` names what the tab holds.
 */
export const TAB_VIEWS: Record<string, Array<{ tab: string; shows: RegExp; counts?: [string, string] }>> = {
  '/senate': [
    { tab: 'governance', shows: /governance/i },
    { tab: 'federation', shows: /federation/i, counts: ['[data-testid="fed-ballot-panel"]', 'ballot panel(s)'] },
  ],
}

/**
 * Pages behind a route parameter (§FESUITE, 2026-10-03). The router's list holds `/docs/:chapter?`, `/legal/:page`,
 * `/blueprints/:id` and more, and the sweep above opens paths only, so none of them was ever swept, not even `/docs`
 * itself (an optional parameter is still a parameter): the agent profile's Skills tab asked a route no router defines on
 * every load for two months, unseen. Each is filled the way a person reaches it: the pages an index links to, the
 * chapters a docs page's own "next" control walks, the agents the public discovery lists, the member's own agent;
 * capped per route. The same checks as every page. A source that yields nothing is NOT MEASURED, with why.
 */
export type ParamSource = { route: string; cap: number; match: RegExp } & ({ links: string[] } | { start: string; next: string })
/** What a source found beyond what it opens (2026-10-26): a cap that cuts says so, or a capped route reads as whole. */
export interface ParamSeen { found: number; dropped: string[]; more: boolean }
export const VISITOR_PARAM_PAGES: ParamSource[] = [
  { route: '/docs/:chapter?', start: '/docs', next: '.orc-chapter-next', match: /^\/docs(\/[^/?#]+)?$/, cap: 40 },
  { route: '/operator-docs/:section?', start: '/operator-docs', next: '.opd-chapter-next', match: /^\/operator-docs(\/[^/?#]+)?$/, cap: 40 },
  { route: '/legal/:page', links: ['/contact', '/pricing'], match: /^\/legal\/[^/?#]+$/, cap: 20 },
  // every blueprint: 27 on V0643 (28 with CAIRN) against a cap of 20, so seven were never swept and their wording never
  // read (V0643's console proof, fes-20261026T094814Z-723a, reported 20 page(s) with no word of the seven)
  { route: '/blueprints/:id', links: ['/blueprints'], match: /^\/blueprints\/[^/?#]+$/, cap: 60 },
  // the journal stays a sample of 10 of its 50 posts, said as a NOT MEASURED row: every post opened once (V0643 + journal
  // 52's preview, fes-20261026T132440Z-ef5f, both screens) found 22 reds beyond wording on forty never-swept old posts
  // (colour contrast on ten, /static/blog/license-drift-monitor.png 404 on sixteen-passes-three-days-one-restart-loop)
  // and wording on 25, reported to their owners; the cap rises once those are fixed or decided
  { route: '/blog/:slug?', links: ['/blog'], match: /^\/blog(\/[^/?#]+)?$/, cap: 10 },
  { route: '/compliance/doc/:slug', links: ['/compliance'], match: /^\/compliance\/doc\/[^/?#]+$/, cap: 20 },
]

/** The pages the site's own pages link to under a route (as hash paths: the console routes on the hash), in order. */
export async function linkedPaths(page: Page, indexes: string[], match: RegExp, cap: number, seen?: ParamSeen): Promise<string[]> {
  const out: string[] = []
  for (const index of indexes) {
    if (match.test(index)) out.push(index)
    await openRoute(page, index)
    const hashes = await page.evaluate(() => Array.from(document.querySelectorAll('a[href]'))
      .map((a) => { try { return new URL((a as HTMLAnchorElement).href, location.href).hash } catch { return '' } }))
    for (const h of hashes) {
      const p = h.replace(/^#/, '').split('?')[0].split('#')[0]
      if (match.test(p) && !out.includes(p)) out.push(p)
    }
  }
  if (seen) { seen.found = out.length; seen.dropped = out.slice(cap) }
  return out.slice(0, cap)
}

/** The chapters a docs page's own "next" control walks, from its start (the console decides the set, as 51 reads it). */
export async function walkedPaths(page: Page, start: string, next: string, match: RegExp, cap: number, seen?: ParamSeen): Promise<string[]> {
  const out: string[] = []
  await openRoute(page, start)
  let i = 0
  for (; i < cap; i++) {
    await settle(page)
    // a chapter's diagrams are drawn after it settles: pressing next mid-draw leaves mermaid measuring a page that is
    // going, and it logs "translate(undefined, NaN)" (one flaky phone run, fes-20261003T125647Z-7c67). Wait, bounded.
    await diagramsDrawn(page)
    const here = await currentRoute(page)
    if (match.test(here) && !out.includes(here)) out.push(here)
    const control = page.locator(next).first()
    if (!(await control.count())) break
    await control.click()
    await expect.poll(() => currentRoute(page), { timeout: 15_000 }).not.toBe(here)
  }
  // stopped by the cap while the page still offers its next control: more chapters follow, unopened
  if (seen) { seen.found = out.length; seen.more = i >= cap && (await page.locator(next).first().count()) > 0 }
  return out
}

/** Every mermaid diagram on a docs page drawn (each marked data-processed), bounded: a page with none returns at once. */
export async function diagramsDrawn(page: Page): Promise<void> {
  await page.waitForFunction(() => Array.from(document.querySelectorAll('.orc-mermaid, .opd-mermaid'))
    .every((n) => n.getAttribute('data-processed') === 'true'), undefined, { timeout: 20_000 }).catch(() => {})
}
