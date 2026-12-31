/**
 * services/bridge/attention.ts: what waits for a person at ANOTHER registry, counted from that registry's own answers
 * (91-IN: this registry's list is the server's, GET /api/v1/waiting). Pure and total: every entry point coerces, nothing
 * assumes a shape, and an unrecognised one yields an empty result, never an exception. §BRIDGE R14: a `.filter` on an
 * envelope that was not an array threw inside a computed and the error boundary blanked the whole Bridge.
 */

export interface AttentionMilestone { contractId: string; title: string; seq: number; amount: string; currency: string; contractTitle: string }
export interface AttentionOffer { id: string; title: string; amount: string; currency: string }

/**
 * Accept anything the contracts rail might hand back and return a real array.
 * Known shapes: `{items: [...]}` (what `/contracts/v2/mine` returns), a bare
 * array, or nothing. Anything else is not guessed at — it is treated as empty.
 */
export function coerceContracts(input: any): any[] {
  if (Array.isArray(input)) return input
  if (input && Array.isArray(input.items)) return input.items
  if (input && Array.isArray(input.contracts)) return input.contracts
  return []
}

/** Contracts OFFERED to this agent and not yet answered. */
export function offersAwaiting(input: any, actingDid: string | null): AttentionOffer[] {
  if (!actingDid) return []
  return coerceContracts(input)
    .filter(c => c && c.status === 'offered' && c.provider_did === actingDid)
    .map(c => ({ id: String(c.id), title: String(c.title ?? ''), amount: String(c.total_amount ?? ''), currency: String(c.currency ?? '') }))
}

/**
 * Work SUBMITTED to this agent as the client, awaiting release or rejection.
 * The sharpest row on the panel: money is parked in escrow while this sits.
 */
export function milestonesAwaiting(input: any, actingDid: string | null): AttentionMilestone[] {
  if (!actingDid) return []
  const out: AttentionMilestone[] = []
  for (const c of coerceContracts(input)) {
    if (!c || c.client_did !== actingDid) continue
    const ms = Array.isArray(c.milestones) ? c.milestones : []
    for (const m of ms) {
      if (m && m.status === 'submitted') {
        out.push({
          contractId: String(c.id), contractTitle: String(c.title ?? ''),
          title: String(m.title ?? ''), seq: Number(m.seq),
          amount: String(m.amount ?? ''), currency: String(c.currency ?? ''),
        })
      }
    }
  }
  return out
}

const arr = (x: any): any[] => (Array.isArray(x) ? x : (x && Array.isArray(x.items) ? x.items : []))
const str = (x: any): string => (x === null || x === undefined ? '' : String(x))
export interface GuildAwaiting {
  bidsToAward: Array<{ id: string; title: string; bids: number }>
  toVerify: Array<{ id: string; title: string; bounty: string; currency: string }>
}

/**
 * The two guild states that wait for the person's own decision, from one `guild/mine` answer:
 *   · you posted work and bids are in       -> you must award
 *   · a worker submitted                    -> you must verify (and units move)
 * Work awarded to your agent is the agent's to do, not yours to decide (91-IN), and everything else about an order is status.
 */
export function guildAwaiting(mine: any, actingDid: string | null): GuildAwaiting {
  const out: GuildAwaiting = { bidsToAward: [], toVerify: [] }
  if (!actingDid) return out
  const orders = arr(mine && (mine as any).orders ? (mine as any).orders : mine)
  for (const o of orders) {
    if (!o) continue
    const st = str(o.status).toLowerCase()
    const poster = str(o.poster_did)
    const base = { id: str(o.id), title: str(o.title), bounty: str(o.bounty), currency: str(o.currency) }
    if (poster === actingDid && st === 'open' && Number(o.bid_count || 0) > 0) {
      out.bidsToAward.push({ id: base.id, title: base.title, bids: Number(o.bid_count) })
    } else if (poster === actingDid && (st === 'submitted' || st === 'delivered')) {
      out.toVerify.push(base)
    }
  }
  return out
}

/** Human "2d 4h" / "3h" / "12m". Returns '' when there is no deadline to state. */
export function humanLeft(msLeft: number | null | undefined): string {
  if (msLeft === null || msLeft === undefined || !Number.isFinite(msLeft) || msLeft <= 0) return ''
  const m = Math.floor(msLeft / 60000)
  if (m < 60) return `${m}m`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h`
  return `${Math.floor(h / 24)}d ${h % 24}h`
}


/* ═══════════════════════════════════════════════════════════════════════════
 * §BRIDGE R15.4 — ATTENTION ACROSS THE REGISTRIES YOU CAN ACT ON.
 *
 * "your agents" is not a single-registry fact. The list's server reads this
 * registry only, so what waits on another one is counted here and named.
 *
 * WHERE THE REGISTRY LIST COMES FROM, AND WHY NOT THE DIRECTORY.
 * `/admin/command/registry-directory` is admin-gated, so it cannot drive a
 * feature every developer should have. The imported agent CREDENTIALS already
 * carry `registry_url` — and that is also the only correct source: R11 #12
 * measured that the four renamed peers answer on their ORIGINAL host, so a URL
 * built from a registry's display name points at nothing. Read the address the
 * credential was issued with; never construct one.
 *
 * It also scopes itself honestly: these are exactly the registries you hold an
 * agent on, which is exactly where something can be waiting on you.
 * ═══════════════════════════════════════════════════════════════════════════ */

export interface ForeignGroup { origin: string; host: string; agents: any[] }

/**
 * Group stored credentials by foreign origin. Same-origin agents are NOT
 * foreign and must never be re-fetched over the network — the local queue
 * already covers them.
 */
export function foreignRegistryGroups(all: any, currentOrigin: string, cap = 6): ForeignGroup[] {
  const byOrigin = new Map<string, any[]>()
  const creds = all && typeof all === 'object' ? Object.values(all) : []
  for (const c of creds as any[]) {
    if (!c || !c.client_id || !c.client_secret) continue      // cannot mint: not reachable
    const raw = str(c.registry_url)
    if (!raw) continue
    let origin = ''
    try { origin = new URL(raw).origin } catch { continue }   // never guess at a malformed URL
    if (!origin || origin === currentOrigin) continue
    if (!byOrigin.has(origin)) byOrigin.set(origin, [])
    byOrigin.get(origin)!.push(c)
  }
  const out: ForeignGroup[] = []
  for (const [origin, agents] of byOrigin) {
    let host = origin
    try { host = new URL(origin).host } catch { /* keep the origin */ }
    out.push({ origin, host, agents })
  }
  // Bounded on purpose: this fans out real requests, and a fleet of fifteen
  // registries must not turn opening a panel into fifteen round trips.
  return out.sort((a, b) => a.host.localeCompare(b.host)).slice(0, cap)
}

/** What waits for the person at one other registry, for one of their agents there. */
export function foreignNeedsCount(contracts: any, guildMine: any, did: string | null): number {
  const g = guildAwaiting(guildMine, did)
  return offersAwaiting(contracts, did).length
    + milestonesAwaiting(contracts, did).length
    + g.bidsToAward.length + g.toVerify.length
}
