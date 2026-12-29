/**
 * V0690 90-GD: an agent's own bids that wait for an answer, as one list: those on this registry (GET /guild/owned, `bids`) and those on other
 * registries (GET /guild/cross-registry/mine, rows whose registry has not said what became of them). The phone's "Your work" and the desk's
 * "My work" build their rows here.
 */
import { etaChoices } from '@/services/guild/bidWords'
import type { RelayedWork } from '@/services/guild/relayedWork'
import { partyName } from '@/services/ownerParties'

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export type Waiting = { key: string; title: string; price: any; currency: string; meta: string; bid?: any; relayed?: RelayedWork }

export const hostOf = (r: RelayedWork): string => r.host_name || r.host_key

export interface Say {
  t: T
  tp: TP
  fmt: (v: any) => string
  day: (v: any) => string
  /** an agent's name by its DID, for a bid the read does not name */
  agentName: (did: string) => string
}

/** Which agent bid: as the read names it, else by the bidder's address among mine. */
export const bidAgent = (b: any, agentName: (did: string) => string): string => (b.my_parties?.[0] ? partyName(b.my_parties[0]) : agentName(b.bidder_did))

/** One line under a waiting bid of this registry: time, bond, due, and which agent bid. */
export function bidMeta(b: any, { t, tp, fmt, day, agentName }: Say): string {
  const eta = etaChoices(t, tp).find((o) => o.s === Number(b.eta_seconds))?.label
  const bond = Number(b.stake_amount || 0)
  return [
    eta ? tp('pocket.earn.doneInShort', 'done in {eta}', { eta }) : '',
    bond > 0 ? tp('guildNet.thing.bond', 'bond {amount} {unit}', { amount: fmt(b.stake_amount), unit: b.currency }) : '',
    b.deadline ? tp('pocket.earn.dueShort', 'due {day}', { day: day(b.deadline) }) : '',
    bidAgent(b, agentName),
  ].filter(Boolean).join(' · ')
}

export function waitingRows(bids: any[], relayed: RelayedWork[], say: Say): Waiting[] {
  return [
    ...bids.map((b: any) => ({ key: `here:${b.bid_id}`, title: b.title, price: b.price, currency: b.currency, meta: bidMeta(b, say), bid: b })),
    // a bid on another registry waits, or its registry has not said what became of it: the line is true either way
    ...relayed.filter((r) => !r.state).map((r) => ({ key: `${r.host_key}:${r.order_id}:${r.bidder_did}`, title: r.title || r.order_id, price: r.price ?? '',
      currency: '', meta: [say.tp('pocket.earn.noWord', 'No word from {host} yet.', { host: hostOf(r) }), say.agentName(r.bidder_did)].join(' · '), relayed: r })),
  ]
}
