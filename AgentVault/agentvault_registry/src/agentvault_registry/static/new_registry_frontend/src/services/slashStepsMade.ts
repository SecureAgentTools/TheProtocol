/**
 * V0683 83-FF: the steps a slash already made, as the registry answers them (`steps_made` on GET
 * /admin/enforcement/pending's items and on each settlement). A decision that stopped after making steps leaves the
 * slash open: approving it again makes only the steps not yet made, and a rejection is refused. `null` means the
 * registry could not read the steps; an empty list means none were made.
 */

export interface StepMade {
  source: string
  agent_did: string
  amount: string
  unlocked: string
  penalty: string
  penalty_moved: string
  done: boolean
  tx_id: string | null
  at: string | null
}

function units(v: unknown): number {
  const n = Number(v)
  return Number.isFinite(n) ? n : 0
}

/** The steps that took something (the registry's own rule: units forfeited, released or moved). */
export function stepsTaken(steps: StepMade[] | null | undefined): StepMade[] {
  return (steps || []).filter((s) => units(s.amount) > 0 || units(s.unlocked) > 0 || units(s.penalty_moved) > 0)
}

/** One step in words; the agent is named when it is not the slash's own (a step taken from a cascade). */
export function stepLine(s: StepMade, agentDid?: string | null): string {
  const who = agentDid && s.agent_did && s.agent_did !== agentDid ? ` (${s.agent_did})` : ''
  if (s.source === 'bond') return `${s.amount} of the reputation bond, forfeited${who}`
  if (s.source === 'stake') {
    const moved = units(s.amount) > 0 ? `, ${s.amount} of them moved to the treasury` : ''
    const penalty = units(s.penalty_moved) > 0 ? `, a penalty of ${s.penalty_moved} moved to the treasury` : ''
    const open = s.done ? '' : ' (its moves to the treasury are not all made yet)'
    return `${s.unlocked} locked units released${moved}${penalty}${who}${open}`
  }
  return `${s.amount} ${s.source} units, moved to the treasury${who}`
}

/** What a decision's refusal says: a slash's refusals answer `message`, the others `detail`. Null when neither. */
export function decisionRefusal(e: unknown): string | null {
  const data = (e as { response?: { data?: Record<string, unknown> } })?.response?.data
  for (const k of ['message', 'detail'] as const) {
    const v = data?.[k]
    if (typeof v === 'string' && v.trim()) return v
  }
  return null
}
