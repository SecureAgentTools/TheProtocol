/**
 * V0679 79-CDG (design 4.3, N4): the Galactic Command map's compliance badge per registry, from the compliance monitor's own data:
 * the checks route (this registry's readings, and its readings about each peer) and the compliance overview (each polled peer's row, with
 * the summary an operator answers its parent, 79-CDS). No read of its own: the view reads those two routes and hands them here.
 *
 *   this registry   its own readings, every check, added up by state
 *   a polled peer   this registry's readings about it (subjects of kind `peer` with its peer row's id) and, for its own operators, the
 *                   summary the operator answered (counts only; audit grants send none)
 *   a registry this frame does not poll: no badge
 * The badge is the worst state (drift, then unreadable, then soon) with its count, or `quiet`. A read that failed is `unread` on every
 * badge, never quiet. The checks lists only the readings in an alarm state, so a peer with none of them reads quiet.
 * Pure: no store, no request; the map is never driven in a browser (the do-not-Playwright list), so this module carries the logic.
 */
import type { DirectoryEntry } from '@/services/api/command'
import type { ComplianceChecksOverview, ComplianceOverview, PeerComplianceRow } from '@/services/api/consulApi'
import { peerChecksTotals } from '@/services/consul/peerChecks'

export type BadgeState = 'quiet' | 'soon' | 'unreadable' | 'drift' | 'unread'
export interface BadgeCounts { drift: number; unreadable: number; soon: number }
export interface ComplianceBadge {
  state: BadgeState
  /** the count of the worst state (0 when quiet or unread) */
  count: number
  counts: BadgeCounts
  /** whose counts: this registry's own; a peer that answered its summary; a peer that answers none */
  source: 'self' | 'peer_with_summary' | 'peer_without_summary'
  /** the monitor's ?peer= that opens this peer's drawer (null for this registry itself) */
  peer: string | null
  title: string
}

const WORST: Array<keyof BadgeCounts> = ['drift', 'unreadable', 'soon']

function zero(): BadgeCounts { return { drift: 0, unreadable: 0, soon: 0 } }

function settle(counts: BadgeCounts): { state: BadgeState; count: number } {
  for (const s of WORST) if (counts[s] > 0) return { state: s, count: counts[s] }
  return { state: 'quiet', count: 0 }
}

/** "1 drift · 2 unreadable", or the sentence for a quiet one. */
export function countsText(counts: BadgeCounts): string {
  const parts = WORST.filter((s) => counts[s] > 0).map((s) => `${counts[s]} ${s}`)
  return parts.length ? parts.join(' · ') : 'nothing in drift, soon or unreadable'
}

/** The deck chip's short word: "ok", "1 drift", "not read". */
export function badgeShort(b: ComplianceBadge): string {
  if (b.state === 'unread') return 'not read'
  if (b.state === 'quiet') return 'ok'
  return `${b.count} ${b.state}`
}

const fold = (s: unknown) => String(s ?? '').trim().toLowerCase()

/** The overview row for a directory entry: by its peer row's name (the entry's key is the lowercased peer-row name, and its match names),
 *  else by display name. None: this frame does not poll it. */
export function rowFor(entry: DirectoryEntry, peers: PeerComplianceRow[]): PeerComplianceRow | null {
  const names = new Set([entry.key, entry.name, ...(entry.match?.names ?? [])].map(fold).filter(Boolean))
  return peers.find((p) => names.has(fold(p.peer_name))) ?? peers.find((p) => names.has(fold(p.display_name))) ?? null
}

export function badgesFor(entries: DirectoryEntry[], checks: ComplianceChecksOverview | null, overview: ComplianceOverview | null,
                          failed: boolean): Record<string, ComplianceBadge> {
  const out: Record<string, ComplianceBadge> = {}
  if (failed || !checks || !overview) {
    for (const e of entries) {
      out[e.key] = { state: 'unread', count: 0, counts: zero(), source: e.is_local ? 'self' : 'peer_without_summary', peer: null,
                     title: 'Compliance: not read (the compliance monitor\'s data could not be read)' }
    }
    return out
  }
  const peers = overview.peers ?? []
  for (const e of entries) {
    if (e.is_local) {
      const c = zero()
      for (const ch of checks.checks ?? []) for (const s of WORST) c[s] += ch.counts?.[s] ?? 0
      const { state, count } = settle(c)
      out[e.key] = { state, count, counts: c, source: 'self', peer: null, title: `Compliance of this registry: ${countsText(c)}` }
      continue
    }
    const row = rowFor(e, peers)
    if (!row || !row.has_compliance_record || row.peer_registry_id == null) continue      // not polled here: no badge
    const id = String(row.peer_registry_id)
    const c = zero()
    for (const ch of checks.checks ?? []) {
      for (const r of ch.subjects ?? []) {
        if (r.subject?.kind === 'peer' && String(r.subject.id) === id && (WORST as string[]).includes(r.state)) c[r.state as keyof BadgeCounts] += 1
      }
    }
    const shared = peerChecksTotals(row.peer_checks ?? null)
    if (shared) for (const s of WORST) c[s] += shared[s]
    const { state, count } = settle(c)
    const source = shared ? 'peer_with_summary' : 'peer_without_summary'
    const note = shared ? ', with the checks summary it answered' : (row.role === 'operator' ? '; it answered no checks summary' : '')
    out[e.key] = { state, count, counts: c, source, peer: row.operator_id,
                   title: `Compliance of ${row.display_name}: ${countsText(c)} (this registry's readings about it${note})` }
  }
  return out
}
