/** V0689 89-LI: a question that lapsed unopened is not a "no" anybody said. */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ receipts: vi.fn() }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { receipts: h.receipts } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))

import PaneReceipts from './PaneReceipts.vue'

enableAutoUnmount(afterEach)

const row = (event_type: string, status: string, n: number) => ({
  evidence_id: `lev_${n}`, mandate_id: 'm-1', event_type, at: new Date().toISOString(), action_ref: `ref-${n}`, payload: {},
  challenge: { id: `lch_${n}`, action_type: 'a2a.pay', facts: { amount: '40', currency: 'ECU' }, status },
})

describe('a receipt for a question nobody opened', () => {
  it('reads expired unopened, beside one that was refused by silence, and both count as expired', async () => {
    h.receipts.mockResolvedValue({ receipts: [row('challenge_unanswered', 'expired', 1), row('challenge_denied', 'expired', 2)] })
    const w = mount(PaneReceipts, { global: { stubs: { RecordLink: true, Icon: true } } })
    await flushPromises()
    expect(w.findAll('[data-testid="rcpt-outcome"]').map(x => x.text())).toEqual(
      ['expired unopened, not answered', 'expired — a denial by silence'])
    expect(w.find('[data-testid="rcpt-foot"]').text()).toContain('2 expired')
  })
})
