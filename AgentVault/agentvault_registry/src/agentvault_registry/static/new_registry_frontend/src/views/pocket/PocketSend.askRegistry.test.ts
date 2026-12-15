/**
 * V0685 85-PM2 (design 84-PM section 5, Home): asking the registry for units is the second option inside Receive. The sheet offers it
 * only where its host runs the flow (`ask-registry`), only in Receive, and a tap emits `request` (Home closes the sheet and opens
 * the request dialog). BASE (85-PM tip): Receive offered the payment request alone; Home had a separate REQUEST button on its pad.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null }) }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({
    credAgents: computed(() => [{ did: 'did:theprotocol:mine', name: 'Mine' }]), noAgentReason: ref(''), ensureAgentFor: vi.fn(async () => true),
  }),
}))
vi.mock('@/composables/usePocketLock', () => ({ usePocketLock: () => ({ enabled: ref(false) }) }))
vi.mock('@/composables/usePocketNfc', () => ({
  usePocketNfc: () => ({ supported: ref(false), writing: ref(false) }), buildPayUri: () => 'https://example.test/pay', payRef: () => undefined,
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v) }) }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/composables/useFrameManifest', () => ({ currentOwnCurrency: () => 'ECU' }))
vi.mock('@/services/api/teg', () => ({ tegApi: {} }))

import PocketSend from './PocketSend.vue'

const stubs = { Icon: true, ActingContextNotice: true, PayMachineNotice: true, teleport: true, transition: false }
async function sheet(props: Record<string, unknown>) {
  const w = mount(PocketSend, { props: { open: true, mode: 'receive', ccy: 'ECU', ...props }, global: { stubs } })
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}

describe('Receive: the second way, ask the registry', () => {
  it('is offered where the host runs the flow, and a tap emits request', async () => {
    const w = await sheet({ askRegistry: true })
    expect(w.find('[data-testid="ps-ask"]').exists()).toBe(true)
    expect(w.find('[data-testid="ps-ask"]').text()).toContain('ask this registry for units')
    await w.find('[data-testid="ps-ask-registry"]').trigger('click')
    expect(w.emitted('request')).toHaveLength(1)
    expect(w.find('[data-testid="ps-ask-registry"]').text()).toContain('Ask the registry for units')
  })

  it('is absent for a host that does not run it (the default)', async () => {
    const w = await sheet({})
    expect(w.find('[data-testid="ps-ask"]').exists()).toBe(false)
  })

  it('is a Receive option only: Send never shows it', async () => {
    const w = await sheet({ askRegistry: true, mode: 'send' })
    expect(w.find('[data-testid="ps-ask"]').exists()).toBe(false)
  })

  it('does not replace the payment request: the amount field and the address stay', async () => {
    const w = await sheet({ askRegistry: true })
    expect(w.text()).toContain('Request amount')
    expect(w.text()).toContain('did:theprotocol:mine')
  })
})
