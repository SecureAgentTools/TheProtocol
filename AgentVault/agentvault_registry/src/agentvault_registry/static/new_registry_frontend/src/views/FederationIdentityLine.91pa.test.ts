import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/** 91-PA: a network's card says how our copy of its identity stands, also when there is no copy at all. */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), put: vi.fn(), delete: vi.fn() } }))
vi.mock('@/composables/useFederationEvents', async () => {
  const { ref } = await import('vue')
  return { FEDERATION_EVENT_TYPES: [], useFederationEvents: () => ({ isConnected: ref(false), eventCount: ref(0), lastEventAt: ref(null), lastEventType: ref('') }) }
})
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => ({ query: {}, params: {} }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import Federation from './Federation.vue'

const network = (id: number, name: string, extra: Record<string, unknown> = {}) => ({
  id, name, base_url: `https://${name}.example`, status: 'ACTIVE', peer_type: 'frame', hop_distance: 1, parent_registry_id: null,
  trust_domain: `${name}.example`, discovered_at: null, registered_at: null, last_synced_at: null, operator_did: null, ...extra,
})

beforeEach(() => {
  setActivePinia(createPinia())
  h.get.mockReset()
})

async function view(frames: any[]) {
  h.get.mockImplementation(async (url: string) => (url === '/public/topology' || url === '/admin/federation/topology-overview'
    ? { data: { frames, direct_peers: [], discovered: [], cloud_operators: [] } }
    : { data: [] }))
  const w = mount(Federation, { global: { plugins: [createPinia()], stubs: { Icon: true, Teleport: true, teleport: true, RouterLink: true, ConfirmActionModal: true } } })
  await flushPromises()
  return w
}

describe('the identity line of a card', () => {
  it('says that a network without a copy is not renewed here', async () => {
    const w = await view([network(1, 'asia', { drift_flags: ['frame_bundle_stale'] })])
    const lines = w.findAll('[data-testid="fed-card-identity"]')
    expect(lines.map((l) => l.text())).toEqual(['Identity not renewed here'])
    expect(lines[0]!.classes()).toContain('fed-card-identity--warn')
    w.unmount()
  })

  it('says nothing where there is nothing to say', async () => {
    const w = await view([network(2, 'rosa')])
    expect(w.findAll('[data-testid="fed-card-identity"]')).toHaveLength(0)
    w.unmount()
  })
})
