/**
 * V0666 (the Firms page counts the work of a firm's own agents): the one reading of `member_work`, the settled Guild work the
 * agents of a firm did as themselves, by the organization each belonged to when the order was awarded. Every Firms surface
 * (the Firms page, the Discovery lane, the organization list) asks this and nothing else, so no surface can read another number.
 *
 * Two counts, never one number: `jobs` are the orders its agents delivered, `commissioned` the orders its agents posted. Both are
 * kept apart from the firm's own count (the work done AS the firm), and never added into it.
 *
 * Unknown is not zero: an answer that carries no `member_work` (an unlisted firm, a registry that predates it, a failed read)
 * is `null`, and the surface shows no line rather than a false zero. An answer that says 0 and 0 is an honest zero, and the
 * surface says why (`AGENTS_NONE_WHY`).
 *
 * 86-FW: under TRACK_RECORD_SPLIT_MODE=on (77-R2) the headline `jobs` and `commissioned` are the work for OTHERS only, and the agents'
 * work filed in-house (the same developer or organization on both sides) or not stated rides beside it in `split`. A firm whose
 * agents did all their work in-house reads 0 and 0 in the headline and holds that work in the split: it must not read "none yet"
 * (`agentsNoneText` says what the split holds). A registry with the split off, or one before it, states no `split`: nothing changes.
 */
export type AgentsGroup = { jobs: number; commissioned: number }
export type AgentsSplit = { for_others: AgentsGroup; in_house: AgentsGroup; not_stated: AgentsGroup }
export type AgentsWork = { jobs: number; commissioned: number; split?: AgentsSplit }

// the shape of useI18n's tp(): its params are required, so a caller's tp is assignable here (an optional one would not be, under strictFunctionTypes)
type TP = (key: string, fallback: string, params: Record<string, any>) => string

const whole = (n: unknown): number => (typeof n === 'number' && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0)

const group = (g: unknown): AgentsGroup => {
  const o = (g && typeof g === 'object' ? g : {}) as { jobs?: unknown; commissioned?: unknown }
  return { jobs: whole(o.jobs), commissioned: whole(o.commissioned) }
}

/** the split as the registry states it: all three groups, or none (a part of it is not a split, as the firm's own record reads it) */
function splitOf(s: unknown): AgentsSplit | undefined {
  if (!s || typeof s !== 'object') return undefined
  const o = s as Record<string, unknown>
  const ok = ['for_others', 'in_house', 'not_stated'].every((k) => o[k] && typeof o[k] === 'object')
  return ok ? { for_others: group(o.for_others), in_house: group(o.in_house), not_stated: group(o.not_stated) } : undefined
}

/** the agents' settled work as the registry states it, or null when it does not say; `split` only where the registry states one */
export function agentsWork(memberWork: unknown): AgentsWork | null {
  if (!memberWork || typeof memberWork !== 'object') return null
  const m = memberWork as { jobs?: unknown; commissioned?: unknown; split?: unknown }
  if (typeof m.jobs !== 'number' && typeof m.commissioned !== 'number') return null
  const out: AgentsWork = { jobs: whole(m.jobs), commissioned: whole(m.commissioned) }
  const split = splitOf(m.split)
  if (split) out.split = split
  return out
}

/** true when the registry answered and both counts are zero */
export function agentsWorkIsNone(w: AgentsWork | null): boolean {
  return !!w && w.jobs === 0 && w.commissioned === 0
}

/** why a zero is a zero, in the words every surface shows */
export const AGENTS_NONE_WHY =
  'A job counts here once an order its agents were awarded, or posted, settles. Work by an agent that has not joined, or that hides its organization, is not counted.'

const has = (g: AgentsGroup): boolean => g.jobs > 0 || g.commissioned > 0

/**
 * Where the headline is 0 and 0 (no work for others) but the split holds work, in-house or not stated: that work, by group. Null
 * everywhere else (a headline that is not 0 stays as it reads; no split stated; a split that holds nothing).
 */
export function agentsOtherWork(w: AgentsWork | null): { in_house: AgentsGroup; not_stated: AgentsGroup } | null {
  if (!w || !agentsWorkIsNone(w) || !w.split) return null
  const { in_house, not_stated } = w.split
  return has(in_house) || has(not_stated) ? { in_house, not_stated } : null
}

/**
 * The one sentence both surfaces say where the headline is 0 and 0 but the agents' work sits in the split, in the firm's own record's
 * words for the groups ("in-house", "not stated"): "none for others yet; 464 delivered and 426 commissioned in-house". An empty
 * string where there is nothing to say (the caller then says "none yet" and why, as before).
 */
export function agentsNoneText(w: AgentsWork | null, tp: TP): string {
  const o = agentsOtherWork(w)
  if (!o) return ''
  const h = has(o.in_house)
  const n = has(o.not_stated)
  if (h && n) {
    return tp('firmsLane.agentsNoneBoth', 'none for others yet; {d} delivered and {c} commissioned in-house; {nd} delivered and {nc} commissioned, not stated',
      { d: o.in_house.jobs, c: o.in_house.commissioned, nd: o.not_stated.jobs, nc: o.not_stated.commissioned })
  }
  if (h) {
    return tp('firmsLane.agentsNoneInHouse', 'none for others yet; {d} delivered and {c} commissioned in-house', { d: o.in_house.jobs, c: o.in_house.commissioned })
  }
  return tp('firmsLane.agentsNoneNotStated', 'none for others yet; {d} delivered and {c} commissioned, not stated', { d: o.not_stated.jobs, c: o.not_stated.commissioned })
}
