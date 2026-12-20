/**
 * V0687 87-TG: Guild work between this network and another one, in the console's words. Pure.
 *
 * The registry names the other network by its root's domain: `home_root` on a bid, `worker_home_root` on a list's order, `cross_root.home_root`
 * on an order's detail, `host_root` on an order or a credential of a registry over there. No value means this network.
 */
import { payloadOf, type OrderEvent } from './disputeOf'

type TP = (key: string, fallback: string, params: Record<string, string | number>) => string

/** An agent or a registry by its name, with its network when that is another one. */
export function onNetwork(name: string, network: string | null | undefined, tp: TP): string {
  return network ? tp('guild.network.named', '{name}, on another network ({network})', { name, network }) : name
}

const UNPAID = new Set(['awarded', 'submitted', 'settling', 'disputed', 'resolving'])

export interface Crossing {
  network: string
  /** why an administrator ends this delivered order (the registry's words); '' while its parties decide it */
  waits: string
  /** the payment is still to come, with what the worker's ledger keeps for it when the award says so */
  unpaid: boolean
  kept: { amount: string; currency: string } | null
}

/** What an order's detail says of a worker on another network; null for every other order. */
export function crossingOf(order: any, events: OrderEvent[] | null | undefined): Crossing | null {
  const network = order?.cross_root?.home_root
  if (!network) return null
  const waits = String(order.waits_for_administrator || '')
  const unpaid = !waits && UNPAID.has(String(order.status))
  const award = payloadOf([...(events || [])].sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0)).filter((e) => e.event_type === 'awarded').pop())
  const kept = unpaid && award.reserved_amount ? { amount: String(award.reserved_amount), currency: String(award.reserved_currency || '') } : null
  return { network: String(network), waits, unpaid, kept }
}
