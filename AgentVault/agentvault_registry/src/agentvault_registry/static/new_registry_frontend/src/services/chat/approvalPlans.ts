// V0678 77-P4 (sessionlogs2026/DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4): the pure rules of an approval plan's faces, read from P1's
// shapes: an approval's `plan` block (services/chat_approvals.plan_block: its order, its halt, each step's state and use) and a presence
// challenge's `plan_steps` (services/chat_approvals.challenge_facts: every step by its label and the tail of its hash). The registry
// decides every state; these rules only decide what is shown, and that the phone's button never works on a plan it cannot show whole.

export type PlanStepState = 'waiting' | 'used' | 'failed' | string

export interface PlanStep {
  step: number
  label: string
  kind: 'step' | 'restore' | string
  production: boolean
  artifact_sha256: string | null
  state: PlanStepState
  used?: { at: string | null; by_agent_did: string | null; act: string | null; act_sha256: string | null }
  failed?: { at: string | null; note: string | null }
  /** 91-IN: the changes asked of this step (services/chat_approvals.amendment_block); absent where they were not read */
  amendments?: PlanAmendment[]
  /** 91-CA: what this step's act will do (services/chat_approvals.step_act_facts); read with services/chat/actFacts */
  act_facts?: unknown
}

/** One asked change of a waiting step: the act it opens now, the act it would open, and why. */
export interface PlanAmendment {
  id: string
  step: number
  status: string
  old: { label: string; artifact_sha256: string; act_facts?: unknown }
  new: { label: string; artifact_sha256: string; act_facts?: unknown }
  /** 91-CA: the change's own digest, named when its facts were on screen */
  facts_digest?: string
  reason: string | null
  expires_at: string | null
}

/** The change of this step that waits for a decision, or null (a decided, withdrawn or expired one waits for nobody). */
export function waitingChange(step: PlanStep): PlanAmendment | null {
  return (step.amendments || []).find((a) => a.status === 'pending') || null
}

export interface PlanBlock {
  ordered: boolean
  halted: { at: string | null; step: number | null } | null
  ended_by_asker_at: string | null
  resumes: number
  restore_until: string | null
  steps_read: boolean
  steps: PlanStep[]
}

export interface ChallengePlanStep { approval_id: string; step: number; label: string; kind?: string; production?: boolean; sha256_tail: string; act_facts?: unknown }

export const HASH_TAIL = 12     // the phone's challenge names a step by the last 12 characters of its hash (challenge_facts)

export function isPlan(item: { plan?: PlanBlock | null } | null | undefined): boolean {
  return !!item?.plan && Array.isArray(item.plan.steps) && item.plan.steps.length > 0
}

export function planProgress(plan: PlanBlock): { total: number; used: number; failed: number; waiting: number; restoresOpen: number } {
  const s = plan.steps || []
  return {
    total: s.length,
    used: s.filter((x) => x.state === 'used').length,
    failed: s.filter((x) => x.state === 'failed').length,
    waiting: s.filter((x) => x.state === 'waiting').length,
    restoresOpen: s.filter((x) => x.kind === 'restore' && x.state === 'waiting').length,
  }
}

export function stepTail(sha: string | null | undefined): string {
  return sha ? String(sha).slice(-HASH_TAIL) : ''
}

/** The plan cards of a thread whose live steps the thread reads: each request card that names steps, once, the newest `max`. */
export function planCardIds(messages: Array<{ kind?: string; card?: any }>, max = 10): string[] {
  const ids = messages
    .filter((m) => m?.kind === 'card' && m.card?.type === 'approval.request' && Array.isArray(m.card?.data?.steps) && m.card.data.steps.length)
    .map((m) => String(m.card.data.approval_id || ''))
    .filter(Boolean)
  return [...new Set(ids)].slice(-max)
}

/** Every step of every plan a presence challenge decides, as the challenge itself names them (never the client's words). */
export function challengePlanSteps(facts: Record<string, any> | null | undefined): ChallengePlanStep[] {
  const raw = facts?.plan_steps
  return Array.isArray(raw) ? raw.filter((x) => x && typeof x === 'object') as ChallengePlanStep[] : []
}

/** The phone confirms a plan only when it can list every step by its label and its hash tail (the design's limits). */
export function planStepsComplete(steps: ChallengePlanStep[]): boolean {
  return steps.every((s) => typeof s.label === 'string' && s.label.trim() !== '' && typeof s.sha256_tail === 'string' && s.sha256_tail !== '')
}
