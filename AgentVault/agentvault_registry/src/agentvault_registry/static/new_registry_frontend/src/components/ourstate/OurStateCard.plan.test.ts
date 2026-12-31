// V0678 77-P4: a plan's card in the room is one live card: its steps from the card, each waiting until the thread's read of the plan ticks them.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import OurStateCard from './OurStateCard.vue'

const SHA = 'f'.repeat(64)
const card = { v: 1, type: 'approval.request', refs: { approval_id: 'apr_1' }, data: { approval_id: 'apr_1', title: 'The line change', expires_at: null,
  production_impact: true, requester_did: 'did:x', ordered: true,
  steps: [{ step: 1, label: 'switch to 18', artifact_sha256: SHA, production: true, kind: 'step' },
          { step: 2, label: 'put 30 back', artifact_sha256: SHA, production: true, kind: 'restore' }] } }
const mountIt = (livePlan: any = null) => mount(OurStateCard, { props: { card, livePlan, liveApproval: 'approved' }, global: { stubs: { Icon: true } } })

describe("a plan's card", () => {
  it('names its steps from the card itself, each waiting, before any read of the plan', () => {
    const w = mountIt()
    expect(w.find('[data-testid="osc-plan"]').exists()).toBe(true)
    expect(w.findAll('[data-testid^="aps-step-"]').map((s) => s.attributes('data-state'))).toEqual(['waiting', 'waiting'])
    expect(w.text()).toContain('switch to 18')
  })
  it("ticks each step as the registry's read of the plan says", () => {
    const w = mountIt({ ordered: true, halted: null, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true,
      steps: [{ step: 1, label: 'switch to 18', kind: 'step', production: true, artifact_sha256: SHA, state: 'used', used: { at: '2026-11-28T04:00:00Z', by_agent_did: 'did:x', act: 'a', act_sha256: SHA } },
              { step: 2, label: 'put 30 back', kind: 'restore', production: true, artifact_sha256: SHA, state: 'waiting' }] })
    expect(w.findAll('[data-testid^="aps-step-"]').map((s) => s.attributes('data-state'))).toEqual(['used', 'waiting'])
  })
  it('a single-act approval card shows no plan', () => {
    const w = mount(OurStateCard, { props: { card: { ...card, data: { ...card.data, steps: undefined } } }, global: { stubs: { Icon: true } } })
    expect(w.find('[data-testid="osc-plan"]').exists()).toBe(false)
  })
})

// 91-IN: the card has the same buttons as the panel, only while the room's list says the plan waits, and only for whoever decides.
describe("a stopped plan's card", () => {
  const halted = { ordered: true, halted: { at: '2026-11-28T04:00:00Z', step: 1 }, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true,
    steps: [{ step: 1, label: 'switch to 18', kind: 'step', production: true, artifact_sha256: SHA, state: 'failed' },
            { step: 2, label: 'put 30 back', kind: 'restore', production: true, artifact_sha256: SHA, state: 'waiting',
              amendments: [{ id: 'ama_1', step: 2, status: 'pending', old: { label: 'put 30 back', artifact_sha256: SHA }, new: { label: 'put 31 back', artifact_sha256: SHA }, reason: null, expires_at: null }] }] }
  const show = (planWaits: boolean, planDecider: boolean) =>
    mount(OurStateCard, { props: { card, livePlan: halted, liveApproval: 'approved', planWaits, planDecider }, global: { stubs: { Icon: true } } })

  it('hands up go on, accept and refuse with the plan they are for', async () => {
    const w = show(true, true)
    await w.find('[data-testid="aps-go-on"]').trigger('click')
    await w.find('[data-testid="aps-accept-2"]').trigger('click')
    await w.find('[data-testid="aps-refuse-2"]').trigger('click')
    expect(w.text()).not.toContain("approvals panel")          // it is decided right here
    expect(w.emitted('plan-go-on')).toEqual([['apr_1']])
    expect(w.emitted('plan-change')).toEqual([['apr_1', 'ama_1', 'approve'], ['apr_1', 'ama_1', 'deny']])
  })
  it('shows the state and no button to who does not decide, and no button once the plan waits for nobody', () => {
    for (const [waits, decider] of [[true, false], [false, true]] as const) {
      const w = show(waits, decider)
      expect(w.find('[data-testid="aps-change-2"]').exists()).toBe(true)
      expect(w.findAll('button').filter((b) => b.attributes('data-testid')?.startsWith('aps-'))).toHaveLength(0)
      expect(w.find('[data-testid="aps-who"]').exists()).toBe(waits)
      expect(w.text()).toContain("approvals panel")
    }
  })
})
