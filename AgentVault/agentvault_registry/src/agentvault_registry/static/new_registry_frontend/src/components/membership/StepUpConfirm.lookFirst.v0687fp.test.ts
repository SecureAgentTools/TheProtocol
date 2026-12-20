import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

/**
 * V0687 87-FP: the confirmation dialog does not claim "This device holds your enrolled key" for a device that has not found
 * one yet: where it may hold one of the account's keys, the dialog says it looks for it with the same fingerprint.
 * BASE (6b7221f3d): no such prop; the one sentence claimed the key.
 */
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [], count: 0 }) } }))
import StepUpConfirm from './StepUpConfirm.vue'
import { parseStepUp } from '@/services/membership/membership'

const ch = parseStepUp({ error: 'step_up_required', step_up: {
  reason: 'governance_vote', challenge_id: 'ch_7', challenge_hash: 'ab', ttl_seconds: 120,
  expires_at: new Date(Date.now() + 120_000).toISOString(), methods: ['device'],
  facts: { action: 'Cast a governance vote', kind: 'governance.vote', proposal_id: 7, proposal_title: 'Lower the fee', choice: 'for', weight: '1' },
} })!
const open = (extra: Record<string, unknown>) => mount(StepUpConfirm, { props: { show: true, challenge: ch, canSignHere: true, ...extra }, global: { stubs: { teleport: true } } })

describe('the sentence beside Confirm with this device', () => {
  beforeEach(() => vi.useRealTimers())

  it('a device that holds the honoured key is told so, as before', () => {
    const w = open({})
    expect(w.find('[data-testid="stepup-here"]').text()).toContain('This device holds your enrolled key')
    expect(w.find('[data-testid="stepup-look"]').exists()).toBe(false)
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(true)
  })

  it('a device that may hold one is told it looks for the key, and still has the button', () => {
    const w = open({ lookFirst: true })
    expect(w.find('[data-testid="stepup-look"]').text()).toContain("this device looks for your account's key")
    expect(w.text()).not.toContain('This device holds your enrolled key')
    expect(w.find('[data-testid="stepup-sign-here"]').exists()).toBe(true)
  })
})
