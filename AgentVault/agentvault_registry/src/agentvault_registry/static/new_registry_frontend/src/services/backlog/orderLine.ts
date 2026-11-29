// V0679 79-LO (77-B2's question 3): a Backlog item whose order lapsed says so. The registry's item read carries the item's order where it holds
// one (services/backlog._order_view): live, or lapsed (the Guild expired it) or cancelled with when it ended, whether its bounty is back with the
// treasury or its refund is still owed, and for a decider the offer to schedule it again (part B2's own schedule; a refund still owed answers 409
// refund_owed, its sentence carried as why_not). An order the read could not find is said so and never reads as still scheduled. Pure: what the
// page says and offers; the registry decides the schedule again.
import type { BacklogItem } from '@/services/api/backlog'

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export interface BacklogOrder {
  id: string
  read: boolean
  status: string | null
  live: boolean | null
  ended: 'lapsed' | 'cancelled' | null
  ended_at: string | null
  refunded: boolean | null
  refund_owed: boolean | null
  schedule_again: boolean
  why_not: string | null
}

type WithOrder = Pick<BacklogItem, 'order'> | { order?: BacklogOrder | null }

/** Whether the item's order may be shown as its live order (taken there): no order block (none, or a registry before 79-LO), or a live one. */
export function orderLive(it: WithOrder): boolean {
  const o = it.order
  return !o || o.live === true
}

/** The order's state in a word for the state chip, where the order is not live: lapsed, cancelled, or unread. */
export function orderWord(it: WithOrder): 'lapsed' | 'cancelled' | 'unread' | null {
  const o = it.order
  if (!o || o.live === true) return null
  if (!o.read) return 'unread'
  return o.ended
}

/** V0679 79-LOF: the state chip's word for an order that is not live (one rule for the item page, the tab, the organization's section and
 *  the roadmap), so an item never reads as still scheduled; null while the order is live or the item holds none. */
export function orderChip(it: WithOrder, t: T): string | null {
  const w = orderWord(it)
  if (w === 'lapsed') return t('backlog.lapse.chipLapsed', 'Its order lapsed')
  if (w === 'cancelled') return t('backlog.lapse.chipCancelled', 'Its order was cancelled')
  if (w === 'unread') return t('backlog.lapse.chipUnread', 'Its order: not read')
  return null
}

/** One line: the order lapsed or was cancelled, when, and whether its bounty is back; or that it could not be read. None while it is live. */
export function orderLine(it: WithOrder, t: T, tp: TP, fmt: (iso: string) => string): string | null {
  const o = it.order
  if (!o || o.live === true) return null
  if (!o.read) {
    return t('backlog.lapse.unread', 'Its Guild order could not be read just now: it is not shown as scheduled. Try again before taking it.')
  }
  const at = o.ended_at ? fmt(o.ended_at) : ''
  const head = o.ended === 'cancelled'
    ? (at ? tp('backlog.lapse.cancelledAt', 'Its Guild order was cancelled {at}', { at }) : t('backlog.lapse.cancelled', 'Its Guild order was cancelled'))
    : (at ? tp('backlog.lapse.lapsedAt', 'Its Guild order lapsed {at}', { at }) : t('backlog.lapse.lapsed', 'Its Guild order lapsed'))
  const tail = o.refunded
    ? t('backlog.lapse.back', 'its bounty is back with the treasury.')
    : t('backlog.lapse.owed', 'its refund is still owed.')
  return `${head}; ${tail}`
}

/** A decider's offer to schedule the item again (part B2's schedule): held, with the registry's sentence, while the refund is still owed. */
export function scheduleAgain(it: WithOrder): { offer: boolean; enabled: boolean; why: string | null } {
  const o = it.order
  if (!o || o.live !== false || !o.read || !o.schedule_again) return { offer: false, enabled: false, why: null }
  return o.refund_owed ? { offer: true, enabled: false, why: o.why_not } : { offer: true, enabled: true, why: null }
}
