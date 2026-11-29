/**
 * V0674 74-AC (Guild gwo_a73da326bb194d653e9a143b), layer 1 of sessionlogs2026/PLAN_2026-11-13_NO_ADMIN_CALLS_FOR_NON_ADMINS.md: the member and visitor
 * sweeps FAIL a page that asks an admin route.
 *
 * Why: CrowdSec's http-probing bans an address after ten answers of 400, 403 or 404 on non-static paths in its window, so a console page that fires admin calls
 * for a member or a visitor can ban a real person (it banned him before). V0662 built layers 2 and 3 (the client guard that refuses such a call locally and the
 * source test); this is the instrument that catches what both miss, on every proof.
 *
 * A page ASKS an admin route two ways, and the sweep reads both:
 *   - sent: a request of ours to /api/v1/admin/... left the browser (the guard did not know the route, or the page went round the client with fetch);
 *   - guard: the client's own guard refused it ("[admin guard] not sent: GET /admin/x needs admin_y ...", a console warning) and nothing reached the network. The
 *     page still asked, and a registry without the guard would have answered 403: so the guard's warning is the page's defect, named.
 * The guard warns ONCE per route for the life of the page's JavaScript, and a sweep changes pages by hash without reloading, so the guard half names the FIRST page
 * that asks each route; the sent half names every page.
 *
 * The 4xx half of the order (any 400, 403 or 404 from a non-static path) is Capture.since(): every refused call of ours is a finding unless an allowance names it
 * (EXPECTED_REFUSALS in support/pages.ts, each with its reason). This module is the other half, the admin routes. Pure, no browser: the capture and an offline
 * test (src/e2eSuite/adminCalls.test.ts) import the same code.
 */

/** The admin routes: everything under /api/v1/admin (the client's baseURL adds /api/v1 to the paths the views write). */
export const ADMIN_PATH = /^\/api\/v\d+\/admin(?:\/|$)/

/** The line the client guard prints once per refused route (services/api/adminGuard.ts::noteRefusal). */
export const GUARD_WARNING = /^\[admin guard\] not sent: ([A-Za-z]+) (\S+) needs /

/** An admin route a page of a visitor or a member may ask, named with its reason. `sample` is one call the entry names ("METHOD /api/v1/admin/..."): the unit
 *  test holds it to the registry's own rule (services/api/adminRoutes.generated.json), so an entry can never hide a route that really needs an admin flag. */
export interface OpenAdminCall { route: RegExp; call: RegExp; sample: string; reason: string }

/**
 * The admin routes a page of a visitor or a member may ask, each with its reason. Short on purpose: a page that asks an admin route the account cannot call is a
 * defect (a refused call that counts toward a CrowdSec ban), and the answer is to guard the page, not to list it here. An entry names the page it is for (route)
 * and the call. Only what a sweep has been measured to ask, and only a route the registry itself serves to a developer with no admin flag.
 */
export const OPEN_ADMIN_CALLS: OpenAdminCall[] = [
  { route: /^\/tutorials$/, call: /^GET \/api\/v1\/admin\/tutorial\/health$/, sample: 'GET /api/v1/admin/tutorial/health',
    reason: 'the Tutorials hub asks whether the tutorial sandbox is up; the route needs only a signed-in developer despite its /admin prefix (routers/admin_tutorial.py, '
      + 'get_current_developer; the rule lists it with no flag). An alias outside /admin would remove this entry (PLAN_2026-11-13, layer 2)' },
]

export interface AdminAsk {
  kind: 'sent' | 'guard'
  method: string
  /** the path the registry would have seen: /api/v1/admin/... */
  path: string
  /** the in-app route the page showed when it asked */
  route: string
  /** the chunk that asked (Chromium's initiator), when known */
  by?: string
}

/** The path as the registry sees it: the client writes /admin/x and its baseURL adds /api/v1 (services/api/adminGuard.ts::adminFlagsFor does the same). */
export function registryPath(p: string): string {
  const bare = p.split('#')[0].split('?')[0]
  return bare.startsWith('/api/v') ? bare : `/api/v1${bare.startsWith('/') ? '' : '/'}${bare}`
}

export function isAdminPath(p: string): boolean {
  return ADMIN_PATH.test(registryPath(p))
}

/** A request of ours that left the browser, as an ask: null when it is not an admin route. */
export function sentAsk(method: string, path: string, route: string, by?: string): AdminAsk | null {
  return isAdminPath(path) ? { kind: 'sent', method: method.toUpperCase(), path: registryPath(path), route, ...(by ? { by } : {}) } : null
}

/** A console warning that is the client guard's refusal, as an ask: null when it is any other line. */
export function guardAsk(text: string, route: string): AdminAsk | null {
  const m = GUARD_WARNING.exec(text)
  if (!m) return null
  return { kind: 'guard', method: m[1].toUpperCase(), path: registryPath(m[2]), route }
}

/**
 * Which asks are findings: those no open entry names (the entry's route matches the page the ask was made on and its call matches "METHOD path"). `hits` counts
 * what each entry matched, so an entry nothing used can be said aloud (a claim the run did not measure).
 */
export function judgeAdminAsks(asks: AdminAsk[], open: OpenAdminCall[]): { problems: string[]; hits: number[] } {
  const hits = open.map(() => 0)
  const problems: string[] = []
  for (const a of asks) {
    const i = open.findIndex((o) => o.route.test(a.route) && o.call.test(`${a.method} ${a.path}`))
    if (i >= 0) { hits[i] += 1; continue }
    problems.push(a.kind === 'sent'
      ? `${a.method} ${a.path} was sent to the registry by a page that is not the admin's${a.by ? `, asked by ${a.by}` : ''}`
      : `${a.method} ${a.path} was asked by a page that is not the admin's; the console's admin guard refused it and sent nothing (a registry without the guard answers 403)`)
  }
  return { problems, hits }
}

/** The open list, one line per entry, for the run's log ("the allow list printed"), with how often each entry was used. */
export function describeOpen(open: OpenAdminCall[], hits: number[] = []): string[] {
  return open.map((o, i) => `${o.call.source} on ${o.route.source}: ${o.reason}${hits[i] !== undefined ? ` (used ${hits[i]}x)` : ''}`)
}
