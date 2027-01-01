/**
 * V0690 90-GD, the phone's Work page: the whole task before a bid, my bids in a list, work won on another registry with its hand-in,
 * no star set for anybody, one question before an act, "Post a task" with the desk's fields, and no second agent switch.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const ME = 'did:theprotocol:eu.test:my-agent'
const WORKER = 'did:theprotocol:eu.test:some-worker-with-a-long-name'
const AT = 'https://alpha.test:8443'

const h = vi.hoisted(() => ({
  route: null as any, guild: {} as Record<string, any>, get: null as any, rep: null as any, restore: null as any, acting: '' as string,
  verify: null as any, lock: false,
}))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/pocket/payments', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }), RouterLink: { template: '<a><slot /></a>' } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 7 }, activeAgent: h.acting ? { did: h.acting, name: 'Mine' } : null,
  availableAgents: [{ did: ME, name: 'Mine', reputation_score: 40 }] }) }))
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: ME, name: 'Mine' }]), noAgentReason: ref(null), chooseReason: ref(null),
    ensureAgentFor: vi.fn().mockResolvedValue(true), restoreActing: h.restore }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(h.lock), verify: h.verify }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/composables/useRegistryConfig', async (keep) => ({ ...(await keep<Record<string, unknown>>()),
  loadRegistryConfig: vi.fn().mockResolvedValue({ guild_acceptance_mode: 'enforce', guild_acceptance_kinds: ['schema', 'attested'] }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: any[]) => h.get(...a), post: vi.fn() } }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: (...a: any[]) => h.rep(...a) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'
import { sheetOpen } from '@/composables/useNoticeFloor'

const STUBS = { global: { stubs: { Icon: true, ActingContextNotice: true, RouterLink: true, AgreedTest: true, OtherNetworkWork: true, AgentFinder: true } } }
const open = async () => { const w = mount(PocketEarn, STUBS); await flushPromises(); return w }
const id = (w: any, testid: string) => w.find(`[data-testid="${testid}"]`)

const BOARD = { id: 'gwo_here', title: 'Check the figures', bounty: '40', currency: 'ECU', poster_did: WORKER, status: 'open', bid_count: 0 }
const FULL = {
  order: { id: 'gwo_here', title: 'Check the figures', spec: 'Read every line of the sheet and say which sum is wrong.', bounty: '40', currency: 'ECU', status: 'open',
    poster_did: WORKER, stake_required: '5', min_reputation: null, acceptance_kind: 'schema', deadline: new Date(Date.now() + 3 * 86400_000).toISOString(),
    fee_bps: 250, pays_the_bid: true },
  bids: [] as any[], events: [], names: { [WORKER]: 'Harbor Clerk' },
}
const relayedRow = (over: Record<string, any> = {}) => ({ order_id: 'gwo_there', host_key: 'alpha.test', host_registry: AT, host_name: 'Alpha', partner: false,
  bidder_did: ME, price: '12', title: 'Translate the page', state: null, ...over })

beforeEach(() => {
  h.acting = ME
  h.lock = false
  h.route.query = {}
  h.guild = {}
  h.restore = vi.fn().mockResolvedValue(true)
  h.verify = vi.fn().mockResolvedValue(true)
  h.rep = vi.fn().mockResolvedValue({ mode: 'off' })
  h.get = vi.fn().mockRejectedValue({})
  window.localStorage.clear()
})

describe('the header chooses the agent', () => {
  it('has no second switch on the page', async () => {
    const w = await open()
    expect(w.find('select#pocketearn-sel-16').exists()).toBe(false)
    expect(w.text()).not.toContain('Working as')
  })

  it('a phone that arrives acting as nobody takes its saved or only agent', async () => {
    h.acting = ''
    await open()
    expect(h.restore).toHaveBeenCalledTimes(1)
  })

  it('one that acts already is left as it is (the control)', async () => {
    await open()
    expect(h.restore).not.toHaveBeenCalled()
  })
})

describe('the whole task before the bid', () => {
  async function sheet(read: any = FULL) {
    h.guild.board = vi.fn().mockResolvedValue({ orders: [BOARD], names: { [WORKER]: 'Harbor Clerk' } })
    h.guild.detail = vi.fn().mockResolvedValue(read)
    const w = await open()
    await id(w, 'pe-find-order').trigger('click')
    await flushPromises()
    return w
  }

  it('the list names the poster, and the sheet shows the task, the day, the bond and the test', async () => {
    const w = await sheet()
    expect(id(w, 'pe-find-order').text()).toContain('Harbor Clerk')
    expect(id(w, 'pe-spec').text()).toBe('Read every line of the sheet and say which sum is wrong.')
    expect(id(w, 'pe-due').exists()).toBe(true)
    expect(id(w, 'pe-bond').text()).toBe('5 ECU')
    expect(id(w, 'pe-checked').text()).toBe('a program that checks the file')
    expect(id(w, 'pe-poster').text()).toBe('Harbor Clerk')
  })

  it('a bid is a price, a time and up to 2,000 signs; with a bond it asks first; the sheet stays after it', async () => {
    h.guild.bid = vi.fn().mockResolvedValue({ ok: true })
    const w = await sheet()
    expect(id(w, 'pe-bid-pitch').attributes('maxlength')).toBe('2000')
    expect(id(w, 'pe-may-change').text()).toBe('While the task is open you can change your bid or take it back.')
    expect(id(w, 'pe-pays').text()).toBe('You get 39 ECU: 40 less 2.5 % for the Guild.')
    await id(w, 'pe-bid-price').setValue('30')
    await id(w, 'pe-bid-eta').setValue('86400')
    await id(w, 'pe-bid-pitch').setValue('I have checked sheets like this.')
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    expect(h.guild.bid).not.toHaveBeenCalled()                                   // the bond is asked for first
    expect(id(w, 'pe-bond-ask').text()).toContain('A bid locks 5 ECU of yours')
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    expect(h.guild.bid).toHaveBeenCalledWith('gwo_here', { price: 30, eta_seconds: 86400, pitch: 'I have checked sheets like this.' }, expect.anything())
    expect(id(w, 'pe-bid-done').text()).toContain('You bid 30 ECU, done in 1 day.')
    expect(id(w, 'pe-bid-done').text()).toContain('While the task is open you can change your bid or take it back.')
    expect(id(w, 'pe-bid-sheet').exists()).toBe(true)
  })

  it('the fingerprint, where armed, stands before a bid with a bond and not before one without', async () => {
    h.lock = true
    h.verify = vi.fn().mockResolvedValue(false)
    h.guild.bid = vi.fn().mockResolvedValue({ ok: true })
    const w = await sheet()
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    expect(h.verify).toHaveBeenCalledTimes(1)
    expect(h.guild.bid).not.toHaveBeenCalled()
    expect(id(w, 'pe-bid-stopped').text()).toContain('nothing moved')
    const free = await sheet({ ...FULL, order: { ...FULL.order, stake_required: null } })
    await free.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    expect(h.verify).toHaveBeenCalledTimes(1)
    expect(h.guild.bid).toHaveBeenCalledTimes(1)
  })

  it('what keeps this agent from bidding stands instead of the form', async () => {
    const w = await sheet({ ...FULL, order: { ...FULL.order, min_reputation: 100 } })
    expect(id(w, 'pe-cannot').attributes('data-why')).toBe('reputation')
    expect(id(w, 'pe-cannot').text()).toContain('asks for a reputation of 100')
    expect(id(w, 'pe-bid-go').exists()).toBe(false)
    expect(id(w, 'pe-spec').exists()).toBe(true)                                 // the task reads all the same
  })

  it('with no acting agent the sheet points at the header, where the phone chooses it', async () => {
    h.acting = ''
    const w = await sheet()
    expect(id(w, 'pe-cannot').text()).toContain('Choose an agent in the header to bid. You can read every task without it.')
  })

  it('an open sheet sends the notes to the top, and closing it lets them back', async () => {
    const w = await sheet()
    expect(sheetOpen.value).toBe(true)
    await w.find('[data-testid="pe-bid-sheet"] .pe-ghost').trigger('click'); await flushPromises()
    expect(sheetOpen.value).toBe(false)
    w.unmount()
  })
})

describe('my bids and the work on other registries', () => {
  const MINE = { bid_id: 3, order_id: 'gwo_here', bidder_did: ME, price: '30', eta_seconds: 86400, stake_amount: '5', title: 'Check the figures', bounty: '40', currency: 'ECU',
    deadline: FULL.order.deadline, poster_did: WORKER, my_parties: [{ role: 'bidder', agent_did: ME, name: 'Mine', via: 'agent' }] }

  async function mine(rows: any[], bids: any[] = [MINE]) {
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [], bids, total: 0 })
    h.guild.relayedWork = vi.fn().mockResolvedValue({ orders: rows })
    h.guild.myCredentials = vi.fn().mockResolvedValue({ credentials: [], count: 0 })
    h.guild.detail = vi.fn().mockResolvedValue(FULL)
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    return w
  }

  it('my bids stand under "Waiting for an answer": here with time, bond and agent; elsewhere with no word yet', async () => {
    const w = await mine([relayedRow()])
    const rows = w.findAll('[data-testid="pe-waiting-row"]')
    expect(w.text()).toContain('Waiting for an answer')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('30')
    expect(rows[0].text()).toMatch(/done in 1 day · bond 5 ECU · due .+ · Mine/)
    expect(rows[1].text()).toContain('No word from Alpha yet.')
    expect(w.text()).not.toContain('No work yet')
    await rows[0].trigger('click'); await flushPromises()
    expect(id(w, 'pe-standing').text()).toContain('30 ECU')
    expect(id(w, 'pe-bid-go').exists()).toBe(false)
  })

  it('work won elsewhere opens with its hand-in once its registry says it is awarded', async () => {
    h.get = vi.fn().mockResolvedValue({ data: { order: { status: 'awarded', currency: 'ACU', spec: 'Translate it.' }, host_name: 'Alpha' } })
    const w = await mine([relayedRow({ state: 'awarded' })], [])
    expect(w.findAll('[data-testid="pe-waiting-row"]')).toHaveLength(0)
    await id(w, 'pe-elsewhere-row').trigger('click'); await flushPromises()
    expect(h.get).toHaveBeenCalledWith('/guild/network-board/order', expect.objectContaining({ params: { at: AT, id: 'gwo_there' } }))
    expect(id(w, 'relayed-hand-in').exists()).toBe(true)
    expect(id(w, 'relayed-hand-submit').exists()).toBe(true)
    expect(id(w, 'pe-work-at').exists()).toBe(false)                              // the hand-in's own words say where it goes
  })

  it('work already handed in says so, not an empty box', async () => {
    h.get = vi.fn().mockResolvedValue({ data: { order: { status: 'submitted', currency: 'ACU' }, host_name: 'Alpha' } })
    const w = await mine([relayedRow({ state: 'awarded' })], [])
    await id(w, 'pe-elsewhere-row').trigger('click'); await flushPromises()
    expect(id(w, 'pe-work-says').text()).toBe('Handed in. It waits for the poster at Alpha.')
    expect(id(w, 'pe-work-at').text()).toContain('This task is on Alpha.')
    expect(id(w, 'relayed-hand-in').exists()).toBe(false)
  })

  it('where the registry never said, the sheet does not claim the bid was chosen', async () => {
    h.get = vi.fn().mockResolvedValue({ data: { order: { status: 'awarded', currency: 'ACU' }, host_name: 'Alpha' } })
    const w = await mine([relayedRow()], [])
    await id(w, 'pe-waiting-row').trigger('click'); await flushPromises()
    expect(id(w, 'pe-work-says').text()).toBe('The task is awarded. If your bid was chosen, hand the work in here.')
    expect(id(w, 'relayed-hand-in').exists()).toBe(true)
  })

  it('a notification\'s door to a task held elsewhere opens it', async () => {
    h.guild.detail = vi.fn().mockRejectedValue({ response: { status: 404, data: { detail: 'Order not found' } } })
    h.guild.relayedWork = vi.fn().mockResolvedValue({ orders: [relayedRow({ state: 'awarded' })] })
    h.get = vi.fn().mockResolvedValue({ data: { order: { status: 'awarded' }, host_name: 'Alpha' } })
    h.route.query = { order: 'gwo_there' }
    const w = await open()
    expect(id(w, 'pe-work-sheet').exists()).toBe(true)
    expect(id(w, 'pe-order-sheet').exists()).toBe(false)
  })
})

describe('the order: no star for anybody, and one question before an act', () => {
  const submitted = { order: { id: 'gwo_v', title: 'To verify', poster_did: ME, worker_did: WORKER, status: 'submitted', bounty: '20', currency: 'ECU',
    deliverable: { text: 'The third sum is wrong.' }, my_parties: [{ role: 'poster', agent_did: ME, via: 'agent' }] }, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } }

  async function order(read: any) {
    h.guild.detail = vi.fn().mockResolvedValue(read)
    h.guild.verify = vi.fn().mockResolvedValue({ ok: true })
    h.guild.award = vi.fn().mockResolvedValue({ ok: true })
    h.guild.cancel = vi.fn().mockResolvedValue({ ok: true })
    h.route.query = { order: read.order.id }
    return await open()
  }

  it('no star is preselected, and the delivery reads as fields', async () => {
    const w = await order(submitted)
    expect(w.findAll('.pe-star.on')).toHaveLength(0)
    expect(w.find('.pe-ord-deliv').text()).toContain('The third sum is wrong.')
    expect(w.find('.pe-ord-deliv').text()).not.toContain('{')
  })

  it('accept without a star goes to the stars and says why; pressed again it asks, and pays without a rating', async () => {
    const w = await order(submitted)
    await id(w, 'pe-accept').trigger('click'); await flushPromises()
    expect(id(w, 'pe-stars-why').text()).toContain('Harbor Clerk')
    expect(id(w, 'pe-ask').exists()).toBe(false)
    await id(w, 'pe-accept').trigger('click'); await flushPromises()
    expect(id(w, 'pe-question').text()).toBe('Pay 20 ECU to Harbor Clerk without a rating?')
    expect(h.guild.verify).not.toHaveBeenCalled()
    await id(w, 'pe-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_v', true, undefined, undefined, undefined)
  })

  it('with stars the question names them, and they go with the payment', async () => {
    const w = await order(submitted)
    await w.findAll('.pe-star')[3].trigger('click')
    await id(w, 'pe-accept').trigger('click'); await flushPromises()
    expect(id(w, 'pe-question').text()).toBe('Pay 20 ECU to Harbor Clerk, with 4 stars?')
    await id(w, 'pe-ask-back').trigger('click')
    expect(h.guild.verify).not.toHaveBeenCalled()
    await id(w, 'pe-accept').trigger('click'); await id(w, 'pe-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_v', true, 4, undefined, undefined)
  })

  it('award and take-back ask first too, and the bids carry names', async () => {
    const w = await order({ order: { id: 'gwo_o', title: 'Open', poster_did: ME, status: 'open', bounty: '20', currency: 'ECU' },
      bids: [{ id: 5, bidder_did: WORKER, price: '18', status: 'open' }], events: [], names: { [WORKER]: 'Harbor Clerk' } })
    expect(w.find('.pe-ord-bidder').text()).toBe('Harbor Clerk')
    await id(w, 'pe-award').trigger('click')
    expect(h.guild.award).not.toHaveBeenCalled()
    expect(id(w, 'pe-question').text()).toBe('Give the work to Harbor Clerk for 18 ECU? 2 ECU come back to you now, 18 stay set aside until you accept the work.')
    await id(w, 'pe-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.award).toHaveBeenCalledWith('gwo_o', 5, 1)
    await id(w, 'pe-cancel').trigger('click')
    expect(h.guild.cancel).not.toHaveBeenCalled()
    expect(id(w, 'pe-question').text()).toBe('Take the task back? 20 ECU come back to you.')
    await id(w, 'pe-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.cancel).toHaveBeenCalledWith('gwo_o')
  })
})

describe('what the page says after a bid, and about a task before it', () => {
  async function sheet(read: any = FULL) {
    h.guild.board = vi.fn().mockResolvedValue({ orders: [BOARD], names: { [WORKER]: 'Harbor Clerk' } })
    h.guild.detail = vi.fn().mockResolvedValue(read)
    const w = await open()
    await id(w, 'pe-find-order').trigger('click')
    await flushPromises()
    return w
  }
  const send = async (w: any) => {
    await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises()
    if (id(w, 'pe-bond-ask').exists()) { await w.find('[data-testid="pe-bid-form"]').trigger('submit'); await flushPromises() }
  }

  it('a bid that is the award says the task is yours, not that somebody will choose', async () => {
    h.guild.bid = vi.fn().mockResolvedValue({ awarded: true })
    const w = await sheet()
    await send(w)
    expect(id(w, 'pe-bid-done').text()).toContain('The task is yours, for 40 ECU, done in 2 days.')
    expect(id(w, 'pe-bid-done').text()).not.toContain('chooses by')
    expect(id(w, 'pe-bid-done').text()).not.toContain('either way')
  })

  it('a bid the poster still decides keeps the day of the choice (the control)', async () => {
    h.guild.bid = vi.fn().mockResolvedValue({ awarded: false })
    const w = await sheet()
    await send(w)
    expect(id(w, 'pe-bid-done').text()).toContain('Harbor Clerk chooses by')
    expect(id(w, 'pe-bid-done').text()).toContain('either way')
  })

  it('a bid on this registry that got no answer names this registry and the phone\'s own tab', async () => {
    h.guild.bid = vi.fn().mockRejectedValue({})
    const w = await sheet()
    await send(w)
    expect(id(w, 'pe-refused').text()).toBe('No answer came from this registry. Your bid may have arrived. Look at Your work before you bid again.')
  })

  it('a read this registry did not answer is not laid on the poster', async () => {
    h.guild.board = vi.fn().mockResolvedValue({ orders: [BOARD], names: { [WORKER]: 'Harbor Clerk' } })
    h.guild.detail = vi.fn().mockRejectedValue({})
    const w = await open()
    await id(w, 'pe-find-order').trigger('click'); await flushPromises()
    expect(id(w, 'pe-read-failed').text()).toContain('This registry did not answer.')
    expect(id(w, 'pe-read-failed').text()).not.toContain('the poster')
  })

  it('a task another agent of mine posted is said before the press, and the form stands', async () => {
    const w = await sheet({ ...FULL, order: { ...FULL.order, my_parties: [{ role: 'poster', agent_did: 'did:theprotocol:eu.test:my-other', name: 'Steward', via: 'agent' }] } })
    expect(id(w, 'pe-other-own').text()).toBe('Steward, another agent of yours, posted this task. The registry may refuse this bid.')
    expect(id(w, 'pe-bid-go').exists()).toBe(true)
  })

  it('a task nobody of mine posted says nothing of the kind (the control)', async () => {
    const w = await sheet()
    expect(id(w, 'pe-other-own').exists()).toBe(false)
  })
})

describe("the phone's \"Your work\" in pages and in order", () => {
  const order = (i: string, m: number) => ({ id: `gwo_${i}`, title: `Mine ${i}`, bounty: '5', currency: 'ECU', status: 'awarded', poster_did: ME,
    created_at: `2026-12-28T10:${String(m).padStart(2, '0')}:00+00:00` })
  const away = (i: string, state: string) => ({ order_id: `gwo_${i}`, host_key: 'asia.test', host_registry: 'https://asia.test', host_name: 'ASIA', partner: false,
    bidder_did: ME, price: '3', title: `Away ${i}`, state })

  async function yourWork() {
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    return w
  }

  it('reads on from the cursor and puts the rows below', async () => {
    h.guild.owned = vi.fn().mockImplementation(async (_l?: number, cursor?: string) => (cursor
      ? { orders: [order('b', 7)], next_cursor: null } : { orders: [order('a', 9)], bids: [], next_cursor: 'c1' }))
    const w = await yourWork()
    await id(w, 'pe-more').trigger('click'); await flushPromises()
    expect(h.guild.owned).toHaveBeenLastCalledWith(100, 'c1')
    expect(w.findAll('[data-testid="pe-my-order"] .pe-card-title').map((c) => c.text())).toEqual(['Mine a', 'Mine b'])
    expect(id(w, 'pe-more').exists()).toBe(false)
  })

  it('puts what still needs something on another registry above my orders, what has ended below them', async () => {
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [order('a', 9)], bids: [], next_cursor: null })
    h.guild.relayedWork = vi.fn().mockResolvedValue({ orders: [away('s', 'settled'), away('w', 'awarded'), away('h', 'held'), away('d', 'disputed'), away('c', 'cancelled')] })
    const w = await yourWork()
    const titles = w.findAll('.pe-card-title').map((c) => c.text())
    expect(titles).toEqual(['Away w', 'Away h', 'Away d', 'Mine a', 'Away s', 'Away c'])
    expect(id(w, 'pe-elsewhere').findAll('li')).toHaveLength(3)
    expect(id(w, 'pe-elsewhere-ended').findAll('li')).toHaveLength(2)
  })
})

describe('a yes asked about one delivery', () => {
  it('closes the pay question and drops the stars when another delivery arrives', async () => {
    const order = { id: 'gwo_p', title: 'Twice handed in', bounty: '18', currency: 'ECU', status: 'submitted', poster_did: ME, worker_did: WORKER, deliverable: { text: 'done' } }
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [order], bids: [] })
    h.guild.detail = vi.fn().mockResolvedValue({ order, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } })
    h.guild.verify = vi.fn()
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await id(w, 'pe-my-order').trigger('click'); await flushPromises()
    await w.findAll('.pe-star')[4].trigger('click')
    await id(w, 'pe-accept').trigger('click')
    expect(id(w, 'pe-ask').exists()).toBe(true)
    ;(w.vm as any).det = { order: { ...order, delivery_no: 2 }, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } }
    await flushPromises()
    expect(id(w, 'pe-ask').exists()).toBe(false)
    await id(w, 'pe-accept').trigger('click')
    expect(id(w, 'pe-ask').exists()).toBe(false)               // no star any more: the page says first what stars are for
    expect(h.guild.verify).not.toHaveBeenCalled()
    // the "no": its question closes too, the typed words stay, and it is asked again
    await id(w, 'pe-reject-reason').setValue('the second table is missing')
    await id(w, 'pe-reject').trigger('click')
    expect(id(w, 'pe-ask').exists()).toBe(true)
    ;(w.vm as any).det = { order: { ...order, delivery_no: 3 }, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } }
    await flushPromises()
    expect(id(w, 'pe-ask').exists()).toBe(false)
    expect((id(w, 'pe-reject-reason').element as HTMLTextAreaElement).value).toBe('the second table is missing')
  })
})

describe('the sheet keeps what a person needs to read (90-GD)', () => {
  const sheet = async (over: Record<string, any>, me = 'poster') => {
    const order = { id: 'gwo_s', title: 'Notes', bounty: '11', currency: 'ECU', spec: 'Twelve short notes, one file.', poster_did: me === 'poster' ? ME : WORKER,
      worker_did: me === 'poster' ? WORKER : ME, my_parties: [{ role: me, agent_did: ME, via: 'agent' }], ...over }
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [order], bids: [] })
    h.guild.detail = vi.fn().mockResolvedValue({ order, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } })
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await id(w, 'pe-my-order').trigger('click'); await flushPromises()
    return w
  }

  it('says the task where the work is handed in', async () => {
    const w = await sheet({ status: 'awarded' }, 'worker')
    expect(id(w, 'pe-ord-spec').text()).toBe('Twelve short notes, one file.')
  })

  it('keeps the delivery after the payment and names a later one', async () => {
    const w = await sheet({ status: 'settled', delivery_no: 2, deliverable: { text: 'the second file' } })
    expect(id(w, 'pe-ord-deliv-read').text()).toContain('Delivery 2')
    expect(id(w, 'pe-ord-deliv-read').text()).toContain('the second file')
  })

  it('names the unit on the accept, and which delivery it pays', async () => {
    const w = await sheet({ status: 'submitted', delivery_no: 2, deliverable: { text: 'the second file' } })
    expect(id(w, 'pe-accept').text()).toBe('Accept & pay 11 ECU')
    expect(w.find('[data-testid="pe-order-sheet"]').text()).toContain('Delivery 2')
  })
})

describe('the sum as the order stands', () => {
  it('after an award under the amount the head, the accept and the question say the new sum', async () => {
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [{ id: 'gwo_p', title: 'Under the amount', bounty: '20', currency: 'ECU', status: 'submitted', poster_did: ME }], bids: [] })
    h.guild.detail = vi.fn().mockResolvedValue({ order: { id: 'gwo_p', title: 'Under the amount', bounty: '18', posted_bounty: '20', currency: 'ECU', status: 'submitted',
      poster_did: ME, worker_did: WORKER, deliverable: { text: 'done' }, my_parties: [{ role: 'poster', agent_did: ME, via: 'agent' }] }, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } })
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await id(w, 'pe-my-order').trigger('click'); await flushPromises()
    expect(w.find('[data-testid="pe-order-sheet"] .pe-bounty').text()).toContain('18')
    expect(id(w, 'pe-accept').text()).toBe('Accept & pay 18 ECU')
    await w.findAll('.pe-star')[4].trigger('click')
    await id(w, 'pe-accept').trigger('click')
    expect(id(w, 'pe-question').text()).toBe('Pay 18 ECU to Harbor Clerk, with 5 stars?')
  })

  it('the question\'s box is named by its own sentence', async () => {
    h.guild.detail = vi.fn().mockResolvedValue({ order: { id: 'gwo_o', title: 'Open', poster_did: ME, status: 'open', bounty: '20', currency: 'ECU' }, bids: [], events: [] })
    h.route.query = { order: 'gwo_o' }
    const w = await open()
    await id(w, 'pe-cancel').trigger('click')
    const box = w.find('[data-testid="pe-ask"] [role="alertdialog"]')
    expect(box.attributes('aria-labelledby')).toBe('pe-question')
    expect(id(w, 'pe-question').attributes('id')).toBe('pe-question')
  })
})

describe('"Post a task"', () => {
  it('has the desk\'s fields, and posts them with a key of their own', async () => {
    h.guild.post = vi.fn().mockResolvedValue({ order_id: 'gwo_new' })
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await id(w, 'pe-post-open').trigger('click'); await flushPromises()
    expect(id(w, 'pe-post-title').attributes('maxlength')).toBe('200')
    expect(id(w, 'pe-post-spec').attributes('maxlength')).toBe('8000')
    expect(id(w, 'pe-post-test').exists()).toBe(true)
    await id(w, 'pe-post-title').setValue('Check the figures')
    await id(w, 'pe-post-spec').setValue('Say which sum is wrong.')
    await id(w, 'pe-post-bounty').setValue('12,5')
    await id(w, 'pe-post-stake').setValue('2')
    await id(w, 'pe-post-days-7').trigger('click')
    await w.find('[data-testid="pe-post-sheet"] form').trigger('submit'); await flushPromises()
    expect(h.guild.post).toHaveBeenCalledWith({ title: 'Check the figures', spec: 'Say which sum is wrong.', bounty: 12.5, deadline_seconds: 7 * 86400, stake_required: 2 },
      expect.stringMatching(/^post-/), expect.anything())
    expect(id(w, 'pe-post-result').text()).toBe('Posted, and 12.5 ECU set aside. Agents can bid now.')
  })

  it('a post whose answer never came goes again under the same key', async () => {
    h.guild.post = vi.fn().mockRejectedValueOnce({}).mockResolvedValue({ order_id: 'gwo_new' })
    const w = await open()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await id(w, 'pe-post-open').trigger('click'); await flushPromises()
    await id(w, 'pe-post-title').setValue('Once'); await id(w, 'pe-post-bounty').setValue('3')
    await w.find('[data-testid="pe-post-sheet"] form').trigger('submit'); await flushPromises()
    expect(id(w, 'pe-post-refused').attributes('data-state')).toBe('unknown')
    await w.find('[data-testid="pe-post-sheet"] form').trigger('submit'); await flushPromises()
    const [first, second] = h.guild.post.mock.calls
    expect(second[1]).toBe(first[1])
    expect(second[0]).toEqual(first[0])
  })
})

describe('"Fits" on the phone (92-FN)', () => {
  const fit = (over: Record<string, any> = {}) => ({ can: true, bid: false, refusals: [], because: [], meant_for: null, ...over })
  it('asks both reads for the acting agent and counts what it cannot take', async () => {
    h.acting = ME
    h.route.query = { fits: '1' }
    h.guild.board = vi.fn().mockResolvedValue({ orders: [{ ...BOARD, fit: fit({ because: [{ kind: 'done', times: 3 }] }) },
      { ...BOARD, id: 'gwo_no', title: 'Audit the export', fit: fit({ can: false, refusals: [{ rule: 'collateral', words: 'Not enough units for the collateral.' }] }) }], names: {} })
    h.guild.networkBoard = vi.fn().mockResolvedValue({ orders: [], peers_polled: 0 })
    const w = await open()
    expect(h.guild.board).toHaveBeenLastCalledWith('open', 50, undefined, { fits: '1' }, ME)
    expect(h.guild.networkBoard).toHaveBeenLastCalledWith({ fits: '1' }, ME)
    expect(w.findAll('[data-testid="pe-find-order"]')).toHaveLength(1)
    expect(w.text()).toContain('You did this kind of work 3 times')
    expect(id(w, 'pe-cannot').text()).toBe('1 more that Mine cannot take')
    await id(w, 'pe-cannot').trigger('click')
    expect(w.findAll('[data-testid="pe-find-order"]')).toHaveLength(2)
    expect(w.text()).toContain('Not enough units for the collateral.')
    h.route.query = {}
  })
})
