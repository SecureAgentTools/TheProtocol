/**
 * 91-PD: a dispute filed from a notice about a refused payment names the payment, and then claims no amount of its own.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ create: vi.fn(async () => ({})) }))
vi.mock('@/stores/disputes', () => ({ useDisputesStore: () => ({ createDispute: h.create }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:eu.test:service' } }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))

import FileDisputeModal from './FileDisputeModal.vue'

const show = (props: Record<string, unknown>) => mount(FileDisputeModal, {
  props: { modelValue: true, against: 'did:theprotocol:eu.test:payer', ...props },
  global: { stubs: { Teleport: true, Icon: true } },
})

describe('91-PD: a dispute about a payment', () => {
  it('carries the payment the notice named and no amount', async () => {
    const w = show({ payment: 'pay-1' })
    expect((w.find('[data-testid="fd-payment"]').element as HTMLInputElement).value).toBe('pay-1')
    expect(w.find('#fd-amount').exists()).toBe(false)
    await w.find('#fd-description').setValue('The work was delivered and not paid.')
    await w.find('.tp-btn--danger').trigger('click')
    await flushPromises()
    expect(h.create).toHaveBeenCalledWith({
      defendant_did: 'did:theprotocol:eu.test:payer', category: 'payment_dispute', description: 'The work was delivered and not paid.',
      payment_token_id: 'pay-1',
    })
  })

  it('a dispute that names no payment looks as before', () => {
    const w = show({})
    expect(w.find('[data-testid="fd-payment"]').exists()).toBe(false)
    expect(w.find('#fd-amount').exists()).toBe(true)
  })
})
