// 90-HA: a verify the registry refuses because a newer delivery stands reads the order again and keeps the sentence.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
const ME = 'did:theprotocol:eu.theprotocol.cloud:poster'
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: 'did:theprotocol:eu.theprotocol.cloud:poster', name: 'Me' } }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: vi.fn(async () => ({ items: [] })), get: vi.fn(async () => ({})) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: new Proxy({}, { get: () => vi.fn().mockResolvedValue([]) }) }))
vi.mock('@/services/api/settlements', () => ({ settlementsApi: { list: vi.fn().mockResolvedValue({ settlements: [] }) } }))

import BridgeWorkView from './BridgeWorkView.vue'

const row = { id: 'gwo_s', title: 'Harbour map', status: 'submitted', bounty: '100', currency: 'ECU', poster_did: ME, worker_did: 'did:x:worker' }
const detail = (delivery_no: number) => ({ order: { ...row, deliverable: { text: 'done' }, delivery_no }, bids: [], events: [], names: {} })

describe('the work view, when a newer delivery stands', () => {
  beforeEach(() => { h.guild = {} })

  it('a 409 reads the order again, so the next accept names the delivery that stands, and keeps the sentence', async () => {
    h.guild.mine = vi.fn(async () => ({ orders: [row] }))
    h.guild.detail = vi.fn().mockResolvedValueOnce(detail(1)).mockResolvedValue(detail(2))
    h.guild.verify = vi.fn().mockRejectedValueOnce(Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } }))
      .mockResolvedValue({ ok: true })
    const w = mount(BridgeWorkView, { props: { show: true, initialTab: 'guild' }, attachTo: document.body, global: { stubs: { Icon: true } } })
    const page = new DOMWrapper(document.body)   // the view is teleported to the body, as in the app
    await flushPromises()
    await page.get('.bwv-row-btn').trigger('click'); await flushPromises()
    const accept = async () => {   // no star chosen: the block asks for one first, then asks before it pays
      for (const id of ['wdp-accept', 'wdp-accept', 'wdp-ask-yes']) { await page.get(`[data-testid="${id}"]`).trigger('click'); await flushPromises() }
    }
    await accept()
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(page.get('[data-testid="wdp-order-act-error"]').text()).toContain('A newer delivery came at 10:00 UTC.')
    await accept()
    expect(h.guild.verify.mock.calls[1].at(-1)).toBe(2)
    w.unmount()
  })
})
