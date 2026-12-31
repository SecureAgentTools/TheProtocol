/**
 * How the suite moves through the console (§FESUITE). Every wait here ends on the OUTCOME the product reports, and
 * every one can end in a failure: a wait that can only end in a pass is a mask.
 */
import { expect, type Locator, type Page, type Request } from '@playwright/test'
import { consoleUrl } from './env'
import { passReconsent } from './accounts'

/** The in-app route the page is on now ('/my-agents', no query). */
/** Every read-failed notice on a page. ReadFailedNotice names itself data-testid="read-failed", which a page that passes its
 *  own data-testid replaces (Vue attribute fallthrough), and (V0576 on) data-read-failed, which no page passes: the list
 *  counts both, so a named notice is counted on V0576 and an older console still answers to its old name. */
export const READ_FAILED = '[data-testid="read-failed"]:visible, [data-read-failed]:visible'

export async function currentRoute(page: Page): Promise<string> {
  return page.evaluate(() => (location.hash.replace(/^#/, '') || '/').split('?')[0])
}

/**
 * Open an in-app route and wait until the console has routed (the hash names a route and the app mounted), then pass
 * the legal re-consent modal if it covers the page. Returns the route the ADDRESS names once the console has routed: a
 * guard may redirect, and the caller decides whether that is the product working or the product refusing. A guard that
 * REFUSES a first load (next(false): the role guard's answer to a member on an admin page) leaves the address on the
 * refused route while the router stays at / and nothing draws, so a refusal is read with routerPath(), never from what
 * this returns (lifecycle 138's member step, 2026-10-26).
 */
export async function openRoute(page: Page, route: string): Promise<string> {
  const url = consoleUrl(route)
  // going to the URL the page already shows only touches the hash (a same-document navigation): nothing reloads and
  // nothing re-reads, so a lifecycle that changed something through the API and re-opened the route read the page's
  // first answer (agentvault2-0f's 48-membership, run fes-20261002T165457Z-2db6). The same URL reloads instead.
  if (page.url() === url) {
    // A reload cuts off the reads the page before it still had running (nginx logs 499), but the page never reports
    // their end: neither requestfinished nor requestfailed comes, so readsLanded called them "still reading after 20 s"
    // (V0689's console proof, fes-20261227T054902Z-ae1f). They belong to a page that is gone: forget them once the reload
    // is under way, and keep counting the new page's own reads.
    const before = [...(readsOf.get(page)?.keys() ?? [])]
    await page.reload({ waitUntil: 'domcontentloaded' })
    for (const r of before) readsOf.get(page)?.delete(r)
  } else await page.goto(url, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => {
    const app = document.querySelector('#app')
    return !!app && app.children.length > 0 && location.hash.length > 1
  })
  // A same-document hash change returns before the router has navigated: the URL already names the new route while
  // the old view is still on screen (the new view's chunk loading, a redirect not yet applied), and settle cannot see a
  // request that started before it listened. 51-public-wording read /operator-docs' sidebar as /operator/request-frame's
  // text (fes-20261002T221441Z-9cc0) where, under more load, the same route had redirected to /frame-commander. The router
  // has arrived when its confirmed route and the URL name the same route; bounded, never fatal (an image whose router
  // cannot be reached reads as before).
  await page.waitForFunction(() => {
    const r = (document.querySelector('#app') as any)?.__vue_app__?.config?.globalProperties?.$router
    if (!r) return true
    const said = decodeURIComponent(location.hash.replace(/^#/, '') || '/')
    return decodeURIComponent(String(r.currentRoute?.value?.fullPath || '')) === said
  }, undefined, { timeout: 20_000 }).catch(() => { /* bounded: the caller still reads where the console landed */ })
  await settle(page)
  await passReconsent(page)
  return currentRoute(page)
}

/**
 * The reads each page has in flight, counted from its first request: trackRequests runs in the page fixture, before
 * anything navigates. settle listens only from the moment it is called, so a read a view starts on mount, before settle
 * listens, is invisible to it: Pocket Earn's peer poll (GET /api/v1/guild/network-board, up to its 5 s peer timeout) was
 * still running when the route sweep's axe check ran, and the check measured the skeleton. The line the poll renders
 * (.pe-peers, 3.35:1) was measured in one run of eleven, the one where the poll beat the check (V0615's proof,
 * 2026-10-14). Only what renders content counts (xhr, fetch, script, stylesheet, document); a stream that never ends
 * (EventSource, WebSocket, or a fetch answered text/event-stream, the MCP tester's event stream) and an image are not the
 * page's reads: a stream leaves the count when its headers arrive.
 */
const READ_TYPES = new Set(['xhr', 'fetch', 'script', 'stylesheet', 'document'])
const readsOf = new WeakMap<Page, Map<Request, number>>()

export function trackRequests(page: Page): void {
  if (readsOf.has(page)) return
  const m = new Map<Request, number>()
  readsOf.set(page, m)
  page.on('request', (r: Request) => { if (READ_TYPES.has(r.resourceType())) m.set(r, Date.now()) })
  const done = (r: Request) => { m.delete(r) }
  page.on('requestfinished', done)
  page.on('requestfailed', done)
  page.on('response', (r) => { if (/text\/event-stream/i.test(r.headers()['content-type'] || '')) m.delete(r.request()) })
}

/**
 * When the page has a read in flight (one started before the wait counts), wait until it has had none for `quietMs`, at
 * most `capMs`; a page with nothing in flight returns at once.
 * A read already running for 20 s when the wait begins is a long-lived connection, not the page's content, and is not
 * waited on. Returns the reads still in flight at the cap, as "METHOD /path (age)", empty when the page's reads landed;
 * an untracked page returns at once with nothing (the caller measures the page as before). The caller says what was
 * pending instead of reading a half-loaded page as the page.
 */
export async function readsLanded(page: Page, quietMs = 500, capMs = 15_000): Promise<string[]> {
  const m = readsOf.get(page)
  if (!m) return []
  const t0 = Date.now()
  const old = new Set([...m.entries()].filter(([, at]) => t0 - at > 20_000).map(([r]) => r))
  const live = () => [...m.keys()].filter((r) => !old.has(r))
  if (!live().length) return []
  let busySince = Date.now()
  while (Date.now() - t0 < capMs) {
    if (live().length) busySince = Date.now()
    else if (Date.now() - busySince >= quietMs) return []
    await page.waitForTimeout(100)
  }
  const path = (u: string) => { try { return new URL(u).pathname } catch { return u.slice(0, 80) } }
  return live().map((r) => `${r.method()} ${path(r.url())} (${Math.round((Date.now() - (m.get(r) || t0)) / 1000)} s)`)
}

/** A read that began this long before settle was called is a long-lived connection, not the page's content. */
export const SETTLE_SINCE_MS = 10_000

/**
 * The console has stopped fetching for a moment (no read in flight for 500 ms) or 10 s passed.
 * 90-MV: on a page the fixture tracks (trackRequests) the reads are counted from the page's first request, so a read already
 * under way when settle is called is waited for. Listening only from the call, settle missed one: the security walk's
 * sign-in with the old password went out while POST /auth/set-new-password was still running (1.2 s under load), 0.5 s and
 * 0.2 s before the new password was written, and the old one still signed in (sbx-beta, V0690's console proof). A read that
 * began more than SETTLE_SINCE_MS before the call is not waited on; streams and event sources are no reads (trackRequests).
 * An untracked page is listened to from the call, as before.
 */
export async function settle(page: Page, quietMs = 500, capMs = 10_000): Promise<void> {
  await page.waitForLoadState('domcontentloaded')
  const t0 = Date.now()
  const reads = readsOf.get(page)
  if (reads) {
    const busy = () => [...reads.values()].some((at) => at > t0 - SETTLE_SINCE_MS)
    // the quiet is counted from the first look that finds no read, so it is never shorter than quietMs
    let calmSince: number | null = null
    while (Date.now() - t0 < capMs) {
      if (busy()) calmSince = null
      else if (calmSince === null) calmSince = Date.now()
      else if (Date.now() - calmSince >= quietMs) return
      await page.waitForTimeout(100)
    }
    return
  }
  let quietSince = Date.now()
  let inflight = 0
  const onReq = () => { inflight += 1; quietSince = Date.now() }
  const onDone = () => { inflight = Math.max(0, inflight - 1); quietSince = Date.now() }
  page.on('request', onReq)
  page.on('requestfinished', onDone)
  page.on('requestfailed', onDone)
  try {
    while (Date.now() - t0 < capMs) {
      if (inflight === 0 && Date.now() - quietSince >= quietMs) return
      await page.waitForTimeout(100)
    }
  } finally {
    page.off('request', onReq)
    page.off('requestfinished', onDone)
    page.off('requestfailed', onDone)
  }
}

/** The newest toast of a kind whose text matches; fails if none arrives. */
export async function toast(page: Page, kind: 'success' | 'error' | 'warning' | 'info', text: RegExp): Promise<string> {
  const t = page.locator(`[data-testid="toast"][data-kind="${kind}"]`).filter({ hasText: text }).last()
  await expect(t).toBeVisible()
  return (await t.innerText()).replace(/\s+/g, ' ').trim()
}

/** Close every notice on the page, as a person does: since V0691 an error notice stays until it is closed and can lie over a control. */
export async function closeNotices(page: Page): Promise<number> {
  const close = page.locator('[data-testid="toast-close"]')
  let closed = 0
  while (closed < 12 && (await close.count())) {
    await close.first().click()
    closed += 1
    await page.waitForTimeout(400)   // the leaving notice is still in the page while it moves out
  }
  return closed
}

/** Wait for whichever of several outcomes the product reports first; returns its index. Every outcome ends the wait. */
export async function firstOf(page: Page, outcomes: Locator[], timeoutMs = 30_000): Promise<number> {
  const t0 = Date.now()
  while (Date.now() - t0 < timeoutMs) {
    for (let i = 0; i < outcomes.length; i++) {
      if (await outcomes[i].first().isVisible().catch(() => false)) return i
    }
    await page.waitForTimeout(150)
  }
  throw new Error(`none of ${outcomes.length} outcomes appeared in ${timeoutMs} ms`)
}

/**
 * Run a function against a pinia store inside the page (drive the engine, not the DOM, when the DOM is not the
 * subject). The function travels as its own source inside one evaluated expression, never through eval or new
 * Function in the page, so the console's content security policy has nothing to refuse. Arguments must be JSON.
 */
export async function pinia<T>(page: Page, storeId: string, fn: (store: any, ...args: any[]) => T | Promise<T>, ...args: unknown[]): Promise<T> {
  const src = `(async () => {
    const app = document.querySelector('#app') && document.querySelector('#app').__vue_app__
    const store = app && app.config.globalProperties.$pinia && app.config.globalProperties.$pinia._s.get(${JSON.stringify(storeId)})
    if (!store) throw new Error('pinia store ' + ${JSON.stringify(storeId)} + ' is not registered')
    return await (${fn.toString()})(store, ...${JSON.stringify(args)})
  })()`
  return page.evaluate(src) as Promise<T>
}

/**
 * Every toast the console shows, as it appears (§FESUITE): a refusal's toast names the guard that refused (the role,
 * an admin area, a mainframe-only page), which the route alone cannot say, and it is gone before a failure snapshot.
 * A MutationObserver per document, installed for every later navigation too; it reads only added nodes.
 */
export async function recordToasts(page: Page): Promise<void> {
  const install = () => {
    const w = window as any
    if (w.__fesuiteToasts) return
    w.__fesuiteToasts = []
    // the element is kept, and its text is read when a lifecycle asks (toastsSince): a toast whose words render a tick
    // after the node is inserted read "" for good at insertion (2026-10-11, drills 3 and 4: the client's "Ledger busy")
    const rec = (el: Element) => w.__fesuiteToasts.push({ t: Date.now(), el, text: (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 200) })
    new MutationObserver((ms) => {
      for (const m of ms) for (const n of Array.from(m.addedNodes)) {
        if (!(n instanceof Element)) continue
        if (n.matches('[data-testid="toast"]')) rec(n)
        else n.querySelectorAll('[data-testid="toast"]').forEach(rec)
      }
    // the document itself: an init script runs before the root element exists in some documents (observe(null) threw
    // "parameter 1 is not of type 'Node'" in the page, which the capture rightly counted against it)
    }).observe(document, { childList: true, subtree: true })
  }
  await page.addInitScript(install)
  await page.evaluate(install).catch(() => undefined)
}

/** Where the console's ROUTER is (its current route's path), which is not always the URL: during the first navigation
 *  the address bar can show a change the router has not taken yet. '' when there is no router. */
export async function routerPath(page: Page): Promise<string> {
  return page.evaluate(() => (document.querySelector('#app') as any)?.__vue_app__?.config?.globalProperties?.$router
    ?.currentRoute?.value?.path ?? '').catch(() => '')
}

/** Wait (bounded) for the router to arrive at `path`, and return where it is: a slow session restore is waited out
 *  instead of read mid-way, and an arrival that never comes is still reported by the caller. `alsoAt`: other routes
 *  that count as arrived (where a route that replaces itself lands, /pocket/pay -> /pocket/home). */
export async function routerArrives(page: Page, path: string, timeoutMs = 15_000, alsoAt: string[] = []): Promise<string> {
  const until = Date.now() + timeoutMs
  let at = await routerPath(page)
  while (at !== path && !alsoAt.includes(at) && Date.now() < until) {
    await page.waitForTimeout(150)
    at = await routerPath(page)
  }
  return at
}

/**
 * A same-document hash navigation bounded by the router's arrival, with no settle and no reload: a sweep that times what
 * a page does in its first moments must not wait for it to finish. Returns where the router is. A route in `alsoAt`
 * that the router already shows before the hash moves never counts (that is where the person came from).
 */
export async function hashTo(page: Page, path: string, timeoutMs = 15_000, alsoAt: string[] = []): Promise<string> {
  const from = alsoAt.length ? await routerPath(page) : ''
  await page.evaluate((h) => { location.hash = h }, `#${path}`)
  return routerArrives(page, path, timeoutMs, alsoAt.filter((p) => p && p !== from))
}

/** The page's own clock (toast times are the page's), for toastsSince. */
export async function pageNow(page: Page): Promise<number> {
  return page.evaluate(() => Date.now())
}

/** The toasts shown since `since` (page time), as text. */
export async function toastsSince(page: Page, since: number): Promise<string[]> {
  return page.evaluate((t) => ((window as any).__fesuiteToasts || []).filter((x: any) => x.t >= t)
    .map((x: any) => String((x.el && x.el.textContent) || x.text || '').replace(/\s+/g, ' ').trim().slice(0, 200)), since)
    .catch(() => [] as string[])
}

/**
 * Every way the console's route moves, kept across reloads (sessionStorage): each document load, each hash change, each
 * router.push/replace with the frames that asked for it, each navigation's outcome (the failure type, the redirect it
 * came from), router errors, history.go/back (the router reverts an aborted hash change with go(-1)), and the auth store
 * each time its state changes. A bounce that leaves no toast can then be named by what moved it instead of guessed
 * (the admin bounce right after a load, run fes-20261001T230748Z-7785). It only observes: every wrapper calls through.
 */
export async function recordNavigation(page: Page): Promise<void> {
  const install = () => {
    const w = window as any
    if (w.__fesuiteNavOn) return
    w.__fesuiteNavOn = true
    const KEY = '__fesuite_nav'
    const add = (kind: string, detail: string) => {
      try {
        const log = JSON.parse(sessionStorage.getItem(KEY) || '[]')
        log.push({ t: Date.now(), kind, detail: String(detail).slice(0, 300) })
        sessionStorage.setItem(KEY, JSON.stringify(log.slice(-400)))
      } catch { /* storage refused: nothing to keep */ }
    }
    const caller = () => (new Error().stack || '').split('\n').slice(3, 6)
      .map((s) => s.trim().replace(/^at /, '').replace(/https?:\/\/[^/\s]+\/(ui\/)?(assets\/)?/, '')).join(' < ')
    add('document', `loaded at ${location.hash || location.pathname}`)
    window.addEventListener('hashchange', (e) => add('hashchange', `${new URL(e.oldURL).hash} -> ${new URL(e.newURL).hash}`))
    for (const m of ['go', 'back'] as const) {
      const orig = (history as any)[m].bind(history)
      ;(history as any)[m] = (...a: unknown[]) => {
        try { add(`history.${m}`, `${a.join(',')} from ${caller()}`) } catch { /* the call below always runs */ }
        return orig(...a)
      }
    }
    const t0 = Date.now()
    const timer = setInterval(() => { try {
      const app = (document.querySelector('#app') as any)?.__vue_app__
      if (!app) { if (Date.now() - t0 > 30_000) clearInterval(timer); return }
      clearInterval(timer)
      const gp = app.config.globalProperties
      const router = gp.$router
      if (router && !router.__fesuiteNav) {
        router.__fesuiteNav = true
        for (const m of ['push', 'replace'] as const) {
          const orig = router[m].bind(router)
          router[m] = (to: any) => {
            try {
              add(`router.${m}`, `${typeof to === 'string' ? to : to?.path || to?.name || JSON.stringify(to)} from ${caller()}`)
            } catch { /* the call below always runs */ }
            return orig(to)
          }
        }
        router.afterEach((to: any, from: any, failure: any) => {
          try {
            add('navigated', `${from.fullPath} -> ${to.fullPath}`
              + (to.redirectedFrom ? ` (redirected from ${to.redirectedFrom.fullPath})` : '')
              + (failure ? ` FAILED type ${failure.type}: ${String(failure.message || '').slice(0, 120)}` : ''))
          } catch { /* observe only */ }
        })
        router.onError((err: any, to: any) => {
          try { add('router-error', `${to?.fullPath}: ${String(err?.message || err).slice(0, 160)}`) } catch { /* observe only */ }
        })
      }
      let last = ''
      setInterval(() => { try {
        const a = gp.$pinia?._s?.get('auth')
        if (!a) return
        const s = `user ${a.user ? 'yes' : 'no'}, admin ${a.isAdmin ? 'yes' : 'no'}, `
          + `restore in flight ${a.authSettling?.() ? 'yes' : 'no'}, token ${a.token ? 'yes' : 'no'}`
        if (s !== last) { last = s; add('auth', s) }
      } catch { /* an observer never raises in the page it observes */ } }, 50)
    } catch { clearInterval(timer) } }, 25)
  }
  await page.addInitScript(install)
  await page.evaluate(install).catch(() => undefined)
}

/** The route moves recorded since `since` (page time), oldest first, each with its offset from `since`. */
export async function navigationSince(page: Page, since: number): Promise<string[]> {
  return page.evaluate((t) => {
    try {
      return (JSON.parse(sessionStorage.getItem('__fesuite_nav') || '[]') as Array<{ t: number; kind: string; detail: string }>)
        .filter((x) => x.t >= t).map((x) => `+${x.t - t}ms ${x.kind}: ${x.detail}`)
    } catch { return [] as string[] }
  }, since).catch(() => [] as string[])
}

/** Sign in through the login form, the way a person does. */
export async function loginWithForm(page: Page, email: string, password: string): Promise<string> {
  await openRoute(page, '/login')
  await page.locator('input[autocomplete="username"]').fill(email)
  await page.locator('input[autocomplete="current-password"]').fill(password)
  await page.locator('form button[type="submit"]').click()
  await page.waitForFunction(() => !/^#\/login/.test(location.hash), undefined, { timeout: 30_000 })
  await settle(page)
  await passReconsent(page)
  return currentRoute(page)
}

/**
 * Answer the shared confirm dialog (ConfirmActionModal): type what it asks for when it asks, then press its action
 * button (never the ghost "cancel"). Returns the dialog's title.
 */
export async function confirmDialog(page: Page, typed?: string): Promise<string> {
  const dialog = page.locator('.ca-modal[role="dialog"]').last()
  await expect(dialog).toBeVisible()
  const title = (await dialog.locator('[id]').first().innerText().catch(() => '')).trim()
  if (typed !== undefined) await dialog.locator('.ca-input').fill(typed)
  await dialog.locator('.ca-modal-footer .ca-btn:not(.ca-btn--ghost)').click()
  await expect(dialog).toHaveCount(0)
  return title
}

/** Is the console holding a developer session right now (the auth store's own answer)? */
export async function signedIn(page: Page): Promise<boolean> {
  return pinia<boolean>(page, 'auth', (store) => !!store.token)
}
