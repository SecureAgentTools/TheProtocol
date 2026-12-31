// 90-HA: an accept the registry refuses because a newer delivery stands reads the order again and keeps the sentence.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any>, ui: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

const ME = 'did:theprotocol:eu.theprotocol.cloud:poster'
const detail = (delivery_no: number) => ({ order: { id: 'gwo_s', title: 'Harbour map', status: 'submitted', bounty: '100', currency: 'ECU', poster_did: ME,
  worker_did: 'did:x:worker', deliverable: { text: 'done' }, delivery_no }, bids: [], events: [], names: {} })

describe('the board, when a newer delivery stands', () => {
  beforeEach(() => { h.guild = {}; h.route.query = {}; h.ui = { showSuccess: vi.fn(), showError: vi.fn() } })

  it('a 409 reads the order again, so the next accept names the delivery that stands', async () => {
    h.auth = { token: 'dev-tok', user: { id: 3 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' } }
    let standing = 1                                         // the newer one arrives with the refusal, not before
    h.guild.detail = vi.fn(async () => detail(standing))
    h.guild.verify = vi.fn(async () => ({ ok: true })).mockImplementationOnce(async () => {
      standing = 2
      throw Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } })
    })
    h.route.query = { order: 'gwo_s' }
    const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true, DeliveryFields: true } } })
    await flushPromises()
    const read = h.guild.detail.mock.calls.length
    const accept = async () => {   // no star chosen: the block asks for one first, then asks before it pays
      for (const id of ['wdp-accept', 'wdp-accept', 'wdp-ask-yes']) { await w.get(`[data-testid="${id}"]`).trigger('click'); await flushPromises() }
    }
    await accept()
    expect(h.guild.verify.mock.calls[0].at(-1)).toBe(1)
    expect(h.guild.detail.mock.calls.length).toBeGreaterThan(read)
    expect(w.get('[data-testid="wdp-order-act-error"]').text()).toBe('A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.')
    await accept()
    expect(h.guild.verify.mock.calls[1].at(-1)).toBe(2)
    w.unmount()
  })
})
