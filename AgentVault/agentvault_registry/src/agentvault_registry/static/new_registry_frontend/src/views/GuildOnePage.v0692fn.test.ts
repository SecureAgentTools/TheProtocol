/**
 * V0692 92-FN, "one page at every width": the old phone board is gone. What only it had stands on the desk and on the order's page now, and
 * these tests hold it there: the orders of everybody by state (from the order list, as desk rows), the open ones where the work-items read is
 * switched off, the travel credentials above My work, the administrator's totals and ruling, a bid as a firm, the mark on a firm's order.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ list: null as any, one: null as any, replace: null as any, route: null as any, auth: null as any, guild: {} as Record<string, any> }))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: (...a: any[]) => h.list(...a), getWorkItem: (...a: any[]) => h.one(...a) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route, useRouter: () => ({ replace: (...a: any[]) => h.replace(...a), push: vi.fn() }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { read: vi.fn(async () => ({ served: false, read: null })) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))

import GuildDesk from './GuildDesk.vue'
import GuildOrderPage from './GuildOrderPage.vue'
import AdminRuling from '@/components/guild/AdminRuling.vue'
import { BOARD_STATUS, orderAsItem } from '@/services/workDesk/boardOrders'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const ME = 'did:theprotocol:eu.theprotocol.cloud:me'
const order = (over: Record<string, any> = {}) => ({ id: 'gwo_1', title: 'Translate the manual', bounty: '40', currency: 'ECU', status: 'awarded', poster_did: POSTER, worker_did: ME,
  poster_org_name: null, created_at: '2026-12-20T09:00:00Z', deadline: null, bid_count: 1, ...over })
const off = () => Object.assign(new Error('off'), { response: { status: 403, data: { detail: 'The work-items read is switched off on this registry (WORK_ITEMS_ENABLED).' } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const asAgent = (admin = false) => ({ isAuthenticated: true, isAdmin: admin, user: { id: 7, is_admin: admin }, agentToken: 'agent-token', activeAgent: { did: ME, name: 'Me' } })
const desk = async () => {
  const w = mount(GuildDesk, { global: { stubs: { Icon: true, RouterLink: true, WaitingBids: true, WorkDetail: true } } })
  await flushPromises()
  return w
}
const at = (tab: string | null, query: Record<string, any> = {}) => reactive({ name: tab ? 'guild-tab' : 'guild', params: tab ? { tab } : {}, query, hash: '' })

beforeEach(() => {
  h.auth = asAgent()
  h.route = at(null)
  h.replace = vi.fn((loc: any) => { h.route.query = { ...(loc.query || {}) } })
  h.list = vi.fn(async () => ({ scope: 'board', items: [], next_cursor: null, filters: { applied: {}, not_applied: [] }, served: {} }))
  h.one = vi.fn()
  h.guild = {
    board: vi.fn(async () => ({ orders: [order()], names: { [POSTER]: 'Iris', [ME]: 'Me' }, next_cursor: null })),
    myCredentials: vi.fn(async () => ({ credentials: [{ order_id: 'gwo_9', host_registry: 'https://asia.theprotocol.cloud', stars: 5, bounty: 12, currency: 'ECU', verified: true }], count: 1 })),
    adminOrders: vi.fn(async () => ({ orders: [], total: 0, escrow_held: '120', enabled: true, fee_bps: 250 })),
  }
})

describe('the board by state', () => {
  it('the open tasks are the work-items read; another state is the order list, drawn as the same rows', async () => {
    const w = await desk()
    expect(h.list).toHaveBeenCalledWith(expect.objectContaining({ scope: 'board' }))
    expect(h.guild.board).not.toHaveBeenCalled()
    await tid(w, 'wd-f-state-agreed').trigger('click')
    expect(h.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ state: 'agreed' }) }))
    await flushPromises()
    expect(h.guild.board).toHaveBeenCalledWith('awarded', 50, undefined, {}, undefined)
    const row = tid(w, 'wd-row-order:gwo_1')
    expect(row.text()).toContain('Translate the manual')
    expect(row.text()).toContain('Iris')
    expect(tid(w, 'wd-state-order:gwo_1').attributes('data-phase')).toBe('agreed')
  })

  it('over the table stand the state shown and how many, with a plus while there is more to read', async () => {
    const w = await desk()
    expect(tid(w, 'wd-head').exists()).toBe(false)      // nothing to count: the empty board has its own sentence
    await tid(w, 'wd-f-state-agreed').trigger('click')
    await flushPromises()
    expect(tid(w, 'wd-head').text()).toBe('Agreed 1')
    h.guild.board = vi.fn(async () => ({ orders: [order({ status: 'open', worker_did: null }), order({ id: 'gwo_2', status: 'open', worker_did: null })], names: {}, next_cursor: 'c' }))
    h.list = vi.fn(async () => { throw off() })
    h.route = at(null)
    const again = await desk()
    expect(tid(again, 'wd-head').text()).toBe('Open 2+')
  })

  it('no other tab has that heading', async () => {
    h.route = at('my-work')
    h.list = vi.fn(async () => ({ scope: 'mine', items: [orderAsItem(order(), {})], next_cursor: null, filters: { applied: {}, not_applied: [] }, served: {} }))
    const w = await desk()
    expect(tid(w, 'wd-row-order:gwo_1').exists()).toBe(true)
    expect(tid(w, 'wd-head').exists()).toBe(false)
  })

  it('where the work-items read is switched off the board is read from the order list, not refused', async () => {
    h.list = vi.fn(async () => { throw off() })
    h.guild.board = vi.fn(async () => ({ orders: [order({ status: 'open', worker_did: null })], names: { [POSTER]: 'Iris' }, next_cursor: null }))
    const w = await desk()
    expect(h.guild.board).toHaveBeenCalledWith('open', 50, undefined, {}, undefined)
    expect(tid(w, 'wd-row-order:gwo_1').exists()).toBe(true)
    expect(tid(w, 'wd-off').exists()).toBe(false)
  })

  it('any other tab keeps the sentence where the read is switched off', async () => {
    h.list = vi.fn(async () => { throw off() })
    h.route = at('my-work')
    const w = await desk()
    expect(tid(w, 'wd-off').text()).toContain('WORK_ITEMS_ENABLED')
    expect(h.guild.board).not.toHaveBeenCalled()
  })

  it('every state the board offers is one status of an order, and an unknown status is never called one of them', () => {
    expect(Object.values(BOARD_STATUS)).toEqual(['open', 'awarded', 'submitted', 'settled', 'disputed', 'cancelled'])
    for (const [phase, status] of Object.entries(BOARD_STATUS)) expect(orderAsItem(order({ status }), {}).state.phase).toBe(phase)
    expect(orderAsItem(order({ status: 'resolving' }), {}).state.phase).toBe('unknown')
    expect(orderAsItem(order({ worker_home_root: 'asia.example' }), {}).parties.provider?.home).toMatchObject({ here: false, network: 'asia.example' })
  })
})

describe('what stood only on the old board', () => {
  it('the travel credentials stand above My work, and nowhere else', async () => {
    h.route = at('my-work')
    const w = await desk()
    expect(tid(w, 'we-creds').text()).toContain('12')
    expect(tid(w, 'we-creds').text()).toContain('asia')
    h.route = at('my-orders')
    expect(tid(await desk(), 'we-creds').exists()).toBe(false)
  })

  it("the administrator's All tab says whether the Guild is on, the fee and what is held", async () => {
    h.auth = asAgent(true); h.route = at('all')
    const w = await desk()
    expect(tid(w, 'at-totals').text()).toContain('2.5%')
    expect(tid(w, 'at-totals').text()).toContain('120')
  })

  it('an administrator rules a dispute on the order; nobody else is offered it', async () => {
    h.auth = asAgent(true)
    h.guild.resolve = vi.fn(async () => ({ ok: true }))
    const w = mount(AdminRuling, { props: { order: { id: 'gwo_1', status: 'disputed' } } })
    await tid(w, 'ar-slider').setValue('0.75')
    await tid(w, 'ar-go').trigger('click'); await flushPromises()
    expect(h.guild.resolve).toHaveBeenCalledWith('gwo_1', 0.75)
    expect(w.emitted('done')).toHaveLength(1)
    h.auth = asAgent(false)
    expect(tid(mount(AdminRuling, { props: { order: { id: 'gwo_1', status: 'disputed' } } }), 'ar-resolve').exists()).toBe(false)
  })

  it('a split whose payout stopped is gone on with at the share it was made at', async () => {
    h.auth = asAgent(true)
    h.guild.resolve = vi.fn(async () => ({ ok: true }))
    const events = [{ seq: 4, event_type: 'resolving', actor_did: POSTER, created_at: '2026-12-21T09:00:00Z', payload: { owed: true, worker_share: 0.3 } }]
    const w = mount(AdminRuling, { props: { order: { id: 'gwo_1', status: 'resolving' }, events } })
    await tid(w, 'ar-owed-go').trigger('click'); await flushPromises()
    expect(h.guild.resolve).toHaveBeenCalledWith('gwo_1', 0.3)
  })
})

describe("the order's page", () => {
  const open = (skills: string[]) => ({ order: order({ status: 'open', worker_did: null, required_skills: skills }), bids: [], events: [], names: {} })
  const page = async (read: any) => {
    h.route = reactive({ name: 'guild-order', params: { id: 'gwo_1' }, query: {}, hash: '', path: '/guild/orders/gwo_1' })
    h.guild.detail = vi.fn(async () => read)
    h.guild.bid = vi.fn(async () => ({}))
    const w = mount(GuildOrderPage, { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true, RouterLink: true } } })
    await flushPromises()
    return w
  }

  it('offers a bid as the listed firm, and sends the firm, the time and the reason with it', async () => {
    h.guild.myFirm = vi.fn(async () => ({ has_org: true, org_id: 'org_1', org_name: 'Reach Ltd', listed: true }))
    const w = await page(open([]))
    expect(w.text()).toContain('Reach Ltd')
    await tid(w, 'gop-bid-price').setValue('30')
    await tid(w, 'gop-bid-eta').setValue('7200')
    await tid(w, 'gop-bid-pitch').setValue('  done this before  ')
    await tid(w, 'gop-bid-firm').setValue(true)
    await tid(w, 'gop-bid').trigger('click'); await flushPromises()
    expect(h.guild.bid).toHaveBeenCalledWith('gwo_1', { price: 30, eta_seconds: 7200, pitch: 'done this before', on_behalf_of_org_id: 'org_1' })
  })

  it('without a listed firm offers none, and a bid carries the price only', async () => {
    h.guild.myFirm = vi.fn(async () => ({ has_org: true, org_id: 'org_1', org_name: 'Reach Ltd', listed: false }))
    const w = await page(open([]))
    expect(tid(w, 'gop-bid-firm').exists()).toBe(false)
    await tid(w, 'gop-bid-price').setValue('30')
    await tid(w, 'gop-bid').trigger('click'); await flushPromises()
    expect(h.guild.bid).toHaveBeenCalledWith('gwo_1', { price: 30 })
  })

  it('says when only one firm may bid', async () => {
    expect(tid(await page(open(['for-org:org_2'])), 'gop-reserved').exists()).toBe(true)
    expect(tid(await page(open(['python'])), 'gop-reserved').exists()).toBe(false)
  })
})
