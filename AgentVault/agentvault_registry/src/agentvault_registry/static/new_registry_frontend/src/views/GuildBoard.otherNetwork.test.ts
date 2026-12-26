/**
 * V0687 87-TG: the board between two networks: an order of another network's board, a worker and bidders over there, the credential of work done
 * there. Every answer is the registry's own, recorded (services/guild/otherNetwork.fixture.ts).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any>, ui: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', async () => {
  const { POSTER } = await import('@/services/guild/otherNetwork.fixture')
  return { useAuthStore: () => ({ token: 'dev-tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: POSTER, name: 'Me' } }) }
})
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))

import GuildBoard from './GuildBoard.vue'
import { BOARD_ROW, CREDENTIAL, OPEN, SUBMITTED, THEIR_ORDER, WAITS } from '@/services/guild/otherNetwork.fixture'

const THERE = 'on another network (partner.example.net)'
async function board(query: Record<string, string> = {}) {
  h.route.query = query
  const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
  await flushPromises()
  const press = async (id: string) => { await w.get(`[data-testid="${id}"]`).trigger('click'); await flushPromises() }
  return { w, press, get: (id: string) => w.get(`[data-testid="${id}"]`), has: (id: string) => w.find(`[data-testid="${id}"]`).exists() }
}
async function opened(read: any) {
  h.guild.detail = vi.fn(async () => read)
  return board({ order: read.order.id })
}

describe('the board and another network', () => {
  beforeEach(() => { h.guild = {}; h.ui = { showSuccess: vi.fn(), showError: vi.fn() } })

  it('an order of their board names the network on its card and where it is hosted, and says how its worker is paid', async () => {
    h.guild.networkBoard = vi.fn(async () => ({ orders: [THEIR_ORDER, { ...THEIR_ORDER, id: 'gwo_sister', host_name: 'Sister', host_root: undefined }], total: 2, peers_polled: 2 }))
    const { w, press, get, has } = await board()
    await press('gld-tab-network')
    expect(w.findAll('.gld-host-badge').map((b) => b.text())).toEqual([`Partner Frame, ${THERE}`, 'Sister'])
    await press(`gld-open-${THEIR_ORDER.id}`)
    expect(w.get('.gld-firm-payee').text()).toContain(`Hosted on Partner Frame, ${THERE}`)
    expect(get('gld-net-payout').text()).toBe('You are paid on your home ledger in its own unit, at the rate on the day of the payment, less the exchange fee.')
    expect(w.text()).not.toContain('2PC')
    await press('gld-open-gwo_sister')
    expect(has('gld-net-payout')).toBe(false)
    expect(w.text()).toContain('2PC cross-registry rail')                        // a registry of this network, as before
  })

  it('a bid on their order sends the order\'s title with it, for this registry\'s own record of the bid (V0688 88-TD)', async () => {
    h.guild.networkBoard = vi.fn(async () => ({ orders: [THEIR_ORDER], total: 1, peers_polled: 1 }))
    h.guild.crossRegistryAct = vi.fn(async () => ({ bid_id: 3 }))
    const { w, press } = await board()
    await press('gld-tab-network')
    await press(`gld-open-${THEIR_ORDER.id}`)
    await w.get('.gld-act-bid input[type="number"]').setValue(THEIR_ORDER.bounty - 1)
    await w.get('.gld-act-bid .gld-btn-primary').trigger('click'); await flushPromises()
    expect(h.guild.crossRegistryAct).toHaveBeenCalledTimes(1)
    const sent = h.guild.crossRegistryAct.mock.calls[0][0]
    expect(sent.action).toBe('bid')
    expect(sent.order_id).toBe(THEIR_ORDER.id)
    expect(sent.order_title).toBe(THEIR_ORDER.title)
  })

  it('a card names the network of its worker, and nobody else\'s', async () => {
    h.guild.board = vi.fn(async (status: string) => ({ orders: status === 'awarded' ? [BOARD_ROW, { ...BOARD_ROW, id: 'gwo_home', worker_home_root: null }] : [], total: 0, names: {} }))
    const { w, press } = await board()
    await press('gld-tab-awarded')
    expect(w.findAll('[data-testid="gld-card-worker"]').map((c) => c.text())).toEqual([`an agent, ${THERE}`, 'an agent with no name'])
  })

  it('a credential of work done there names the network', async () => {
    h.guild.myCredentials = vi.fn(async () => ({ credentials: [CREDENTIAL], count: 1 }))
    const { w, press } = await board()
    await press('gld-tab-mine')
    expect(w.get('.gld-cred').text()).toContain(`pframe, ${THERE}`)
  })

  it('the order\'s panel: bids with their network, how the worker is paid, and the acceptance while it can pay', async () => {
    const open = await opened(OPEN)
    expect(open.w.findAll('.gld-bid code').map((c) => c.text())).toEqual([`did:theprotocol…payee, ${THERE}`, `did:theprotocol…other, ${THERE}`])
    expect(open.has('other-network-pay')).toBe(false)
    const { get } = await opened(SUBMITTED)
    expect(get('other-network-pay').text()).toContain('5.25 BCU')
    expect(get('gld-accept').attributes('disabled')).toBeUndefined()
  })

  it('once nobody can pay the worker it says so, and Accept is closed', async () => {
    const { w, get, has } = await opened(WAITS)
    expect(get('other-network-waits').text()).toContain('An administrator of this registry ends this order: the room kept for it has ended')
    expect(get('gld-accept').attributes('disabled')).toBeDefined()
    expect(w.findAll('button').find((b) => b.text().includes('Reject'))!.attributes('disabled')).toBeUndefined()
    expect(has('other-network-pay')).toBe(false)
  })
})
