// V0678 77-P4 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4): the pure rules the plan's card, the pinned panel and the phone follow.
import { describe, expect, it } from 'vitest'
import { challengePlanSteps, isPlan, planCardIds, planProgress, planStepsComplete, stepTail } from './approvalPlans'
import { cardView } from './cards'
import { approveAllIds } from './approvals'

const step = (n: number, over: Record<string, any> = {}) => ({ step: n, label: `step ${n}`, kind: 'step', production: false,
  artifact_sha256: 'a'.repeat(52) + `${n}`.padStart(12, '0'), state: 'waiting', ...over })
const plan = (steps: any[], over: Record<string, any> = {}) => ({ ordered: true, halted: null, ended_by_asker_at: null, resumes: 0,
  restore_until: null, steps_read: true, steps, ...over })

describe("a plan's request card", () => {
  it('carries its steps in order (P1 request_card); a single act carries none', () => {
    const v: any = cardView({ v: 1, type: 'approval.request', data: { approval_id: 'apr_1', title: 'T', ordered: false,
      steps: [{ step: 1, label: 'one', artifact_sha256: 'a'.repeat(64), production: true, kind: 'step' }, { step: 2, label: 'two', kind: 'restore' }] } } as any)
    expect(v.plan).toEqual({ ordered: false, steps: [{ step: 1, label: 'one', kind: 'step', production: true, artifact_sha256: 'a'.repeat(64) },
      { step: 2, label: 'two', kind: 'restore', production: false, artifact_sha256: null }] })
    expect((cardView({ v: 1, type: 'approval.request', data: { approval_id: 'apr_2', title: 'T' } } as any) as any).plan).toBeNull()
  })
})

describe('a plan', () => {
  it('is an approval with a plan block of steps; a single act or a choice is not', () => {
    expect(isPlan({ plan: plan([step(1), step(2)]) } as any)).toBe(true)
    expect(isPlan({ plan: null } as any)).toBe(false)
    expect(isPlan({ options: ['a', 'b'] } as any)).toBe(false)
    expect(isPlan({ plan: plan([]) } as any)).toBe(false)
  })
  it('counts the steps used, the failed and the restore steps still open', () => {
    expect(planProgress(plan([step(1, { state: 'used' }), step(2, { state: 'failed' }), step(3), step(4, { kind: 'restore' })])))
      .toEqual({ total: 4, used: 1, failed: 1, waiting: 2, restoresOpen: 1 })
  })
  it("names a step by the tail of its hash: the last 12 characters, as the phone's challenge does", () => {
    expect(stepTail('0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef')).toBe('456789abcdef')
    expect(stepTail(null)).toBe('')
  })
})

describe('"Approve all" and a plan (77-P3\'s rule, seq 2797: a plan is approved by itself, never in a batch)', () => {
  it('leaves every plan out, as it leaves a choice out; the single acts beside it are still sent together', () => {
    const later = new Date(Date.now() + 3600e3).toISOString()
    const req = (id: string, over: Record<string, any> = {}) => ({ id, conversation_id: 'r', status: 'pending', title: id, created_at: '2026-11-28T03:00:00Z',
      expires_at: later, ...over }) as any
    const items = [req('apr_a'), req('apr_plan', { plan: { ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null,
      steps_read: false, steps: [{ step: 1, label: 'x', kind: 'step', production: false, artifact_sha256: null, state: 'waiting' }] } }), req('apr_b')]
    expect(approveAllIds(items, Date.now())).toEqual(['apr_a', 'apr_b'])
  })
})

describe('the plan cards a thread reads', () => {
  it('each request card that names steps, once, the newest ten; a single act, a choice or a line is not one', () => {
    const card = (id: string, steps: any = [{ step: 1 }, { step: 2 }], type = 'approval.request') => ({ kind: 'card', card: { type, data: { approval_id: id, steps } } })
    const ms = [card('apr_a'), { kind: 'text' }, card('apr_s', null), card('apr_c', [{ step: 1 }], 'choice.request'), card('apr_b'), card('apr_a')]
    expect(planCardIds(ms as any)).toEqual(['apr_a', 'apr_b'])
    expect(planCardIds(Array.from({ length: 14 }, (_x, i) => card(`apr_${i}`)) as any)).toHaveLength(10)
  })
})

describe("the phone's challenge for a plan", () => {
  const facts = (over: Record<string, any> = {}) => ({ action: 'chat_approval.decide', decision: 'approve', count: 1, approval_ids: ['apr_1'],
    plan_steps: [{ approval_id: 'apr_1', step: 1, label: 'switch to 18', kind: 'step', production: true, sha256_tail: '456789abcdef' },
                 { approval_id: 'apr_1', step: 2, label: 'put 30 back', kind: 'restore', production: true, sha256_tail: '0123456789ab' }], ...over })
  it('lists every step of every plan it decides', () => {
    expect(challengePlanSteps(facts()).map((s) => [s.step, s.label, s.kind, s.sha256_tail])).toEqual([
      [1, 'switch to 18', 'step', '456789abcdef'], [2, 'put 30 back', 'restore', '0123456789ab']])
    expect(challengePlanSteps({ action: 'x' })).toEqual([])
  })
  it('is complete only when every step has its label and its hash tail: the button works only then', () => {
    expect(planStepsComplete(challengePlanSteps(facts()))).toBe(true)
    expect(planStepsComplete(challengePlanSteps(facts({ plan_steps: [{ approval_id: 'apr_1', step: 1, label: '', sha256_tail: 'ab' }] })))).toBe(false)
    expect(planStepsComplete(challengePlanSteps(facts({ plan_steps: [{ approval_id: 'apr_1', step: 1, label: 'x', sha256_tail: '' }] })))).toBe(false)
    expect(planStepsComplete([])).toBe(true)                                     // not a plan: nothing to list
  })
})
