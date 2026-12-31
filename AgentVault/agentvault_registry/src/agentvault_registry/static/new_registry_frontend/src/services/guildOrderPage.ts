/**
 * V0669 T14 (order gwo_4edace53): the sections of the desktop page of one Guild order, derived from GET /guild/orders/{id}. Pure.
 *
 * The page's data layer is the one the phone's work view and the board already use: guildApi.detail for the read, services/guildActions (actionsFor, the one brain
 * of who may do what) for the doors, composables/useGuildLabels for their words. This module only arranges what the read returns into the sections the page shows:
 * the order and its spec, the bids, the hand-in, the verification, escrow and settlement, the room, the history.
 */
import { roleOn, type GuildRole } from './guildActions'
import { payloadOf } from './guild/disputeOf'
import { typedAmount } from './money/typedAmount'

export interface OrderRead {
  order: any
  bids?: any[]
  events?: any[]
  names?: Record<string, string | null>
}

export const orderPagePath = (id: string): string => `/guild/orders/${encodeURIComponent(id)}`

const HELD = new Set(['open', 'awarded', 'submitted', 'settling', 'disputed', 'resolving'])

export interface OrderSections {
  role: GuildRole
  title: string
  status: string
  spec: string
  skills: string[]
  deadline: string | null
  bids: { open: any[]; awarded: any | null; others: any[] }
  handIn: { state: 'none' | 'withheld' | 'present'; deliverable: any | null }
  /** `undecided`: the work was handed in and nobody judged it, as when an administrator ends an order nobody can pay (V0687 87-TG) */
  verification: { state: 'not-yet' | 'waiting' | 'accepted' | 'disputed' | 'ruled' | 'ended' | 'undecided' }
  money: { outcome: 'held' | 'paid' | 'refunded' | 'ruled' | 'both' | 'given_back'; escrowed: string; fee: string; settledAt: string | null; note: string;
           /** who a paid order paid: the worker, or the organization's treasury on a firm order */ payee: 'worker' | 'firm';
           /** a ruling's split, as the settled event states it; null for any other end */ split: { worker: string; poster: string } | null }
  /** an administrator's act ended the order, with the reason they gave for its history; null for any other end */
  endedBy: { reason: string } | null
  room: string | null
  history: Array<{ seq: number; type: string; actor: string; at: string; payload: any }>
}

/** A ruling (the admin's resolve or a dispute's ruling) ends the order at status settled with a settled event whose payload names the resolution (routers/guild.py:
 *  'split', and 'split_paid' for the remote leg) and the amounts: that is how a ruling is told from the poster's acceptance. */
function rulingOf(events: any[]): { worker: string; poster: string } | null {
  for (const e of [...events].sort((a, b) => Number(b.seq) - Number(a.seq))) {
    const p = e && e.event_type === 'settled' ? e.payload : null
    if (p && typeof p === 'object' && (p.resolution === 'split' || p.resolution === 'split_paid')) {
      return { worker: String(p.worker ?? ''), poster: String(p.poster ?? '') }
    }
  }
  return null
}

/** V0687 87-TG: an administrator's act ended a delivered order nobody could pay (services/treaty_held). The order's last claim says so: the payment's
 *  (settling), the split's that closes a dispute without a ruling (resolving, its reason in `note`), or the return (cancelled). */
function endedByAct(events: any[]): { reason: string } | null {
  const claim = payloadOf(events.filter((e) => ['settling', 'resolving', 'cancelled'].includes(String(e?.event_type)))
    .sort((a, b) => Number(b.seq) - Number(a.seq))[0])
  return claim.via === 'treaty_held' ? { reason: String(claim.reason || claim.note || '') } : null
}

/** The order's problem with a bid price, or '': an amount above zero, and not over the bounty (the board's rule, services/money/typedAmount). */
export function bidPriceProblem(price: unknown, bounty: unknown): 'amount' | 'over' | '' {
  if (!typedAmount(price as any)) return 'amount'
  return Number(typedAmount(price as any)) > Number(bounty) ? 'over' : ''
}

export function orderSections(read: OrderRead, myDid: string | null | undefined): OrderSections {
  const o = read.order || {}
  const status = String(o.status || '').toLowerCase()
  const bids = read.bids || []
  const names = read.names || {}
  const handIn: OrderSections['handIn'] = o.deliverable_withheld ? { state: 'withheld', deliverable: null }
    : o.deliverable ? { state: 'present', deliverable: o.deliverable } : { state: 'none', deliverable: null }
  const ended = status === 'cancelled' || status === 'expired'
  const endedBy = ended || ['settled', 'settling', 'resolving'].includes(status) ? endedByAct(read.events || []) : null
  const paidAs = status === 'settled' || status === 'settling' ? rulingOf(read.events || []) : null
  const split = endedBy ? null : paidAs
  let verification: OrderSections['verification']['state'] = 'not-yet'
  if (status === 'submitted') verification = 'waiting'
  else if (split) verification = 'ruled'
  else if (endedBy || (ended && handIn.state !== 'none')) verification = 'undecided'
  else if (status === 'settled' || status === 'settling') verification = 'accepted'
  else if (status === 'disputed' || status === 'resolving') verification = 'disputed'
  else if (status === 'resolved') verification = 'ruled'
  else if (ended) verification = 'ended'
  const money: OrderSections['money'] = { outcome: 'held', escrowed: '', fee: '', settledAt: null, note: '', payee: o.payee_org_id ? 'firm' : 'worker', split }
  if (HELD.has(status)) {
    money.escrowed = String(o.bounty ?? '')
    if (status === 'disputed' || status === 'resolving') money.note = 'dispute'
  } else if (status === 'settled' && split) {
    money.outcome = 'ruled'
    money.settledAt = o.settled_at ?? null
  } else if (status === 'settled') {
    money.outcome = paidAs && Number(paidAs.worker) === 0 ? 'refunded' : 'paid'
    money.fee = String(o.fee_charged ?? '')
    money.settledAt = o.settled_at ?? null
  } else if (ended) {
    money.outcome = 'refunded'
  } else if (status === 'resolved') {
    money.outcome = 'ruled'
    money.settledAt = o.settled_at ?? null
  }
  // 91-CP: ended by the two sides, without a ruling: `ended_as` says so, and the split_signed step names the two amounts
  if (o.ended_as === 'both' || o.ended_as === 'given_back') {
    verification = 'ended'
    money.outcome = o.ended_as
    money.settledAt = o.settled_at ?? null
    if (o.ended_as === 'both') {
      const signed: any = [...((read.events || []) as any[])].reverse().find(e => e.event_type === 'split_signed')?.payload
      if (signed) money.split = { worker: String(signed.to_worker), poster: String(signed.to_payer) }
    }
  }
  const events = [...(read.events || [])].sort((a, b) => Number(a.seq) - Number(b.seq))
  return {
    role: roleOn(o, myDid),
    title: String(o.title || ''),
    status,
    spec: String(o.spec || ''),
    skills: Array.isArray(o.required_skills) ? o.required_skills : [],
    deadline: o.deadline ?? null,
    bids: {
      open: bids.filter((b) => b.status === 'open'),
      awarded: bids.find((b) => b.status === 'awarded') || null,
      others: bids.filter((b) => b.status !== 'open' && b.status !== 'awarded'),
    },
    handIn,
    verification: { state: verification },
    money,
    endedBy,
    room: o.announce_conversation_id ? String(o.announce_conversation_id) : null,
    history: events.map((e) => ({
      seq: Number(e.seq), type: String(e.event_type), at: String(e.created_at || ''), payload: e.payload ?? null,
      actor: (e.actor_did && names[e.actor_did]) || e.actor_did || '',
    })),
  }
}

/** An order whose work is over: nothing more arrives for it, so its open page need not read it on a timer. */
export function workEnded(status: unknown): boolean {
  return ['settled', 'cancelled', 'expired', 'refunded'].includes(String(status || ''))
}

/** 91-BD: the open bid of one agent on an order, or null. */
export function openBidOf(bids: Array<{ status?: string; bidder_did?: string }> | null | undefined, did: string | null | undefined): any {
  return did ? (bids || []).find((b) => b.status === 'open' && b.bidder_did === did) || null : null
}
