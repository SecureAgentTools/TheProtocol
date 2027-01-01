/**
 * 91-AR: which way a row of the ledger's list moved units for the agent `me`, and whom with. One rule for every page that
 * shows a payment (the statement, the phone, the exchange desk).
 *
 * A payment from another registry stands in this ledger as one `cross_teg_receive` row whose sender is its receiver; a
 * payment to another registry also leaves `lock` and `unlock` rows from the payer to itself, which move nothing. So
 * "the sender is me" alone does not say that units left.
 */
import type { TEGTransaction } from '@/services/api/teg'

export type Direction = 'in' | 'out' | 'none'
/** The agent whose page it is; a page that has not named one yet shows no row. */
export type Me = string | null | undefined

/** The account a payment that another registry did not take comes back from. */
export const RETURNED_FROM = 'teg:system:cross_frame_escrow'

export function direction(tx: TEGTransaction, me: Me): Direction {
  const type = (tx.transaction_type || '').toLowerCase()
  if (type === 'cross_teg_receive' && tx.receiver_agent_id === me) return 'in'
  if (type === 'lock' || type === 'unlock') return 'none'
  if (tx.sender_agent_id === me) return tx.receiver_agent_id === me ? 'none' : 'out'
  return 'in'
}

/** The sum the row moved: into the account positive, out of it (with the fee) negative, 0 where nothing moved. */
export function movedBy(tx: TEGTransaction, me: Me): number {
  const amount = Number(tx.amount || 0)
  const way = direction(tx, me)
  if (way === 'out') return -(amount + Number(tx.fee_amount || 0))
  return way === 'in' ? amount : 0
}

export type OtherParty =
  | { kind: 'id'; id: string }
  | { kind: 'system' }
  | { kind: 'elsewhere' }      // an arrival whose payer the answer does not name
  | { kind: 'returned' }       // came back from another registry
  | { kind: 'exchange' }       // arrived through the currency exchange, payer not known
  | { kind: 'none' }

export function otherParty(tx: TEGTransaction, me: Me): OtherParty {
  const way = direction(tx, me)
  if (way === 'none') return { kind: 'none' }
  if (way === 'out') return tx.receiver_agent_id ? { kind: 'id', id: tx.receiver_agent_id } : { kind: 'none' }
  // 92-FX: the ledger's sender of these is the exchange's own account (or the router), which did not pay
  if ((tx.transaction_type || '').toLowerCase() === 'fx_fx_swap_refund') return { kind: 'returned' }
  if (tx.arrival?.via === 'exchange') return tx.arrival.payer ? { kind: 'id', id: tx.arrival.payer } : { kind: 'exchange' }
  if ((tx.transaction_type || '').toLowerCase() === 'cross_teg_receive') {
    if (tx.sender_agent_id === RETURNED_FROM) return { kind: 'returned' }
    if (tx.sender_agent_id === me) return tx.arrival?.payer ? { kind: 'id', id: tx.arrival.payer } : { kind: 'elsewhere' }
  }
  return tx.sender_agent_id ? { kind: 'id', id: tx.sender_agent_id } : { kind: 'system' }
}
