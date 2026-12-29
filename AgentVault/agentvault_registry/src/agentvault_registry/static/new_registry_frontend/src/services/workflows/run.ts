// V0677 77-WF4 (sessionlogs2026/DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): the pure rules of an organization's run's page, read from
// WF2's view of the run (GET /api/v1/workflows/{wid}): its steps by state, the units it holds and has paid, and the check that a list of runs is
// the organization's. Nothing here asks the registry; the registry decides every state.
import type { WorkflowStepView, WorkflowView } from '@/services/api/workflows'

export type RunGroup = 'attention' | 'open' | 'waiting' | 'ready' | 'done' | 'skipped'
export const GROUP_ORDER: RunGroup[] = ['attention', 'open', 'ready', 'waiting', 'done', 'skipped']

// guild_work_orders' statuses: paid out, and ended with the bounty back to the poster (services/workflows.py _ENDED)
const PAID = ['settled', 'verified']
const ENDED = ['cancelled', 'refunded', 'expired']

/** The group a step is shown in. Needs attention first: parked, an order that ended, settled with no pass (the view says so). */
export function stepGroup(s: WorkflowStepView): RunGroup {
  if (s.skipped) return 'skipped'
  if (s.needs_attention || s.parked) return 'attention'
  if (s.receipt) return 'done'
  if (s.order_id) return 'open'
  if (s.waits_on && s.waits_on.length) return 'waiting'
  return 'ready'
}

export function runGroups(view: Pick<WorkflowView, 'steps' | 'status'>): { state: RunGroup; steps: WorkflowStepView[] }[] {
  const by: Record<string, WorkflowStepView[]> = {}
  for (const s of view.steps || []) (by[stepGroup(s)] ||= []).push(s)
  return GROUP_ORDER.filter((g) => by[g]?.length).map((g) => ({ state: g, steps: by[g] }))
}

const num = (v: unknown): number => { const n = Number(v); return Number.isFinite(n) ? n : 0 }

/** The units the run holds (posted orders not ended and not paid out) and has paid (settled with a pass); a step settled by a ruling
 *  is counted apart, as the view does not carry the ruling's split (the step's order page does). */
export function runMoney(view: Pick<WorkflowView, 'steps' | 'total_budget' | 'currency'>): { budget: number; held: number; paid: number; ruled: number; currency: string } {
  let held = 0; let paid = 0; let ruled = 0
  for (const s of view.steps || []) {
    const st = s.order_status || ''
    if (!s.order_id || !st || ENDED.includes(st)) continue
    if (PAID.includes(st)) {
      if (s.no_pass) ruled += 1
      else paid += num(s.awarded_amount ?? s.budget)
    } else held += num(s.awarded_amount ?? s.budget)
  }
  return { budget: num(view.total_budget), held: Math.round(held * 1e6) / 1e6, paid: Math.round(paid * 1e6) / 1e6, ruled, currency: view.currency }
}

/** A list of runs answers for the organization only when it names it: a registry that does not know the filter answers the acting agent's
 *  own workflows with a 200, which must never read as the organization's. */
export function listedFor(resp: { organization_id?: string | null; workflows?: unknown[] } | null | undefined, orgId: string): boolean {
  return !!resp && !!orgId && resp.organization_id === orgId
}

export function sentenceOf(e: any, fallback: string): string {
  const d = e?.response?.data
  return (typeof d?.detail === 'string' && d.detail) || (typeof d?.error?.detail === 'string' && d.error.detail) || fallback
}
