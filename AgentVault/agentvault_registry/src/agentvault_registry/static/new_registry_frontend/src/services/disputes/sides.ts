/**
 * V0689 89-CP: what a dispute says to whoever reads it. Pure.
 *
 * "Waits for you": the dispute is open, you are one of its two sides, and your side has not said anything yet. A side may add at most ten
 * pieces of evidence (the registry's cap, crud_disputes.add_evidence_to_dispute); the tenth is told before it is written.
 */
import type { Dispute } from '@/services/api/disputes'

export const PIECES_PER_SIDE = 10

/** The sides of this dispute that are yours: your acting agent and the agents you own. */
export function mySides(d: Pick<Dispute, 'claimant_did' | 'respondent_did'>, mine: string[]): string[] {
  return [d.claimant_did, d.respondent_did].filter((did) => !!did && mine.includes(did))
}

export const piecesBy = (d: Pick<Dispute, 'evidence'>, did: string): number => (d.evidence || []).filter((e) => e.submitted_by === did).length

export const isOpen = (d: Pick<Dispute, 'status'>): boolean => d.status !== 'resolved' && d.status !== 'dismissed'

export function waitsForYou(d: Dispute, mine: string[]): boolean {
  return isOpen(d) && mySides(d, mine).some((did) => piecesBy(d, did) === 0)
}

/** Whether a link may be offered as one: a web address and nothing else. */
export const webLink = (words: string): string | null => (/^https?:\/\/\S+$/i.test((words || '').trim()) ? words.trim() : null)
