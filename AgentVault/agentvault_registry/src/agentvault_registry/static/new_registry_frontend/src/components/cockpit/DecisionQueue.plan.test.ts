/**
 * V0678 77-P4: one presence covers a whole plan, so the phone lists every step by its label and the tail of its hash before the button
 * works; a step the challenge cannot name keeps the button shut. The deskKey test's harness, the phone's mount.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const planFacts = (steps: any[]) => ({ action: 'chat_approval.decide', decision: 'approve', count: 1, approval_ids: ['apr_1'], titles: ['The line change'],
  production_impact: true, plan_steps: steps })
const ask = (facts: any) => ({ id: 'ch-9', mandate_id: null, action_type: 'chat_approval.decide', action_ref: 'apr_1', facts, challenge_hash: 'ab',
  created_at: iso(-10_000), expires_at: iso(600_000), facts_digest: 'd9', posture: 'standard' })
const h = vi.hoisted(() => ({ pending: vi.fn() }))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending, pendingIntents: vi.fn(async () => ({ items: [], available: true })),
    receipts: vi.fn(async () => ({ receipts: [], count: 0 })), ackChallenge: vi.fn(async () => ({})),
    approveChallenge: vi.fn(async () => ({})), denyChallenge: vi.fn(async () => ({})),
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({ posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => true),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}) }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, platformAvailable: vi.fn(async () => true), register: vi.fn(), sign: vi.fn() }),
}))

import DecisionQueue from './DecisionQueue.vue'

async function phone() {
  const w = mount(DecisionQueue, { props: { variant: 'phone', signWith: vi.fn() }, global: { stubs: { Icon: true } } })
  await flushPromises()
  await new Promise((r) => setTimeout(r, 1100))                 // the read floor (0) passes on the queue's next tick
  await flushPromises()
  return w
}

describe("the phone's confirmation of a plan", () => {
  beforeEach(() => { h.pending.mockReset() })

  it('lists every step by its label and hash tail, and the button works', async () => {
    h.pending.mockResolvedValue({ challenges: [ask(planFacts([
      { approval_id: 'apr_1', step: 1, label: 'switch to 18', kind: 'step', production: true, sha256_tail: '456789abcdef' },
      { approval_id: 'apr_1', step: 2, label: 'put 30 back', kind: 'restore', production: true, sha256_tail: '0123456789ab' }]))] })
    const w = await phone()
    expect(w.find('[data-testid="dq-plan"]').text()).toContain('This covers 2 steps')
    expect(w.find('[data-testid="dq-plan-step-1"]').text()).toContain('switch to 18')
    expect(w.find('[data-testid="dq-plan-step-1"]').text()).toContain('…456789abcdef')
    expect(w.find('[data-testid="dq-plan-step-2"]').text()).toContain('restore')
    expect(w.find('[data-testid="dq-approve"]').attributes('disabled')).toBeUndefined()
  })

  it('a step with no label or hash to show keeps the button shut, and says why', async () => {
    h.pending.mockResolvedValue({ challenges: [ask(planFacts([
      { approval_id: 'apr_1', step: 1, label: 'switch to 18', sha256_tail: '456789abcdef' },
      { approval_id: 'apr_1', step: 2, label: '', sha256_tail: '0123456789ab' }]))] })
    const w = await phone()
    expect(w.find('[data-testid="dq-plan-incomplete"]').exists()).toBe(true)
    expect(w.find('[data-testid="dq-approve"]').attributes('disabled')).toBeDefined()
  })

  it('a challenge that is not a plan lists no steps and its button works as before', async () => {
    h.pending.mockResolvedValue({ challenges: [ask({ action: 'chat_approval.decide', decision: 'approve', count: 1, approval_ids: ['apr_2'], titles: ['One act'] })] })
    const w = await phone()
    expect(w.find('[data-testid="dq-plan"]').exists()).toBe(false)
    expect(w.find('[data-testid="dq-approve"]').attributes('disabled')).toBeUndefined()
  })
})
