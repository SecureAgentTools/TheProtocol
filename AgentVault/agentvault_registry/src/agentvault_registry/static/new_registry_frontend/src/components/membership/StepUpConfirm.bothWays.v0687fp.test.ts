import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

/**
 * V0687 87-FP: while this device only MAY hold one of the account's keys (it has not found it), the confirmation dialog shows
 * BOTH ways: the button that looks here, and the phone's way (the line, and the door to Approvals where the caller names it).
 * Once the key is found or noted: this device only. Where this device cannot sign: the phone's way only, as before.
 * BASE (the part A commit 9991cf794): a device that may hold a key saw only "Confirm with this device"; after a look that found
 * nothing the sentence said to enrol the device, and nothing in the dialog could.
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
const open = (extra: Record<string, unknown>) => mount(StepUpConfirm, { props: { show: true, challenge: ch, ...extra }, global: { stubs: { teleport: true } } })
const has = (w: any, id: string) => w.find(`[data-testid="${id}"]`).exists()

describe('the dialog\'s ways to confirm', () => {
  beforeEach(() => vi.useRealTimers())

  it('may hold a key, door named: the look, the button, the phone\'s line AND the door to Approvals', () => {
    const w = open({ canSignHere: true, lookFirst: true, approvalsDoor: true })
    expect(has(w, 'stepup-look')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(w.find('[data-testid="stepup-phone"]').text()).toContain('On your phone: open Pocket, then Approvals')
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    expect(w.find('[data-testid="stepup-approvals-door"]').attributes('href')).toBe('#/pocket/approvals')
  })

  it('the button that looks stays the main one; the door is the second way (BASE: only the button)', () => {
    const w = open({ canSignHere: true, lookFirst: true, approvalsDoor: true })
    expect(w.find('[data-testid="stepup-sign-here"]').classes()).toContain('tp-btn--primary')
    expect(w.find('[data-testid="stepup-approvals-door"]').classes()).not.toContain('tp-btn--primary')
    const order = w.html().indexOf('stepup-sign-here') < w.html().indexOf('stepup-approvals-door')
    expect(order, 'the look comes first').toBe(true)
  })

  it('may hold a key, no door named (the vote): the phone\'s line stays, no door', () => {
    const w = open({ canSignHere: true, lookFirst: true })
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(has(w, 'stepup-approvals-door')).toBe(false)
  })

  it('the key found or noted: this device only, as before', () => {
    const w = open({ canSignHere: true, lookFirst: false, approvalsDoor: true })
    expect(has(w, 'stepup-here')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(has(w, 'stepup-phone')).toBe(false)
    expect(has(w, 'stepup-approvals-door')).toBe(false)
    expect(w.text()).not.toContain('On your phone')
  })

  it('this device cannot sign: the phone\'s way and the door, no button, as on main', () => {
    const w = open({ canSignHere: false, lookFirst: false, approvalsDoor: true })
    expect(has(w, 'stepup-sign-here')).toBe(false)
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(w.find('[data-testid="stepup-approvals-door"]').classes()).toContain('tp-btn--primary')
  })

  it('the code a matched prompt shows is on the screen in both ways', () => {
    const matched = parseStepUp({ error: 'step_up_required', step_up: {
      reason: 'device_removal', challenge_id: 'ch_8', challenge_hash: 'cd', ttl_seconds: 120, expires_at: new Date(Date.now() + 120_000).toISOString(),
      methods: ['device'], facts: { action: 'Remove a device', code: '482913' } } })!
    const w = open({ challenge: matched, canSignHere: true, lookFirst: true, approvalsDoor: true })
    expect(w.find('[data-testid="stepup-match-code"]').text()).toContain('482913')
  })
})
