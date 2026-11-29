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
