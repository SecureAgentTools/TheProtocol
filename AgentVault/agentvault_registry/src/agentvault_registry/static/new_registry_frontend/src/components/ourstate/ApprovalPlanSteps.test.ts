// V0678 77-P4 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4): a plan's steps, each with its state and the time it was used.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ApprovalPlanSteps from './ApprovalPlanSteps.vue'

const SHA = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'
const step = (n: number, over: Record<string, any> = {}) => ({ step: n, label: `act ${n}`, kind: 'step', production: false, artifact_sha256: SHA, state: 'waiting', ...over })
const plan = (steps: any[], over: Record<string, any> = {}) => ({ ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true, steps, ...over })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe("a plan's steps", () => {
  it('each step: its number, label, hash tail (the whole hash on hover), kind, production, and state', () => {
    const w = mount(ApprovalPlanSteps, { props: { plan: plan([
      step(1, { state: 'used', used: { at: '2026-11-28T04:00:00Z', by_agent_did: 'did:x', act: 'switch', act_sha256: SHA } }),
      step(2, { production: true }),
      step(3, { kind: 'restore' })]) } })
    expect(tid(w, 'aps-step-1').attributes('data-state')).toBe('used')
    expect(tid(w, 'aps-state-1').text()).toMatch(/^used /)
    expect(tid(w, 'aps-state-2').text()).toBe('waiting')
    expect(tid(w, 'aps-sha-1').text()).toBe('…456789abcdef')
    expect(tid(w, 'aps-sha-1').attributes('title')).toBe(SHA)
    expect(tid(w, 'aps-step-2').text()).toContain('production')
    expect(tid(w, 'aps-step-3').find('[data-testid="aps-restore"]').exists()).toBe(true)
    expect(tid(w, 'aps-summary').text()).toBe('A plan of 3 steps, in order: 1 used')
  })
  it('a halted plan says so first, at which step; a failed step shows its note', () => {
    const w = mount(ApprovalPlanSteps, { props: { plan: plan([step(1, { state: 'used' }), step(2, { state: 'failed', failed: { at: null, note: 'the build broke' } }), step(3)],
      { halted: { at: '2026-11-28T04:10:00Z', step: 2 }, ordered: false }) } })
    expect(tid(w, 'aps-halted').text()).toContain('Halted at step 2')
    expect(tid(w, 'aps-summary').text()).toBe('A plan of 3 steps, in any order: 1 used, 1 failed')
    expect(tid(w, 'aps-step-2').text()).toContain('the build broke')
  })
})
