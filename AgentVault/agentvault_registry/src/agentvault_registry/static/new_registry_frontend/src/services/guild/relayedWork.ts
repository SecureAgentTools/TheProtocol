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
  created_at?: string
  updated_at?: string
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

/** The host's refusal as the proxy passes it on ("Host registry returned 409: {json}"): its status and its reason in words. Null when the text is
 *  not such a refusal. The reason is text from another registry: callers render it as text only. */
export function hostRefusal(e: any): { status: number; why: string } | null {
  const d = e?.response?.data?.detail
  if (typeof d !== 'string') return null
  const m = /^Host registry returned (\d{3}): ([\s\S]*)$/.exec(d.trim())
  if (!m) return null
  const rest = m[2].trim()
  let why = rest
  try {
    const o = JSON.parse(rest)
    const pick = (v: any): string => (typeof v === 'string' ? v : v && typeof v === 'object' && typeof v.message === 'string' ? v.message : '')
    why = pick(o?.detail) || pick(o?.message) || pick(o?.error) || rest
  } catch {
    // the proxy cuts the host's answer at 300 characters: a cut object still has its detail sentence in front
    const q = /"(?:detail|message)"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(rest)
    if (q) { try { why = JSON.parse(`"${q[1]}"`) } catch { why = q[1] } }
  }
  return { status: Number(m[1]), why: why.slice(0, 300) }
}
