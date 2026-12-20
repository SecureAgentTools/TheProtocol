/**
 * V0687 87-TG: the phone's work page between two networks: what is hosted there, how it is paid, who bids from there, and an order nobody can pay any
 * more. Every answer is the registry's own, recorded (services/guild/otherNetwork.fixture.ts).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/pocket/earn', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', async () => {
  const { POSTER } = await import('@/services/guild/otherNetwork.fixture')
  return { useAuthStore: () => ({ token: 'dev-tok', activeAgent: { did: POSTER } }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  const { POSTER } = await import('@/services/guild/otherNetwork.fixture')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: POSTER, name: 'Me' }]), noAgentReason: ref(''), ensureAgentFor: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'
import { CREDENTIAL, OPEN, SUBMITTED, THEIR_ORDER, WAITS } from '@/services/guild/otherNetwork.fixture'

const THERE = 'on another network (partner.example.net)'
async function phone(query: Record<string, string> = {}) {
  h.route.query = query
  const w = mount(PocketEarn, { global: { stubs: { Icon: true, ActingContextNotice: true } } })
  await flushPromises()
  return { w, get: (id: string) => w.get(`[data-testid="${id}"]`), has: (id: string) => w.find(`[data-testid="${id}"]`).exists() }
}
async function sheet(read: any) {
  h.guild.detail = vi.fn(async () => read)
  return phone({ order: read.order.id })
}

describe('the phone and another network', () => {
  beforeEach(() => { h.guild = {} })

  it('an order of their board names the network in the list, and its bid sheet says who sends the bid and how the worker is paid', async () => {
    h.guild.networkBoard = vi.fn(async () => ({ orders: [THEIR_ORDER, { ...THEIR_ORDER, id: 'gwo_sister', host_name: 'Sister', host_root: undefined }], total: 2, peers_polled: 2 }))
    const { w, get, has } = await phone()
    const rows = w.findAll('[data-testid="pe-find-order"]')
    expect(rows.map((r) => r.get('.pe-host').text())).toEqual([`Partner Frame, ${THERE}`, 'Sister'])
    await rows[0].trigger('click')
    expect(get('pe-bid-network').text()).toBe('Hosted on Partner Frame, on another network (partner.example.net). Your home registry sends your bid there. '
      + 'You are paid on your own ledger in its unit, at the rate on the day of the payment, less the exchange fee.')
    await rows[1].trigger('click')
    expect(has('pe-bid-network')).toBe(false)
    expect(w.get('.pe-bid-host').text()).toContain('Hosted on Sister')           // a registry of this network, as before
  })

  it('a credential of work done there names the network', async () => {
    h.guild.owned = vi.fn(async () => ({ orders: [], total: 0 }))
    h.guild.myCredentials = vi.fn(async () => ({ credentials: [CREDENTIAL], count: 1 }))
    const { w } = await phone()
    await w.findAll('.pe-tab')[1].trigger('click')
    await flushPromises()
    expect(w.get('.pe-cred-host').text()).toContain(THERE)
  })

  it('the order\'s sheet: bidders with their network, how the worker is paid, and the acceptance while it can pay', async () => {
    const open = await sheet(OPEN)
    expect(open.w.findAll('.pe-ord-bidder').map((b) => b.text().endsWith(`, ${THERE}`))).toEqual([true, true])
    expect(open.w.findAll('.pe-award')).toHaveLength(2)                          // the registry's answer counts no bids: the sheet does
    const { get } = await sheet(SUBMITTED)
    expect(get('other-network-pay').text()).toContain('5.25 BCU')
    expect(get('pe-accept').attributes('disabled')).toBeUndefined()
  })

  it('once nobody can pay the worker it says so, and Accept is closed', async () => {
    const { get, has } = await sheet(WAITS)
    expect(get('other-network-waits').text()).toContain('An administrator of this registry ends this order: the room kept for it has ended')
    expect(get('pe-accept').attributes('disabled')).toBeDefined()
    expect(has('other-network-pay')).toBe(false)
  })
})
