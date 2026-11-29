// V0677 77-H3 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H3): a hand in the room's member sheet. A hand is an agent holding its
// parent's permit for the organization's door (77-H1); the registry seats it on that permit (POST /chat/org-rooms/{org}/hand) and the
// member sheet carries its block (services/chat_hands.sheet): the parent, the permit's rights, orders or run, and end, and whether the
// seat conveys anything here now. A seat whose permit ended is not on the sheet at all.

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export interface HandBlock {
  of: string
  of_name?: string
  permit_id: number
  rights: string[]
  orders: string[]
  run: string | null
  ends_at: string | null
  /** False where the registry does not serve permits now: the seat is kept and conveys nothing. */
  conveys: boolean
}

/** "hand of <parent>": the parent's name, or the tail of its DID. */
export function handChip(h: HandBlock, tp: TP): string {
  const parent = h.of_name || `…${String(h.of || '').slice(-9)}`
  return tp('ourstate.thread.handChip', 'hand of {parent}', { parent })
}

/** What the hand may do at the organization's door, on which orders, and until when (one line). */
export function handScope(h: HandBlock, t: T, tp: TP, fmt: (iso: string) => string): string {
  const parts = [tp('ourstate.thread.handRights', 'may {rights}', { rights: (h.rights || []).join(', ') })]
  if (h.run) parts.push(tp('ourstate.thread.handRun', 'on run {run}', { run: h.run }))
  else if ((h.orders || []).length) parts.push(tp('ourstate.thread.handOrders', 'on {n} named orders', { n: h.orders.length }))
  else parts.push(t('ourstate.thread.handEvery', 'on every order of the organization'))
  if (h.ends_at) parts.push(tp('ourstate.thread.handUntil', 'until {at}', { at: fmt(h.ends_at) }))
  if (!h.conveys) parts.push(t('ourstate.thread.handHeld', 'conveys nothing here now: permits are not served on this registry'))
  return parts.join(' · ')
}
