import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'

/**
 * V0683 83-DW: a prompt matched to the screen that asked it (a device removal's) carries a code in its facts. The
 * dialog on that screen shows it, for the device that approves it elsewhere to type; whether this device can confirm
 * here or not (it sends the code itself when it does). Other prompts carry no code and show none.
 * BASE (4b8942a6a): the dialog showed no code, so the approving device had nothing to type.
 */
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))

import StepUpConfirm from './StepUpConfirm.vue'

function challenge(facts: Record<string, unknown>) {
  return {
    reason: 'waiting for an enrolled device', challengeId: 'lch_rm', challengeHash: 'h', facts,
    expiresAt: new Date(Date.now() + 120_000).toISOString(), ttlSeconds: 120, methods: ['device'], how: null,
  }
}
const mountIt = (props: Record<string, unknown>) =>
  mount(StepUpConfirm, { props: { show: true, ...props } as any, global: { stubs: { teleport: true, Icon: true } } })

describe("the dialog shows a matched prompt's code", () => {
  it('beside the phone section, for the device that approves it to type', () => {
    const w = mountIt({ challenge: challenge({ action: 'Remove a device', code: 'HWQ-WPH' }), canSignHere: false })
    const shown = w.find('[data-testid="stepup-match-code"]')
    expect(shown.exists()).toBe(true)
    expect(shown.text()).toContain('HWQ-WPH')
    expect(w.find('[data-testid="stepup-lines"]').text(), 'the code is not one of the confirmed lines').not.toContain('HWQ-WPH')
  })

  it('also where this device can confirm it here (another device may approve it instead)', () => {
    const w = mountIt({ challenge: challenge({ action: 'Remove a device', code: 'HWQ-WPH' }), canSignHere: true })
    expect(w.find('[data-testid="stepup-match-code"]').text()).toContain('HWQ-WPH')
  })

  it('control: a prompt without a code shows none', () => {
    const w = mountIt({ challenge: challenge({ action: 'Cancel a device removal' }), canSignHere: false })
    expect(w.find('[data-testid="stepup-match-code"]').exists()).toBe(false)
  })
})
