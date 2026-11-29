/**
 * What a page holds that can outlive it (§FESUITE, 2026-10-03): every interval the console starts, every socket it
 * opens and every listener it puts on the window or the document, counted in the page itself. An init script wraps
 * setInterval, clearInterval, clearTimeout, WebSocket, EventSource and the window's and the document's
 * add/removeEventListener. It only observes: every wrapper calls through, and a socket is the browser's own object.
 *
 * A record keeps:
 *   - the bundle frames on the stack that made it, as chunk:line:col (the chunk names the component; function names do
 *     not survive minification);
 *   - the period, the socket's URL WITHOUT its query (a socket may carry a token there), or the listener's target and
 *     event;
 *   - the in-app route the console showed when it was made;
 *   - when it was made and when it last fired, on the page's clock.
 * Nothing else: no callback source, no message, no header. A record whose stack holds no bundle frame is not the
 * console's (the suite's own init scripts, axe) and is left out.
 */
import type { Page } from '@playwright/test'

export interface Live {
  /** serial, unique per document */
  n: number
  kind: 'interval' | 'websocket' | 'eventsource' | 'listener'
  /** the bundle frames that made it, innermost first: "EigenTrustCommand-CXVKtuTD.js:1:23456" */
  frames: string[]
  /** "every 3000 ms", the socket's URL without its query, or "document keydown" */
  what: string
  /** the in-app route when it was made */
  route: string
  /** page clock (performance.now) when it was made */
  born: number
  /** an interval's ticks so far */
  fires: number
  /** page clock of its last tick (0 = never) */
  last: number
  /** planted by the suite's own control, never the console's */
  control?: boolean
}

export interface LiveSnapshot { now: number; live: Live[]; seen: number }

/** Installed in every document the page loads, before the console's own scripts run. */
function install(): void {
  const w = window as any
  if (w.__fesuiteLive) return
  let serial = 0
  let seen = 0
  let planting = false
  const live = new Map<number, any>()
  const byTimer = new Map<number, number>()
  const O = { si: w.setInterval, ci: w.clearInterval, ct: w.clearTimeout, WS: w.WebSocket, ES: w.EventSource }
  const frames = (): string[] => {
    const old = (Error as any).stackTraceLimit
    ;(Error as any).stackTraceLimit = 30
    const stack = new Error().stack || ''
    ;(Error as any).stackTraceLimit = old
    const out: string[] = []
    for (const line of stack.split('\n').slice(1)) {
      const m = line.match(/\/assets\/([^/\s()?#]+\.js):(\d+):(\d+)/)
      if (m) out.push(`${m[1]}:${m[2]}:${m[3]}`)
    }
    return out
  }
  const route = () => (location.hash.replace(/^#/, '') || '/').split('?')[0]
  const keep = (rec: any): boolean => {
    if (!rec.frames.length && !rec.control) return false
    if (!rec.control) seen += 1
    live.set(rec.n, rec)
    return true
  }
  const drop = (id: number) => {
    const n = byTimer.get(id)
    if (n !== undefined) { live.delete(n); byTimer.delete(id) }
  }
  w.setInterval = function (fn: any, ms?: number, ...args: any[]) {
    const rec: any = { n: ++serial, kind: 'interval', frames: frames(), what: `every ${Number(ms) || 0} ms`, route: route(),
      born: performance.now(), fires: 0, last: 0, control: planting || undefined }
    const cb = typeof fn === 'function'
      ? function (this: any, ...a: any[]) { rec.fires += 1; rec.last = performance.now(); return fn.apply(this, a) }
      : fn
    const id = O.si.call(w, cb, ms, ...args)
    if (keep(rec)) byTimer.set(id, rec.n)
    return id
  }
  // the browser keeps one list of active timers: either clear stops an interval
  w.clearInterval = function (id: any) { drop(id); return O.ci.call(w, id) }
  w.clearTimeout = function (id: any) { drop(id); return O.ct.call(w, id) }
  const wrapSocket = (Orig: any, kind: 'websocket' | 'eventsource', closed: number) => {
    if (typeof Orig !== 'function') return Orig
    const Tracked: any = function (this: any, url: any, opt?: any) {
      const sock = opt === undefined ? new Orig(url) : new Orig(url, opt)
      const rec: any = { n: ++serial, kind, frames: frames(), what: String(url).split('?')[0], route: route(), born: performance.now(),
        fires: 0, last: 0, sock }
      if (keep(rec)) sock.addEventListener(kind === 'websocket' ? 'close' : 'error', () => { if (sock.readyState === closed) live.delete(rec.n) })
      return sock
    }
    Tracked.prototype = Orig.prototype
    for (const k of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) if (k in Orig) Tracked[k] = Orig[k]
    return Tracked
  }
  w.WebSocket = wrapSocket(O.WS, 'websocket', 3)
  w.EventSource = wrapSocket(O.ES, 'eventsource', 2)
  // a listener on the window or the document outlives any page: one the page added and never removed keeps answering
  // keys, scrolls and resizes on every page after it. The DOM adds the same (type, listener, capture) once; so does this.
  const capOf = (o: any): boolean => (typeof o === 'boolean' ? o : !!(o && o.capture))
  const sameListener = (r: any, target: string, type: string, fn: any, capture: boolean) =>
    r.kind === 'listener' && r.target === target && r.type === type && r.fn === fn && r.capture === capture
  const wrapTarget = (t: any, target: string) => {
    const add = t.addEventListener
    const rem = t.removeEventListener
    t.addEventListener = function (this: any, type: string, fn: any, opt?: any) {
      const capture = capOf(opt)
      if (fn && !Array.from(live.values()).some((r: any) => sameListener(r, target, type, fn, capture))) {
        const rec: any = { n: ++serial, kind: 'listener', frames: frames(), what: `${target} ${type}${capture ? ' (capture)' : ''}`,
          route: route(), born: performance.now(), fires: 0, last: 0, control: planting || undefined, target, type, fn, capture }
        if (keep(rec) && opt && typeof opt === 'object') {
          // the browser takes these off by itself: an aborted signal, or a once listener after its event
          if (opt.signal) opt.signal.addEventListener('abort', () => live.delete(rec.n), { once: true })
          if (opt.once) add.call(this, type, () => live.delete(rec.n), { once: true, capture })
        }
      }
      return add.call(this, type, fn, opt)
    }
    t.removeEventListener = function (this: any, type: string, fn: any, opt?: any) {
      const capture = capOf(opt)
      for (const [n, r] of live) if (sameListener(r, target, type, fn, capture)) { live.delete(n); break }
      return rem.call(this, type, fn, opt)
    }
  }
  wrapTarget(w, 'window')
  wrapTarget(document, 'document')
  w.__fesuiteLive = {
    /** what the console holds now: intervals not cleared, sockets not closing or closed */
    snap: () => ({
      now: performance.now(),
      seen,
      live: Array.from(live.values())
        // a socket is held while CONNECTING or OPEN (0, 1); close() moves it to CLOSING (2) at once, and both kinds end at
        // their own CLOSED (a WebSocket's 3, a stream's 2)
        .filter((r: any) => !r.sock || r.sock.readyState < 2)
        // only these fields leave the page: the callback, the socket and the listener stay behind
        .map((r: any) => ({ n: r.n, kind: r.kind, frames: r.frames, what: r.what, route: r.route, born: r.born, fires: r.fires,
          last: r.last, ...(r.control ? { control: true } : {}) })),
    }),
    /** the suite's control: an interval made by the suite, kept even with no bundle frame */
    plant: (ms: number): number => { planting = true; try { return w.setInterval(() => {}, ms) } finally { planting = false } },
    /** the suite's control: a document listener, kept or removed; returns nothing (removePlanted removes the last kept) */
    plantListener: (type: string, remove: boolean): void => {
      const fn = () => {}
      planting = true
      try { document.addEventListener(type, fn) } finally { planting = false }
      if (remove) document.removeEventListener(type, fn)
      else w.__fesuitePlanted = { type, fn }
    },
    removePlanted: (): void => {
      const p = w.__fesuitePlanted
      if (p) { document.removeEventListener(p.type, p.fn); w.__fesuitePlanted = null }
    },
  }
}

/** Start counting in every document this page loads from now on (call it before the first navigation). */
export async function trackLive(page: Page): Promise<void> {
  await page.addInitScript(install)
}

/** What the console in this page holds now. Throws when the counter is not in the document (a zero would be the probe's). */
export async function liveNow(page: Page): Promise<LiveSnapshot> {
  const s = await page.evaluate(() => (window as any).__fesuiteLive?.snap() ?? null)
  if (!s) throw new Error('the live counter is not in this document (trackLive must run before the first navigation)')
  return s as LiveSnapshot
}

/** Plant one interval (the control) and return its timer id; clearPlanted stops it through the console's own path. */
export async function plant(page: Page, ms: number): Promise<number> {
  return page.evaluate((m) => (window as any).__fesuiteLive.plant(m), ms)
}
export async function clearPlanted(page: Page, id: number): Promise<void> {
  await page.evaluate((i) => clearInterval(i), id)
}
/** Plant a document listener (the control): `remove` takes it off again at once, through the console's own path. */
export async function plantListener(page: Page, type: string, remove: boolean): Promise<void> {
  await page.evaluate(([t, r]) => (window as any).__fesuiteLive.plantListener(t, r), [type, remove] as const)
}
export async function removePlantedListener(page: Page): Promise<void> {
  await page.evaluate(() => (window as any).__fesuiteLive.removePlanted())
}

/** Shared plumbing: the app shell, the vendor groups (vite.config's codeSplitting) and the axios/dayjs group. */
const PLUMBING = /^(index|utils|client|oxc-helpers)$|vendor/i

export function chunkName(frame: string): string {
  return frame.replace(/:\d+:\d+$/, '').replace(/-[A-Za-z0-9_-]{8}\.js$/, '').replace(/\.js$/, '')
}

/** The component that made it: the first chunk on its stack that is not shared plumbing. */
export function ownerOf(r: Live): string {
  if (r.control) return 'the suite\'s control'
  const own = r.frames.find((f) => !PLUMBING.test(chunkName(f)))
  return chunkName(own || r.frames[0] || '?')
}

/** Same code, same period or URL: what a page makes again each time it mounts has the same signature. */
export function signature(r: Live): string {
  return `${r.kind}|${r.frames[0] || ''}|${ownerOf(r)}|${r.what}`
}

/**
 * What came into being between two snapshots and is still held, minus what the page in front made again: whatever a
 * page lost when it unmounted (its records died between the two) and made again when it remounted (the same signature)
 * cancels out, so a quiet page's own timers never read as the visited page's.
 */
export function leaked(before: LiveSnapshot, after: LiveSnapshot): Live[] {
  const still = new Set(after.live.map((r) => r.n))
  const was = new Set(before.live.map((r) => r.n))
  const died = new Map<string, number>()
  for (const r of before.live) if (!still.has(r.n)) died.set(signature(r), (died.get(signature(r)) || 0) + 1)
  const out: Live[] = []
  for (const r of after.live) {
    if (was.has(r.n)) continue
    const k = signature(r)
    const d = died.get(k) || 0
    if (d > 0) { died.set(k, d - 1); continue }
    out.push(r)
  }
  return out
}

/**
 * A record held after a first visit and again (with a new serial, the same signature) after a second one grows with
 * every visit: a leak. One that does not come back was made once and is the tab's for as long as it lives (a module's
 * singleton, wired on first use: the Pocket lock's visibility listener, a library's own load handler). Each grown
 * record is the second visit's twin, so its ticks and times are the second visit's.
 */
export function recurring(first: Live[], second: Live[]): { grows: Live[]; once: Live[] } {
  const twins = new Map<string, Live[]>()
  for (const r of second) twins.set(signature(r), [...(twins.get(signature(r)) || []), r])
  const grows: Live[] = []
  const once: Live[] = []
  for (const r of first) {
    const q = twins.get(signature(r))
    if (q && q.length) grows.push(q.shift() as Live)
    else once.push(r)
  }
  return { grows, once }
}

/** Records made between two snapshots (whatever their fate): what a page makes while it is shown. */
export function madeBetween(before: LiveSnapshot, after: LiveSnapshot): Live[] {
  const was = new Set(before.live.map((r) => r.n))
  return after.live.filter((r) => !was.has(r.n))
}

/** One record as a sentence: who made it, what it is, where, and whether it still runs. */
export function describe(r: Live, leftAt?: number, now?: number): string {
  const kind = r.kind === 'interval' ? `an interval ${r.what}`
    : r.kind === 'listener' ? `a listener on the ${r.what}`
      : `a ${r.kind === 'websocket' ? 'WebSocket' : 'stream'} to ${r.what}`
  const after = leftAt !== undefined && r.born > leftAt ? ', made AFTER the page was left' : ''
  const ran = r.kind === 'interval' && leftAt !== undefined
    ? (r.last > leftAt ? `, fired ${r.fires}x, the last ${now !== undefined ? Math.round((now - r.last) / 100) / 10 : '?'} s ago` : ', not fired since')
    : ''
  return `${ownerOf(r)}: ${kind} (made on ${r.route} at ${r.frames[0] || 'no bundle frame'}${after}${ran})`
}
