/**
 * V0675 (backlog order gwo_fcb41c3d6e9179c566e57c87; the report with its screenshot is at work seq 580): the chip on a federated agent's card that reads "unmeasured" is THIS
 * registry's own measure of its dealings with the agent's home registry (settled interactions between the two), never a measure of the agent. A
 * card showed "EU unmeasured" beside "63 jobs verified, 4.9, Expert" for the same agent and read as if the agent had no record.
 *
 * One rule, for every peer: where the card carries a verified record from its home, the chip gives way; where it does not, the chip says whose measure
 * it is and that it says nothing about the agent. The other states (trusted, watch, restricted, suspended) are unchanged. Pure, so the rule is tested
 * without mounting the page.
 */
export interface Say {
  t: (key: string, fallback: string) => string
  tp: (key: string, fallback: string, params: Record<string, string>) => string
}

export interface TrustChip {
  show: true
  state: string
  short: string
  title: string
}

/** the agent carries a verified record from its home: at least one verified job on the card (`track_record.jobs`) */
export function hasVerifiedRecord(agent: any): boolean {
  const jobs = Number(agent?.track_record?.jobs)
  return Number.isFinite(jobs) && jobs > 0
}

/** the chip for a peer this registry holds no measure of yet; null = no chip (the agent's own record speaks) */
export function unmeasuredChip(agent: any, tr: { state?: string } | null | undefined, home: string, self: string, say: Say): TrustChip | null {
  if (hasVerifiedRecord(agent)) return null
  return {
    show: true,
    state: tr?.state || 'unmeasured',
    short: say.t('discoveryView.trust.unmeasuredHere', 'too few dealings here'),
    title: say.tp('discoveryView.trust.unmeasuredTitle',
      "{self}'s own record of its dealings with {home} is still too short to judge. This is about this registry's dealings with {home}, not about the agent.",
      { self: self || say.t('discoveryView.trust.thisRegistry', 'This registry'), home }),
  }
}
