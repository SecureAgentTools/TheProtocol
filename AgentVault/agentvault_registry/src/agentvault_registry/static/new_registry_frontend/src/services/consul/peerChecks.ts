/**
 * V0679 79-CDS (N1): an operator's compliance checks summary, as its parent frame keeps it (consul_admin's peer row and detail:
 * `peer_checks`, `peer_checks_at`), and this registry's own checks for the Command Center's chip.
 *
 * The summary is counts only: per check its mode, its last cycle and its counts by state. `audit_grants` carries no counts
 * (its counts would say that an organization on the operator is being audited), so it is listed and never summed.
 * What the frame's admin sees here is that an operator has a drift; where they act is the operator's own console.
 */
import type { ComplianceChecksOverview } from '@/services/api/consulApi'

export const CHECK_STATES = ['ok', 'drift', 'soon', 'unreadable', 'not_applicable'] as const
export type CheckState = (typeof CHECK_STATES)[number]

export interface PeerCheckEntry {
  mode: string | null
  last_cycle: string | null
  counts?: Partial<Record<CheckState, number>>
}

export interface PeerChecksSummary {
  at: string | null
  master_mode: string | null
  checks: Record<string, PeerCheckEntry>
}

export interface PeerCheckRow {
  name: string
  mode: string | null
  lastCycle: string | null
  counts: Partial<Record<CheckState, number>> | null
  /** true where the operator sends no counts by design (audit_grants) */
  countsWithheld: boolean
}

const LABEL: Record<CheckState, string> = { ok: 'ok', drift: 'drift', soon: 'soon', unreadable: 'unreadable', not_applicable: 'not applicable' }

/** The counts of every check that sends them, added up. */
export function peerChecksTotals(summary: PeerChecksSummary | null | undefined): Record<CheckState, number> | null {
  if (!summary || typeof summary !== 'object' || !summary.checks) return null
  const out = { ok: 0, drift: 0, soon: 0, unreadable: 0, not_applicable: 0 } as Record<CheckState, number>
  for (const e of Object.values(summary.checks)) {
    if (!e || !e.counts) continue
    for (const s of CHECK_STATES) out[s] += Number.isFinite(e.counts[s]) ? (e.counts[s] as number) : 0
  }
  return out
}

function hhmmZ(iso: string): string | null {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return null
  return `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}Z`
}

function age(fromIso: string, now: Date): string | null {
  const t = new Date(fromIso).getTime()
  if (Number.isNaN(t)) return null
  const m = Math.max(0, Math.round((now.getTime() - t) / 60000))
  if (m < 60) return `${m} min`
  const h = Math.round(m / 60)
  return h < 48 ? `${h} h` : `${Math.round(h / 24)} days`
}

/** A summary older than two of the frame's polls is stale: the line says how old it is. */
export function isStale(readAt: string | null | undefined, pollSeconds: number, now: Date = new Date()): boolean {
  if (!readAt) return false
  const t = new Date(readAt).getTime()
  if (Number.isNaN(t)) return false
  return now.getTime() - t > 2 * Math.max(60, pollSeconds || 21600) * 1000
}

/**
 * The tile's line, e.g. "4 ok · 1 drift · 1 unreadable (read 15:02Z)". States with no reading are left out; a summary whose checks
 * hold no counted reading says so. A stale one says how old it is. No summary at all: null (the caller says "no summary").
 */
export function peerChecksLine(summary: PeerChecksSummary | null | undefined, readAt: string | null | undefined,
                               pollSeconds: number, now: Date = new Date()): string | null {
  const totals = peerChecksTotals(summary)
  if (!totals) return null
  const parts = CHECK_STATES.filter((s) => totals[s] > 0).map((s) => `${totals[s]} ${LABEL[s]}`)
  const body = parts.length ? parts.join(' · ') : 'no counted readings'
  if (!readAt) return body
  if (isStale(readAt, pollSeconds, now)) return `${body} (read ${age(readAt, now) ?? '?'} ago, stale)`
  const at = hhmmZ(readAt)
  return at ? `${body} (read ${at})` : body
}

/** True when the summary holds a drift or an unreadable reading: the tile marks it. */
export function peerChecksAlarm(summary: PeerChecksSummary | null | undefined): boolean {
  const t = peerChecksTotals(summary)
  return !!t && (t.drift > 0 || t.unreadable > 0)
}

/** The drawer's rows, one per check, in name order. */
export function peerChecksRows(summary: PeerChecksSummary | null | undefined): PeerCheckRow[] {
  if (!summary || !summary.checks) return []
  return Object.keys(summary.checks).sort().map((name) => {
    const e = summary.checks[name] || ({} as PeerCheckEntry)
    return { name, mode: e.mode ?? null, lastCycle: e.last_cycle ?? null, counts: e.counts ?? null, countsWithheld: !e.counts }
  })
}

/** One row's counts, e.g. "2 ok · 1 drift", or the reason there are none. */
export function rowCounts(r: PeerCheckRow): string {
  if (r.countsWithheld) return r.name === 'audit_grants' ? 'counts not shared (audit grants)' : 'no counts sent'
  const parts = CHECK_STATES.filter((s) => (r.counts?.[s] ?? 0) > 0).map((s) => `${r.counts?.[s]} ${LABEL[s]}`)
  return parts.length ? parts.join(' · ') : 'no readings'
}

/** The Command Center's chip: how many of this registry's checks hold a drift or an unreadable reading. */
export function checksNeedingALook(overview: ComplianceChecksOverview | null | undefined): number | null {
  if (!overview || !Array.isArray(overview.checks)) return null
  return overview.checks.filter((c) => !!c.counts && ((c.counts.drift ?? 0) > 0 || (c.counts.unreadable ?? 0) > 0)).length
}
