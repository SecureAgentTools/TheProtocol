/**
 * V0684 84-PB (B4): reading a ledger event from the viewer's side, for Pocket's Activity: which way it moved for you, and
 * who the other party is. The page showed "Transfer 999.7" with no sign or unit, and a ledger id or a UUID where a person
 * looks for who. Pure and unit-tested: nothing here reads a store.
 */
import { classifyIdentity } from '@/services/bridge/identity'

export type Side = 'in' | 'out' | 'neutral'

export interface Viewer {
  /** The agent the page speaks for: the one picked for its own record, else the acting one. '' when none. */
  acting: string
  /** Every agent that is yours. */
  mine: ReadonlySet<string>
  nameOf: (id: string) => string | undefined
  /** What a developer wallet is called (it encodes an email, which is never shown). */
  wallet: string
}

/** A name a person reads: an agent's, a system account's words, a DID's short form. A UUID or a ledger id is not one. */
export function partyName(id: unknown, v: Viewer): string {
  if (typeof id !== 'string' || !id) return ''
  const named = v.nameOf(id)
  if (named) return named
  const c = classifyIdentity(id)
  if (c.kind === 'wallet') return v.wallet
  return c.kind === 'did' || c.kind === 'system' ? c.label : ''
}

/** Which way a transfer went: the acting agent's side when it is a party, else yours. */
export function sideOf(from: string, to: string, v: Viewer): Side {
  if (v.acting && (from === v.acting || to === v.acting)) return from === v.acting ? 'out' : 'in'
  const out = v.mine.has(from), into = v.mine.has(to)
  if (out && !into) return 'out'
  if (into && !out) return 'in'
  return 'neutral'
}

export interface BalanceMove {
  /** Unsigned; '' when nothing to show. */
  amount: string
  side: Side
  /** The agent of yours the amount belongs to. */
  self: string
  /** Who the other side of it was, when one entry says so. */
  other: string
  /** Moved between agents of yours: no way to point it. */
  between: boolean
}

/** A `LedgerBalanceChanged` event (`entries[]`: agent_did, delta_liquid, delta_staked) as the viewer saw it. Null when none
 *  of its entries is yours. A lock or an unlock (liquid and staked cancel) is shown by what left or came back to spend. */
export function balanceMove(entries: unknown, v: Viewer): BalanceMove | null {
  const list = (Array.isArray(entries) ? entries : [])
    .map((e: any) => ({ did: String(e?.agent_did || ''), liquid: Number(e?.delta_liquid || 0), staked: Number(e?.delta_staked || 0) }))
    .filter((e) => e.did && Number.isFinite(e.liquid) && Number.isFinite(e.staked))
  const acting = list.filter((e) => e.did === v.acting)
  const own = acting.length ? acting : list.filter((e) => v.mine.has(e.did))
  if (!own.length) return null
  const liquid = own.reduce((n, e) => n + e.liquid, 0)
  const total = liquid + own.reduce((n, e) => n + e.staked, 0)
  const value = total !== 0 ? total : liquid
  const side: Side = value > 0 ? 'in' : value < 0 ? 'out' : 'neutral'
  const gross = value !== 0 ? Math.abs(value) : Math.max(0, ...own.map((e) => e.liquid + e.staked))
  // the other party: the largest entry that moved the opposite way and is not one of the viewer's own
  const others = list
    .filter((e) => !own.includes(e) && total !== 0 && Math.sign(e.liquid + e.staked) === -Math.sign(total))
    .sort((a, b) => Math.abs(b.liquid + b.staked) - Math.abs(a.liquid + a.staked))
  return {
    amount: gross ? String(gross) : '', side, self: own[0].did, other: others[0]?.did || '',
    between: value === 0 && own.length > 1,
  }
}
