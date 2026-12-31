/**
 * V0688 88-TD part 1: the orders this registry's agents bid on at another registry.
 *
 * The cross-registry proxy forwards a bid to the registry that hosts the order, and since 0332 this registry keeps one row per accepted bid
 * (GET /guild/cross-registry/mine). Once such an order is awarded the work shows on the desk as a contract mirror: the mirror names the registry
 * that holds it, its provider and its title, never the Guild order. `matchesForReplica` is the one rule that finds the order again, and it never
 * chooses between two: the console hands work in only when exactly one of the agent's bids fits.
 */

export interface RelayedWork {
  order_id: string
  host_key: string
  host_registry: string
  host_name: string | null
  partner: boolean
  bidder_did: string
  price: string | null
  title: string | null
  /* 91-BD: the version of the bid as that registry last answered (a change or a take-back names it); null on a row from before */
  bid_version?: number | null
  /* 91-BD: the bid was placed for an organization: there it is taken back and placed again, never changed */
  for_org?: boolean | null
  /* 90-GD: where the work stands as the host last said. Null means one of two things: the bid still waits for an answer, or its registry has not
     said (a registry on a release before V0690 never does), so words about a null must be true in both cases */
  state?: string | null
  created_at?: string
  updated_at?: string
  /* 91-CP: as the read the host gives says it (DESIGN_91CH section 14.3); absent from a registry on an earlier release */
  status?: string | null
  proposals?: import('@/services/work/ways').Proposal[] | null
  ways?: { payer?: import('@/services/work/ways').Ways; worker?: import('@/services/work/ways').Ways } | null
  currency?: string | null
}

/** A registry's hostname, lower case: the same registry however its address is written (scheme, port, trailing slash). */
export function hostKey(url?: string | null): string {
  const u = String(url || '').trim().replace(/\/+$/, '')
  if (!u) return ''
  try { return new URL(u.includes('://') ? u : `https://${u}`).hostname.toLowerCase() } catch { return u.toLowerCase() }
}

/** The rows a contract mirror may belong to: the registry that holds it, the provider and the title all equal. A mirror names the registry that holds it
 *  by that registry's name in this one's peer list ("Sandbox Alpha"), which is what a row keeps as its host name too; an address is read as well, for a
 *  mirror that carries one. A mirror with no title, or a bid recorded without one, matches nothing. */
export function matchesForReplica(
  rows: RelayedWork[], replica: { home_registry?: string | null; provider_did?: string | null; title?: string | null },
): RelayedWork[] {
  const title = cut(replica.title)
  const home = String(replica.home_registry || '').trim()
  if (!title || !home || !replica.provider_did) return []
  const name = home.toLowerCase()
  const host = hostKey(home)
  const sameRegistry = (r: RelayedWork) => (host && r.host_key === host) || (!!r.host_name && r.host_name.trim().toLowerCase() === name)
  return rows.filter((r) => sameRegistry(r) && r.bidder_did === replica.provider_did && cut(r.title) === title)
}

/** A title as this registry keeps it: trimmed, and cut at 200 (the record's own cap; a host that does not cap would otherwise turn a real match into a miss). */
export const TITLE_MAX = 200
const cut = (t?: string | null): string => String(t || '').trim().slice(0, TITLE_MAX)

/** The host's refusal as the proxy hands it on: its status, its sentence (`detail`) and the registry that said it (`refused_by`).
 *  Null for any other answer, among them one that says no answer came. The sentence is text from another registry: callers render it
 *  as text only. */
export function hostRefusal(e: any): { status: number; why: string; host: string } | null {
  const data = e?.response?.data
  if (!data?.refused_by || typeof data.detail !== 'string') return null
  return { status: Number(e.response.status), why: data.detail.slice(0, 300), host: String(data.refused_by.name || '') }
}
