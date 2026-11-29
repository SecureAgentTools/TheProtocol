/**
 * V0669 T14 (order gwo_4edace53): the sections of the desktop page of one Guild order, derived from GET /guild/orders/{id}. Pure.
 *
 * The page's data layer is the one the phone's work view and the board already use: guildApi.detail for the read, services/guildActions (actionsFor, the one brain
 * of who may do what) for the doors, composables/useGuildLabels for their words. This module only arranges what the read returns into the sections the page shows:
 * the order and its spec, the bids, the hand-in, the verification, escrow and settlement, the room, the history.
 */
import { roleOn, type GuildRole } from './guildActions'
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
  verification: { state: 'not-yet' | 'waiting' | 'accepted' | 'disputed' | 'ruled' | 'ended' }
  money: { outcome: 'held' | 'paid' | 'refunded' | 'ruled'; escrowed: string; fee: string; settledAt: string | null; note: string;
           /** who a paid order paid: the worker, or the organization's treasury on a firm order */ payee: 'worker' | 'firm';
           /** a ruling's split, as the settled event states it; null for any other end */ split: { worker: string; poster: string } | null }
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
  const split = status === 'settled' || status === 'settling' ? rulingOf(read.events || []) : null
  let verification: OrderSections['verification']['state'] = 'not-yet'
  if (status === 'submitted') verification = 'waiting'
  else if (split) verification = 'ruled'
  else if (status === 'settled' || status === 'settling') verification = 'accepted'
  else if (status === 'disputed' || status === 'resolving') verification = 'disputed'
  else if (status === 'resolved') verification = 'ruled'
  else if (status === 'cancelled' || status === 'expired') verification = 'ended'
  const money: OrderSections['money'] = { outcome: 'held', escrowed: '', fee: '', settledAt: null, note: '', payee: o.payee_org_id ? 'firm' : 'worker', split }
  if (HELD.has(status)) {
    money.escrowed = String(o.bounty ?? '')
    if (status === 'disputed' || status === 'resolving') money.note = 'dispute'
  } else if (status === 'settled' && split) {
    money.outcome = 'ruled'
    money.settledAt = o.settled_at ?? null
  } else if (status === 'settled') {
    money.outcome = 'paid'
    money.fee = String(o.fee_charged ?? '')
    money.settledAt = o.settled_at ?? null
  } else if (status === 'cancelled' || status === 'expired') {
    money.outcome = 'refunded'
  } else if (status === 'resolved') {
    money.outcome = 'ruled'
    money.settledAt = o.settled_at ?? null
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
    room: o.announce_conversation_id ? String(o.announce_conversation_id) : null,
    history: events.map((e) => ({
      seq: Number(e.seq), type: String(e.event_type), at: String(e.created_at || ''), payload: e.payload ?? null,
      actor: (e.actor_did && names[e.actor_did]) || e.actor_did || '',
    })),
  }
}
