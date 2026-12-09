import type { PendingAction } from './enforcementAdmin'

/** V0682 82-SM: one page of the pending queue as GET /admin/enforcement/pending answers it: the page's actions, newest
 * first, the page number and size, and `total`, the number of actions waiting under the same filter. */
export interface PendingPage {
  items: PendingAction[]
  page: number
  per_page: number
  total: number
}

/** V0682 82-SM: the queue's answer as the console can read it, or null. An answer without its items (each with an id),
 * its page, its page size or the queue's total is not an empty queue: the page says the read failed. */
export function readPendingPage(r: unknown): PendingPage | null {
  if (!r || typeof r !== 'object' || Array.isArray(r)) return null
  const o = r as Record<string, unknown>
  const whole = (v: unknown, min: number): v is number => typeof v === 'number' && Number.isInteger(v) && v >= min
  if (!Array.isArray(o.items) || !whole(o.page, 1) || !whole(o.per_page, 1) || !whole(o.total, 0)) return null
  const items = o.items as unknown[]
  if (!items.every((a) => !!a && typeof a === 'object' && ['string', 'number'].includes(typeof (a as PendingAction).id))) return null
  return { items: items as PendingAction[], page: o.page, per_page: o.per_page, total: o.total }
}
