/**
 * 91-PD: a payment being collected in My agents' panel: it has its word, opening the panel for it from a notice, and "Pay" and
 * "Do not pay" open the sheet for its service.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ listMyTokens: vi.fn() }))
vi.mock('@/services/api/a2aPayment', () => ({ a2aPaymentService: { listMyTokens: h.listMyTokens } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn() }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

import PaymentTokensPanel from './PaymentTokensPanel.vue'

const claimed = { token_id: 'p1', target_agent_did: 'did:theprotocol:eu.test:svc', amount: '2.000000', status: 'claimed', contract_id: null,
  created_at: '2026-12-28T10:00:00Z', expires_at: '2026-12-28T11:00:00Z', settled_at: null, collect_at: '2026-12-30T10:00:00Z' }
const refused = { ...claimed, token_id: 'p2', status: 'released', refused_at: '2026-12-29T09:00:00Z' }

beforeEach(() => { h.listMyTokens.mockReset().mockResolvedValue([claimed, refused]) })

describe('91-PD: the panel', () => {
  const show = (openSignal = 0) => mount(PaymentTokensPanel, {
    props: { agentDid: 'did:theprotocol:me', hasAgentToken: true, openSignal },
    global: { stubs: { ClaimSheet: true, Icon: true } },
  })

  it('opens when the page was opened for the payments, and names the states', async () => {
    const w = show(1)
    await flushPromises()
    expect(h.listMyTokens).toHaveBeenCalled()
    expect(w.findAll('[data-testid="pt-state"]').map(p => p.text())).toEqual(['being collected', 'refused'])
    expect(w.text()).toContain('Being collected')
  })

  it('offers "Pay" and "Do not pay" on one being collected, for its service', async () => {
    const w = show()
    await w.find('.pt-header').trigger('click')
    await flushPromises()
    await w.findAll('.pt-row-head')[0]!.trigger('click')
    expect(w.find('[data-testid="pt-collect-at"]').text()).toContain('if nobody answers')
    await w.find('[data-testid="pt-claim-refuse"]').trigger('click')
    const sheet = w.findComponent({ name: 'ClaimSheet' })
    expect([sheet.props('service'), sheet.props('refusing')]).toEqual([claimed.target_agent_did, true])
  })

  it('offers neither on one that was refused', async () => {
    const w = show()
    await w.find('.pt-header').trigger('click')
    await flushPromises()
    await w.findAll('.pt-row-head')[1]!.trigger('click')
    expect(w.find('[data-testid="pt-claim-pay"]').exists()).toBe(false)
  })
})
