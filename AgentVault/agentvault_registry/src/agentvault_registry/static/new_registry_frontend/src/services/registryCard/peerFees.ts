/**
 * V0677 77-KC: a peer's fees as the topology row carries them (DESIGN_2026-11-25_REGISTRY_CARD.md, Found on the way 5).
 *
 * The topology rail sends `fees_summary: { intra_registry, cross_registry }`, each the card's base_rate_percent (a
 * percent: 0.5 means 0.5 %). The peer drawer read `intra_pct`, `intra` and `fee_intra_pct`, names nothing sends, so every
 * tile read a dash, and it multiplied a value under 1 by 100 (0.5 % would have read 50 %). Older names stay as fallbacks.
 */
export type PeerFeeKind = 'intra' | 'cross' | 'hosting' | 'payout'

const NAMES: Record<PeerFeeKind, string[]> = {
  intra: ['intra_registry', 'intra_pct', 'intra', 'fee_intra_pct'],
  cross: ['cross_registry', 'cross_pct', 'cross', 'fee_cross_pct'],
  hosting: ['hosting', 'hosting_pct', 'fee_hosting_pct'],
  payout: ['payout_pct', 'payout_cut', 'fee_payout_pct'],
}

export function peerFee(summary: Record<string, unknown> | null | undefined, kind: PeerFeeKind): number | null {
  if (!summary || typeof summary !== 'object') return null
  for (const n of NAMES[kind]) {
    const v = (summary as Record<string, unknown>)[n]
    if (typeof v === 'number' && Number.isFinite(v)) return v
    if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v))) return Number(v)
  }
  return null
}

/** A percent as the card states it, never scaled. */
export function formatPeerFee(v: number | null): string {
  return v == null ? '—' : `${Number(v.toFixed(4))}%`
}
