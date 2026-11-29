// V0677 77-S5: the FX Desk's one line on the seam between two frames (TPSA-SEAM-1.0). The registry passes on the independent
// auditor's signed rows for the pairs it is in (GET /admin/supply-auditor/seam); this reads each row's payload for the line.
// Pure, no Vue. The numbers are the auditor's own; nothing here recomputes a verdict (check_seam in the SDK does).

export interface SeamDeskRow {
  id: number
  pair: string
  ts: string
  payload: string
  digest: string
  prev_digest: string | null
  signature: string
  kid: string
}

/** The registry's answer when the auditor publishes seam verdicts (`available: false` reads as null in the service). */
export interface SeamDeskAnswer {
  available: true
  auditor: string
  trust_domain: string
  mode: string
  standard?: string | null
  kid?: string | null
  pairs: SeamDeskRow[]
}

export interface SeamLine {
  pair: string
  other: string                 // the other frame's trust domain
  verdict: string               // ok | warning | breach | not_measured, as published
  tone: 'ok' | 'warn' | 'bad' | 'dim'
  matched: number
  inFlight: number              // in flight + refunded: healthy and not yet (or never) credited
  late: number
  broken: number                // unequal + orphan: the breach classes
  notMeasured: number
  findings: number
  computedAt: string
  stale: boolean                // older than the auditor's stale alert (15 minutes)
  mode: string
  link: string                  // the signed row on the auditor
}

export const SEAM_STALE_MS = 15 * 60 * 1000

const TONE: Record<string, SeamLine['tone']> = { ok: 'ok', warning: 'warn', breach: 'bad', not_measured: 'dim' }

/** One line per pair this registry is in, the pair's newest verdict; a row whose payload does not parse is left out. */
export function seamLines(answer: SeamDeskAnswer | null, nowMs: number): SeamLine[] {
  if (!answer || !Array.isArray(answer.pairs)) return []
  const own = (answer.trust_domain || '').toLowerCase()
  const out: SeamLine[] = []
  for (const row of answer.pairs) {
    let p: any
    try { p = JSON.parse(row.payload) } catch { continue }
    if (!p || typeof p !== 'object' || typeof p.verdict !== 'string' || !p.counts) continue
    const c = (k: string) => Number(p.counts[k] ?? 0) || 0
    const sides = String(row.pair || '').toLowerCase().split('~')
    const t = Date.parse(p.computed_at)
    out.push({
      pair: row.pair,
      other: sides.find((s) => s !== own) ?? sides[0] ?? '',
      verdict: p.verdict,
      tone: TONE[p.verdict] ?? 'dim',
      matched: c('matched'),
      inFlight: c('in_flight') + c('refunded'),
      late: c('late'),
      broken: c('unequal') + c('orphan'),
      notMeasured: c('not_measured'),
      findings: Array.isArray(p.findings) ? p.findings.length : 0,
      computedAt: String(p.computed_at ?? ''),
      stale: Number.isFinite(t) && nowMs - t > SEAM_STALE_MS,
      mode: String(p.mode ?? answer.mode ?? ''),
      link: `${(answer.auditor || '').replace(/\/+$/, '')}/api/auditor/seam/${encodeURIComponent(row.pair)}`,
    })
  }
  return out.sort((a, b) => a.pair.localeCompare(b.pair))
}

/** The verdict word the line shows. */
export function seamVerdictWord(verdict: string): string {
  return ({ ok: 'OK', warning: 'LATE', breach: 'BREACH', not_measured: 'NOT MEASURED' } as Record<string, string>)[verdict]
    ?? verdict.toUpperCase()
}
