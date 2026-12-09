/**
 * V0682 82-DP: a line still on its way to another registry. In a thread this registry hosts, the page marks a line of the
 * reader's own that has not reached every registry the thread is copied to with `delivery_waiting` (those registries'
 * names). The thread takes the marks from every page it reads; after a line of its own in a thread copied elsewhere, and
 * while one still waits, it reads them again: once after `firstMs` (a line normally arrives within the second, so it never
 * shows waiting for that second), then after `everyMs`, doubling up to `maxMs`, until none waits. Pure: the read is the
 * caller's (it returns how many of the reader's lines wait).
 */

type Marked = { id?: string; delivery_waiting?: string[] | null }

/** the names a line waits on, or undefined when it waits on none */
export function waitingOn(m: Marked | null | undefined): string[] | undefined {
  const w = m?.delivery_waiting
  return Array.isArray(w) && w.length ? w : undefined
}

/** `m` with the mark `w` (none: the field goes) */
export function withWaiting<T extends Marked>(m: T, w: string[] | undefined): T {
  const { delivery_waiting: _old, ...rest } = m as any
  return (w ? { ...rest, delivery_waiting: w } : rest) as T
}

function same(a?: string[], b?: string[]): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
}

/** The held lines with the marks a page shows for the lines it holds (by id); a held line the page does not hold keeps its
 *  own. `changed` counts the lines whose mark moved; with none the held list itself comes back. */
export function applyDeliveryWaiting<T extends Marked>(have: T[], page: Marked[]): { messages: T[]; changed: number } {
  const onPage = new Map((page || []).filter((m) => m && m.id).map((m) => [m.id as string, waitingOn(m)]))
  let changed = 0
  const out = have.map((m) => {
    if (!m?.id || !onPage.has(m.id)) return m
    const w = onPage.get(m.id)
    if (same(waitingOn(m), w)) return m
    changed++
    return withWaiting(m, w)
  })
  return { messages: changed ? out : have, changed }
}

/** how many of the lines wait to reach another registry */
export function waitingCount(messages: Marked[]): number {
  return (messages || []).reduce((n, m) => n + (waitingOn(m) ? 1 : 0), 0)
}

export interface DeliveryWatch {
  /** a line of the reader's own came into a thread copied to other registries */
  sent(): void
  /** a page was read elsewhere (the thread opened, caught up, read older lines): `waiting` of the reader's lines wait */
  read(waiting: number): void
  /** the thread closed or switched: no read is left behind */
  stop(): void
}

export function createDeliveryWatch(o: { check: () => Promise<number>; firstMs?: number; everyMs?: number; maxMs?: number }): DeliveryWatch {
  const first = o.firstMs ?? 5000
  const every = o.everyMs ?? 15000
  const most = o.maxMs ?? 120000
  let timer: ReturnType<typeof setTimeout> | null = null
  let due: 'first' | 'later' | null = null
  let next = every
  let gen = 0

  function clear() {
    if (timer) clearTimeout(timer)
    timer = null
    due = null
  }
  function schedule(kind: 'first' | 'later', ms: number) {
    clear()
    due = kind
    timer = setTimeout(run, ms)
  }
  async function run() {
    timer = null
    due = null
    const mine = gen
    let n: number
    try {
      n = Number(await o.check()) || 0
    } catch {
      next = every            // a read that fails ends the reads; the next page read starts them again
      return
    }
    if (mine !== gen || timer) return        // stopped meanwhile, or a send already set the next read
    if (n > 0) {
      schedule('later', next)
      next = Math.min(next * 2, most)
    } else {
      next = every
    }
  }
  return {
    sent() {
      if (due === 'first') return            // a read is already coming soon: a second line does not push it back
      next = every
      schedule('first', first)
    },
    read(waiting: number) {
      if (waiting > 0) {
        if (!timer) schedule('later', next)
      } else if (due === 'later') {
        clear()                               // a read about to look again for lines that have all left: not needed
        next = every
      }
    },
    stop() {
      gen++
      clear()
      next = every
    },
  }
}
