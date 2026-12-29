/**
 * V0677 77-W2a (design 6, part W2, its list half): the work desk at the Guild's address. One list of work (an order and its contract are one row) from part
 * W1's read, tabs as addresses, filters on the left (in the address too), the table, a row chosen by the address, cursor paging. The design's never-do list:
 * a party by name, never an address; no "0" or empty list for a read that failed; an address already sent keeps working.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ list: null as any, one: null as any, replace: null as any, route: null as any, admin: false }))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: (...a: any[]) => h.list(...a), getWorkItem: (...a: any[]) => h.one(...a) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route, useRouter: () => ({ replace: (...a: any[]) => h.replace(...a) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7, is_admin: h.admin } }) }))

import GuildDesk from './GuildDesk.vue'

const party = (name: string | null, over: Record<string, any> = {}) => ({ did: `did:theprotocol:${name || 'x'}`, name, firm: null, home: { here: true, name: 'EU' }, ...over })
const row = (key: string, over: Record<string, any> = {}) => ({
  key, kind: 'order', order_id: key, contract_id: null, replica: false, origin: null, title: `Work ${key}`, amount: '80', currency: 'ECU',
  state: { status: 'in_progress', phase: 'agreed' }, deadline: '2026-12-01T00:00:00Z', created_at: '2026-11-27T10:00:00Z',
  parties: { payer: party('Sessions Treasury', { firm: { id: 'o1', name: 'TheProtocol Sessions' } }), provider: party('Reach', { firm: { id: 'o2', name: 'Reach Ltd' }, home: { here: false, name: 'ASIA' } }) },
  my_role: 'payer', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' }, ...over })
const page = (items: any[], over: Record<string, any> = {}) => ({ scope: 'mine', items, next_cursor: null, filters: { applied: {}, not_applied: [] }, served: { tests: false }, ...over })
const refusal = (status: number, detail: string) => Object.assign(new Error(detail), { response: { status, data: { detail } } })
const mountIt = () => mount(GuildDesk, { global: { stubs: { Icon: true, WaitingBids: { name: 'WaitingBids', props: ['tick'], template: '<div />' }, WorkDetail: { props: ['item'], emits: ['acted'], template: '<div data-testid="stub-detail" />' }, ContractPane: { props: ['id'], template: '<div data-testid="stub-contract-pane">{{ id }}</div>' }, TemplatesTab: { emits: ['minted'], template: '<div data-testid="stub-templates" @click="$emit(\'minted\', { id: \'ctr_9\' })" />' }, ContractsDesk: { template: '<div data-testid="stub-contracts-desk" />' }, ContractForm: { template: '<div data-testid="stub-contract-form" />' }, OpenOffers: { template: '<div data-testid="stub-open-offers" />' }, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the work desk', () => {
  beforeEach(() => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: {} as Record<string, any>, hash: '' })
    h.replace = vi.fn((loc: any) => { Object.assign(h.route.query, {}); h.route.query = { ...(loc.query || {}) } })
    h.list = vi.fn(async () => page([row('gwo_1'), row('gwo_2', { my_role: 'provider', state: { status: 'disputed', phase: 'disputed' }, dispute: { id: 9, open: true } })]))
    h.one = vi.fn(); h.admin = false
  })

  it("lists the work with the other party by name, firm and home, never an address", async () => {
    const w = mountIt(); await flushPromises()
    expect(h.list).toHaveBeenCalledWith(expect.objectContaining({ scope: 'mine', role: 'payer' }))
    const first = tid(w, 'wd-row-gwo_1')
    expect(first.text()).toContain('Reach')
    expect(first.text()).toContain('Reach Ltd')
    expect(first.text()).toContain('ASIA')
    expect(first.text()).toContain('80')
    expect(first.text()).not.toContain('did:')
    // I work: the other party is the one who pays, by its firm on one line, the agent's own name on hover (V0679 79-GP B5)
    expect(tid(w, 'wd-row-gwo_2').text()).toContain('TheProtocol Sessions')
    expect(tid(w, 'wd-row-gwo_2').find('.wd-party').attributes('title')).toBe('Sessions Treasury')
    expect(tid(w, 'wd-state-gwo_2').attributes('data-phase')).toBe('disputed')
    expect(tid(w, 'wd-dispute-gwo_2').exists()).toBe(true)
  })

  it('a read that failed is its sentence, never an empty list or 0', async () => {
    h.list = vi.fn(async () => { throw refusal(503, 'the work items could not be read (OperationalError): nothing is shown rather than an empty list; ask again shortly') })
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-error').text()).toContain('could not be read')
    expect(tid(w, 'wd-error').attributes('data-read-failed')).toBeDefined()   // V0678: the console's one read-failed signal (the suite reads it)
    expect(tid(w, 'wd-rows').exists()).toBe(false)
    expect(tid(w, 'wd-empty').exists()).toBe(false)
  })

  it('a filter is a change of address, and the read follows the address', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'wd-f-state-disputed').trigger('click')
    expect(h.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ state: 'disputed' }) }))
    await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'mine', role: 'payer', state: ['disputed'] }))
  })

  it('a row chosen is in the address, and a row the address names is read when it is not on the page', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'wd-row-gwo_2').trigger('click')
    expect(h.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ item: 'gwo_2' }) }))
    await flushPromises()
    expect(tid(w, 'wd-pane').text()).toContain('Work gwo_2')
    h.one = vi.fn(async () => ({ scope: 'mine', item: row('ctr_9', { kind: 'contract', order_id: null, contract_id: 'ctr_9', title: 'A direct contract' }) }))
    h.route.query = { item: 'ctr_9' }
    await flushPromises()
    expect(h.one).toHaveBeenCalledWith('ctr_9')
    // V0689 89-CP: a contract among the work shows the contract's own body, not the order drawer
    expect(tid(w, 'stub-contract-pane').text()).toBe('ctr_9')
    expect(tid(w, 'stub-detail').exists()).toBe(false)
  })

  it("hands the waiting bids each of its polls (90-GD)", async () => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-work' }, query: {}, hash: '' })
    const w = mountIt(); await flushPromises()
    const tick = () => (w.findComponent({ name: 'WaitingBids' }) as any).props('tick')
    const before = tick()
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(tick()).toBe(before + 1)
  })

  it("reads the list again after an act in the pane (90-GD)", async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'wd-row-gwo_2').trigger('click'); await flushPromises()
    const before = h.list.mock.calls.length
    ;(w.findComponent('[data-testid="stub-detail"]') as any).vm.$emit('acted')
    await flushPromises()
    expect(h.list.mock.calls.length).toBe(before + 1)
  })

  it("puts the waiting bids above \"My work\" and on no other tab (90-GD)", async () => {
    const w = mountIt(); await flushPromises()
    expect(w.findComponent({ name: 'WaitingBids' }).exists()).toBe(false)
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-work' }, query: {}, hash: '' })
    const mine = mountIt(); await flushPromises()
    expect(mine.findComponent({ name: 'WaitingBids' }).exists()).toBe(true)
  })

  it('pages by the cursor the read gave', async () => {
    h.list = vi.fn().mockResolvedValueOnce(page([row('gwo_1')], { next_cursor: 'c1' })).mockResolvedValueOnce(page([row('gwo_3')]))
    const w = mountIt(); await flushPromises()
    await tid(w, 'wd-more').trigger('click'); await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: 'c1' }))
    expect(w.findAll('[data-testid^="wd-row-"]')).toHaveLength(2)
    expect(tid(w, 'wd-more').exists()).toBe(false)
  })

  it('the Contracts tab is the contracts\' own views, each its own address, and reads no work list (V0689 89-CP)', async () => {
    const at = async (query: Record<string, any>) => {
      h.route = reactive({ name: 'guild-tab', params: { tab: 'contracts' }, query, hash: '' })
      const w = mountIt(); await flushPromises()
      return w
    }
    h.list = vi.fn(async () => page([]))
    let w = await at({})
    expect(tid(w, 'stub-contracts-desk').exists()).toBe(true)
    expect(tid(w, 'wd-rows').exists()).toBe(false)
    w = await at({ view: 'new' })
    expect(tid(w, 'stub-contract-form').exists()).toBe(true)
    w = await at({ view: 'offers' })
    expect(tid(w, 'stub-open-offers').exists()).toBe(true)
    w = await at({ view: 'templates' })
    expect(tid(w, 'stub-templates').exists()).toBe(true)
    expect(tid(w, 'stub-contracts-desk').exists()).toBe(false)
    expect(tid(w, 'wd-view-contracts').exists()).toBe(true)
    expect(h.list).not.toHaveBeenCalled()
    h.replace = vi.fn()
    await tid(w, 'stub-templates').trigger('click')                              // a template instantiated: its contract opens
    expect(h.replace).toHaveBeenCalledWith(expect.objectContaining({ params: { tab: 'contracts' }, query: { item: 'ctr_9' } }))
  })

  it("asks for no work item on the Contracts tab, whose address names a contract that the tab's own pane reads", async () => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'contracts' }, query: { item: 'contract:ctr_9' } as Record<string, any>, hash: '' })
    h.one = vi.fn(async () => ({ item: row('ctr_9', { kind: 'contract', order_id: null, contract_id: 'ctr_9' }) }))
    mountIt(); await flushPromises()
    expect(h.one).not.toHaveBeenCalled()
    h.route.params = { tab: 'my-orders' }                                        // only the tab changes: "My work" asks for it
    await flushPromises()
    expect(h.one).toHaveBeenCalledWith('contract:ctr_9')
  })

  it("prints a row's amount as the console prints money, never the server's decimal string (V0677 77-W4)", async () => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: {} as Record<string, any>, hash: '' })
    h.list = vi.fn(async () => ({ items: [{ ...row('ctr_a'), kind: 'contract', amount: '1234.50000', currency: 'ECU' }, { ...row('ctr_b'), kind: 'contract', amount: '0', currency: 'ECU' }],
      next_cursor: null, applied: {}, served: {} }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-row-ctr_a').text()).toContain('1,234.5 ECU')
    expect(tid(w, 'wd-row-ctr_b').text()).toContain('0 ECU')
  })

  it('names a filter the read did not apply, and shows the All tab to administrators only', async () => {
    h.list = vi.fn(async () => page([], { filters: { applied: {}, not_applied: [{ name: 'has_test', why: 'agreed tests are not served here' }] } }))
    let w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-not-applied').text()).toContain('agreed tests are not served here')
    expect(tid(w, 'wd-empty').exists()).toBe(true)
    expect(tid(w, 'wd-tab-all').exists()).toBe(false)
    h.admin = true
    w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-tab-all').exists()).toBe(true)
  })

  // V0678 (the console proof's group A): the desk offers Post a task and the guild tour anchors on it. 90-GW: it is a page of the desk, offered
  // to whoever is signed in on every tab; the tabs that are pages hold no list
  it('offers Post a task, the page, on every tab', async () => {
    for (const route of [{ name: 'guild', params: {} }, { name: 'guild-tab', params: { tab: 'my-orders' } }]) {
      h.route = reactive({ ...route, query: {} as Record<string, any>, hash: '' })
      const w = mountIt(); await flushPromises()
      const door = tid(w, 'wd-post')
      expect(door.exists(), route.name).toBe(true)
      expect(door.attributes('data-tour')).toBe('guild-post')
      expect(JSON.parse(door.attributes('data-to') || '{}')).toEqual({ name: 'guild', query: { view: 'post' } })
    }
  })
})
