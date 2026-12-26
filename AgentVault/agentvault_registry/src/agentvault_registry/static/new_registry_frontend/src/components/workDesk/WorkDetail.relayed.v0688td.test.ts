/**
 * V0688 88-TD part 1: the drawer of a contract mirror that is a Guild order this registry's agent bid on at another registry. Exactly one bid that fits:
 * the order's hand-in, relayed through this registry, in place of the contract's door. Two that fit: no hand-in, each order named by its own page. None:
 * the contract's door, as before.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const CLIENT = 'did:theprotocol:eu.test:client'
const WORKER = 'did:theprotocol:partner.test:worker'
const h = vi.hoisted(() => ({ rows: [] as any[], read: null as any, act: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { detail: vi.fn(),
  relayedWork: (...a: any[]) => h.read(...a), crossRegistryAct: (...a: any[]) => h.act(...a) } }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: vi.fn(async () => ({
  id: 'ctr_r1', replica: true, home_registry: 'EU', home_network: null, status: 'agreed', client_did: CLIENT, provider_did: WORKER,
  title: 'Translate a page', currency: 'PTN', total_amount: '60', stale: false, released_milestones: [] })), accept: vi.fn(), submitMilestone: vi.fn(), cancel: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: { did: WORKER, name: 'Worker' } }) }))
import WorkDetail from './WorkDetail.vue'

const row = (order_id: string, over: Record<string, any> = {}) => ({ order_id, host_key: 'eu.test', host_registry: 'https://eu.test:8443', host_name: 'EU', partner: true,
  bidder_did: WORKER, price: '4', title: 'Translate a page', ...over })
const item = { key: 'ctr_r1', kind: 'contract', order_id: null, contract_id: 'ctr_r1', replica: true, origin: null, title: 'Translate a page', amount: '60', currency: 'PTN',
  state: { status: 'agreed', phase: 'agreed' }, deadline: null, created_at: null,
  parties: { payer: { did: CLIENT, name: 'Halden', firm: null, home: { here: false, name: 'EU' } }, provider: { did: WORKER, name: 'Worker', firm: null, home: { here: true, name: 'Partner' } } },
  my_role: 'provider', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' } }
const mountIt = () => mount(WorkDetail, { props: { item: item as any }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a :data-to="to"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the drawer of a mirror of an order bid on at another registry', () => {
  beforeEach(() => { h.rows = []; h.read = vi.fn(async () => ({ orders: h.rows })); h.act = vi.fn(async () => ({ status: 'submitted' })) })

  it('shows the order\'s hand-in instead of the contract\'s door when exactly one bid fits, and hands the work in as that order', async () => {
    h.rows = [row('gwo_5f5f'), row('gwo_other', { title: 'Another job' }), row('gwo_elsewhere', { host_key: 'other.test', host_name: 'Other' })]
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wdp-relayed').exists()).toBe(true)
    expect(tid(w, 'wdp-replica').exists()).toBe(false)
    expect(tid(w, 'replica-door').exists()).toBe(false)
    await tid(w, 'relayed-hand-text').setValue('Translated.')
    await tid(w, 'relayed-hand-submit').trigger('click'); await flushPromises()
    expect(h.act).toHaveBeenCalledWith({ target_registry_url: 'https://eu.test:8443', order_id: 'gwo_5f5f', action: 'submit', deliverable: { text: 'Translated.' } })
  })

  it('never chooses between two: no hand-in and no contract door, and each order is named by its own page', async () => {
    h.rows = [row('gwo_a'), row('gwo_b')]
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wdp-relayed').exists() || tid(w, 'relayed-hand-in').exists() || tid(w, 'wdp-replica').exists()).toBe(false)
    const several = tid(w, 'wdp-relayed-several')
    expect(several.exists()).toBe(true)
    expect(several.findAll('a').map((a: any) => a.attributes('data-to'))).toEqual(['/guild/orders/gwo_a', '/guild/orders/gwo_b'])
  })

  it('keeps the contract\'s door when no bid fits, or when the record could not be read', async () => {
    h.rows = [row('gwo_x', { title: 'A different order' })]
    const none = mountIt(); await flushPromises()
    expect(tid(none, 'wdp-replica').exists()).toBe(true)
    expect(tid(none, 'wdp-relayed').exists()).toBe(false)
    h.read = vi.fn(async () => { throw new Error('Network Error') })
    const failed = mountIt(); await flushPromises()
    expect(tid(failed, 'wdp-replica').exists()).toBe(true)
  })
})
