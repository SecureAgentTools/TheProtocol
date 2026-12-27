import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/** 89-OP: a peer's row name is its short key; both federation pages print the display name of its verified card. */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), put: vi.fn(), delete: vi.fn() } }))
vi.mock('@/composables/useFederationEvents', async () => {
  const { ref } = await import('vue')
  return { FEDERATION_EVENT_TYPES: [], useFederationEvents: () => ({ isConnected: ref(false), eventCount: ref(0), lastEventAt: ref(null), lastEventType: ref('') }) }
})
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => ({ query: {}, params: {} }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import Federation from './Federation.vue'
import FederationDiscovery from './FederationDiscovery.vue'

const DISPLAY = 'Washington (demo), frame'
const peer = (name: string, extra: Record<string, unknown> = {}) => ({
  id: name === 'washington' ? 1 : 2, name, base_url: `https://${name}.example`, status: 'ACTIVE', peer_type: 'frame',
  hop_distance: 1, parent_registry_id: null, trust_domain: `${name}.example`, discovered_at: null, registered_at: null,
  last_synced_at: null, operator_did: null, ...extra,
})
const topology = {
  frames: [peer('washington', { display_name: DISPLAY }), peer('nameless', { display_name: null })],
  direct_peers: [], discovered: [], cloud_operators: [],
}
const opts = () => ({ global: { plugins: [createPinia()], stubs: { Icon: true, Teleport: true, teleport: true, RouterLink: true, ConfirmActionModal: true } } })

describe.each([['Federation', Federation], ['Federation Discovery', FederationDiscovery]])('%s', (_label, view) => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.get.mockReset()
    h.get.mockImplementation(async (url: string) => {
      if (url === '/public/topology' || url === '/admin/federation/topology-overview') return { data: topology }
      return { data: [] }
    })
  })

  it('prints the card display name, and the short name where there is none', async () => {
    const w = mount(view as any, opts())
    await flushPromises()
    const text = w.text()
    expect(text).toContain(DISPLAY)
    expect(text).toContain('nameless')
    w.unmount()
  })
})
