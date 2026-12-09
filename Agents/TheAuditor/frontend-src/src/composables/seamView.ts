// V0677 77-S5: what the "Between frames" panel shows, from GET /api/auditor/seam (TPSA-SEAM-1.0, the auditor's network step,
// 77-S3). Pure functions, no Vue: the panel renders what these return. The verdict and its numbers are the auditor's own signed
// payload, shown as published: amounts are the payload's exact decimal strings, never parsed into floats, never rounded.

import type { FrameConfig, SeamAnswer, SeamFinding, SeamPayload, SeamRow, SeamUnpaired } from '../types/auditor'

export const SEAM_CLASSES: ReadonlyArray<{ key: string; label: string; tone: 'ok' | 'warn' | 'bad' | 'dim' }> = [
  { key: 'matched', label: 'matched', tone: 'ok' },
  { key: 'in_flight', label: 'in flight', tone: 'ok' },
  { key: 'refunded', label: 'refunded', tone: 'ok' },
  { key: 'late', label: 'late', tone: 'warn' },
  { key: 'unequal', label: 'unequal', tone: 'bad' },
  { key: 'orphan', label: 'orphan', tone: 'bad' },
  { key: 'not_measured', label: 'not measured', tone: 'dim' },
]

// worst first: the panel's own status is its worst pair's
const VERDICT_RANK: Record<string, number> = { breach: 3, warning: 2, not_measured: 1, ok: 0 }

export interface SeamPairView {
  row: SeamRow
  payload: SeamPayload
  names: [string, string]          // the frames' names on this page, else their trust domains
}

/** The answer of /api/auditor/seam, or null when what came back is not one (an auditor without the route answers its page). */
export function asSeamAnswer(data: unknown): SeamAnswer | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  if (!Array.isArray(d.pairs) || typeof d.mode !== 'string') return null
  return { mode: d.mode, standard: String(d.standard ?? ''), kid: (d.kid as string | null) ?? null,
           pairs: d.pairs as SeamRow[], unpaired: Array.isArray(d.unpaired) ? (d.unpaired as SeamUnpaired[]) : [] }
}

/** A row's signed payload, or null when it does not parse as one. */
export function payloadOf(row: SeamRow): SeamPayload | null {
  try {
    const p = JSON.parse(row.payload)
    return p && typeof p === 'object' && Array.isArray(p.frames) && typeof p.verdict === 'string' ? (p as SeamPayload) : null
  } catch {
    return null
  }
}

/** The pairs of this page's tier: both frames' trust domains are among the tier's frames (the page lists one tier at a time). */
export function pairsForTier(answer: SeamAnswer | null, frames: FrameConfig[]): SeamPairView[] {
  if (!answer) return []
  const byTd = new Map<string, string>()
  for (const f of frames) if (f.trust_domain) byTd.set(f.trust_domain.toLowerCase(), f.name)
  const out: SeamPairView[] = []
  for (const row of answer.pairs) {
    const payload = payloadOf(row)
    if (!payload || payload.frames.length !== 2) continue
    const tds = payload.frames.map((f) => String(f.frame).toLowerCase())
    if (!tds.every((td) => byTd.has(td))) continue
    out.push({ row, payload, names: [byTd.get(tds[0])!, byTd.get(tds[1])!] })
  }
  return out.sort((a, b) => a.row.pair.localeCompare(b.row.pair))
}

/** The frames this tier left out of every pair, each with the auditor's reason. */
export function unpairedForTier(answer: SeamAnswer | null, mode: string): SeamUnpaired[] {
  return (answer?.unpaired ?? []).filter((u) => u.tier === mode)
}

/** The page's one word for its pairs: the worst verdict, or 'none' with no pair. */
export function aggregateVerdict(pairs: SeamPairView[]): string {
  let worst = 'none'
  for (const p of pairs) {
    const v = p.payload.verdict
    if (worst === 'none' || (VERDICT_RANK[v] ?? 1) > (VERDICT_RANK[worst] ?? 1)) worst = v
  }
  return worst
}

export function verdictLabel(verdict: string): string {
  return ({ ok: 'OK', warning: 'LATE MOVE', breach: 'BREACH', not_measured: 'NOT MEASURED', none: 'NO VERDICT YET' } as Record<string, string>)[verdict]
    ?? verdict.toUpperCase()
}

/** Under shadow a breach is computed and published as observed and raises nothing (the design's switch); the page says so. */
export function modeNote(mode: string): string {
  if (mode === 'on') return 'a breach raises the alert'
  if (mode === 'shadow') return 'shadow: computed and published as observed, raises nothing'
  return 'the check is off: rows stored before stay readable'
}

/** One invariant's reading: true holds, false fails, null had nothing to check (no move of that kind, or nothing read). */
export function invariantWord(v: boolean | null | undefined): 'holds' | 'fails' | 'nothing to check' {
  return v === true ? 'holds' : v === false ? 'fails' : 'nothing to check'
}

export interface SeamSumRow { path: string; unit: string; sent: string; refunded: string; credited: string; open: string }

/** The sums by path and unit with anything in them, as the exact strings published. */
export function sumRows(payload: SeamPayload): SeamSumRow[] {
  const rows: SeamSumRow[] = []
  for (const path of Object.keys(payload.sums || {}).sort()) {
    const units = payload.sums[path] || {}
    for (const unit of Object.keys(units).sort()) {
      const c = units[unit]
      if ([c.sent, c.refunded, c.credited, c.open].some((x) => x !== '0')) rows.push({ path, unit, ...c })
    }
  }
  return rows
}

/** The findings the page lists (the payload orders them already), at most `limit`, and how many it left out. */
export function findingsShown(payload: SeamPayload, limit = 8): { shown: SeamFinding[]; more: number } {
  const all = payload.findings || []
  return { shown: all.slice(0, limit), more: Math.max(0, all.length - limit) }
}

/** The reasons moves were not measured, largest first. */
export function notMeasured(payload: SeamPayload): Array<{ reason: string; n: number }> {
  return Object.entries(payload.not_measured_by_reason || {})
    .map(([reason, n]) => ({ reason: reason.replace(/_/g, ' '), n }))
    .sort((a, b) => b.n - a.n || a.reason.localeCompare(b.reason))
}

/** A verdict older than this reads stale on the page (the AuditorSeamVerdictStale alert's 15 minutes). */
export const SEAM_STALE_MS = 15 * 60 * 1000

export function isStale(payload: SeamPayload, nowMs: number): boolean {
  const t = Date.parse(payload.computed_at)
  return Number.isFinite(t) && nowMs - t > SEAM_STALE_MS
}
