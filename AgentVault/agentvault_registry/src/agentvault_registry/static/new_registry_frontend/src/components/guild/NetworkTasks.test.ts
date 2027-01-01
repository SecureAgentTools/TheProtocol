/**
 * 90-GW: "Network" as a page: the other registries' open tasks as a list with a pane that holds the whole task and your bid. A registry that did
 * not answer is named; a bid goes with the order's title (this registry's own record of it, V0688 88-TD); a refusal is said in the words of the
 * registry that said it, and "No bid was placed" only when that registry was never reached.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, board: null as any, order: null as any, rates: null as any, post: null as any,
  relayed: [] as any[], bond: null as any }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', fullPath: '/guild?view=network', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: (to: any) => { h.route.query = to.query } }), RouterLink: { template: '<a :data-to="JSON.stringify(to)"><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn(async (url: string) => {
      if (url === '/guild/network-board') return { data: h.board }
      if (url === '/guild/network-board/order') return { data: h.order }
      return { data: h.rates }
    }),
    post: (...a: any[]) => h.post(...a),
  },
}))
vi.mock('@/services/api/guild', () => ({ guildApi: { relayedWork: vi.fn(async () => ({ orders: h.relayed })) } }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: vi.fn(async () => h.bond) } }))

import NetworkTasks from './NetworkTasks.vue'
import { apiClient } from '@/services/api/client'
import { THEIR_ORDER } from '@/services/guild/otherNetwork.fixture'
import { hostKey } from '@/services/guild/relayedWork'

const ME = 'did:theprotocol:me'
const HOST = THEIR_ORDER.host_registry as string
const inDays = (n: number) => new Date(Date.now() + n * 86400_000).toISOString()
const row = (over: Record<string, any> = {}) => ({ ...THEIR_ORDER, deadline: inDays(3), bid_count: 2, min_reputation: 0, stake_required: 0, poster_name: 'Atlas', ...over })
const agent = () => ({ isAuthenticated: true, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' }, availableAgents: [{ did: ME, name: 'Me', reputation_score: 500 }] })
const answer = (status: number, data: any) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data } })

let mounted: any[] = []
async function page(query: Record<string, string> = {}) {
  h.route.query = { view: 'network', ...query }
  const w = mount(NetworkTasks, { global: { stubs: { Icon: true } } })
  mounted.push(w)
  await flushPromises()
  const get = (id: string) => w.get(`[data-testid="${id}"]`)
  const has = (id: string) => w.find(`[data-testid="${id}"]`).exists()
  return { w, get, has }
}
const opened = () => page({ order: THEIR_ORDER.id, at: HOST })
const place = async (w: any) => { await w.get('form').trigger('submit'); await flushPromises() }

beforeEach(() => {
  h.auth = agent()
  h.board = { orders: [row()], silent: [], total: 1, peers_polled: 1 }
  h.order = { order: { spec: 'Translate it well.', poster_name: 'Atlas', poster_paid: 4, fee_bps: 250, bid_count: 2 }, host_name: 'Partner Frame' }
  h.rates = { pairs: [{ a: THEIR_ORDER.currency, b: 'ECU', b_per_a: '0.7', a_per_b: '1.43' }] }
  h.post = vi.fn(async () => ({ data: { bid_id: 3 } }))
  h.relayed = []
  h.bond = { mode: 'off', bond: null }
})
afterEach(() => { mounted.forEach((w) => w.unmount()); mounted = [] })

describe('the list', () => {
  it('names each task\'s registry, says which are of another network, and names a registry that did not answer', async () => {
    h.board = { orders: [row(), row({ id: 'gwo_sister', host_name: 'Sister', host_root: undefined, host_registry: 'https://sister.example', currency: 'ECU' })],
      silent: [{ host: 'https://south.example', name: 'South Registry', asked_at: new Date().toISOString() }] }
    const { w, get } = await page()
    const where = w.findAll('.gn-where').map((e) => e.text())
    expect(where).toContain('Partner Frameanother network')
    expect(where).toContain('Sister')
    expect(get('gn-silent-South Registry').text()).toContain('South Registry did not answer at')
    expect(get('gn-silent-South Registry').text()).toContain('Its orders are missing here.')
  })

  it('puts a task meant for you and a task you bid on above the open ones', async () => {
    h.board = { orders: [row(), row({ id: 'gwo_meant', intended_worker_did: ME }), row({ id: 'gwo_bid' })] }
    h.relayed = [{ order_id: 'gwo_bid', bidder_did: ME, host_key: hostKey(HOST), price: '4' }]
    const { w } = await page()
    expect(w.findAll('[data-testid^="gn-group-"]').map((s) => s.attributes('data-testid'))).toEqual(['gn-group-meant', 'gn-group-bid', 'gn-group-open'])
  })
})

describe('one task and your bid', () => {
  it('holds the whole task and what is paid at home', async () => {
    const { get } = await opened()
    expect(get('gn-spec').text()).toBe('Translate it well.')
    expect(get('gn-poster').text()).toBe('Atlas, 4 tasks paid')
    expect(get('gn-pays').text()).toContain(`Pays ${THEIR_ORDER.bounty} ${THEIR_ORDER.currency}. You are paid at home in ECU`)
    // 90-GD: a host that sends no quote: today's public rate, the Guild's share and the usual 0.5 % of an exchange, all named
    expect(get('gn-pays').text()).toContain('Today that is about 13.582 ECU: 20 BCU less 2.5 % for the Guild there, exchanged, less 0.5 % for the exchange.')
  })

  it('counts with the host\'s own quote where it sends one (90-GD): 6 comes to 5.749, as the payment did', async () => {
    h.board = { orders: [row({ bounty: '6' })] }
    h.order = { order: { spec: 'Translate it well.', fee_bps: 250, exchange: { currency: 'ECU', rate: '0.987727', fee_pct: '0.5', delivery_pct: '0' } },
      host_name: 'Partner Frame' }
    const { get } = await opened()
    expect(get('gn-pays').text()).toContain('Today that is about 5.749 ECU: 6 BCU less 2.5 % for the Guild there, exchanged, less 0.5 % for the exchange.')
    expect(get('gn-pays').text()).not.toContain('to the way to your registry')
    h.order = { order: { spec: 'Translate it well.', fee_bps: 250, exchange: { currency: 'ECU', rate: '0.987727', fee_pct: '0.5', delivery_pct: '0.5' } },
      host_name: 'Partner Frame' }
    const leaf = await opened()
    expect(leaf.get('gn-pays').text()).toContain('Today that is about 5.721 ECU')
    expect(leaf.get('gn-pays').text()).toContain('A further 0.5 % goes to the way to your registry.')
  })

  it('a small price keeps two digits that count, and never reads "about 0"', async () => {
    h.board = { orders: [row({ bounty: '0.02' })] }
    const { get } = await opened()
    expect(get('gn-pays').text()).toContain('Today that is about 0.0136 ECU:')
  })

  it('a row carries the due day under its bids, for the width that has no due column', async () => {
    const { get } = await opened()
    expect(get(`gn-row-${THEIR_ORDER.id}`).get('.gn-due-s').text()).toMatch(/^Due \S+/)
  })

  it('says both shares of a price paid in this unit, and leaves the Guild\'s out where the other registry does not say it', async () => {
    h.board = { orders: [row({ currency: 'ECU', bounty: '40' })] }
    const { get } = await opened()
    expect(get('gn-pays').text()).toBe('You get 38.805 ECU at home: 40 less 2.5 % for the Guild there and 0.5 % for the way between the registries.')
    h.order = { order: { spec: 'Translate it well.' }, host_name: 'Partner Frame' }
    const older = await opened()
    expect(older.get('gn-pays').text()).toBe('You get 39.8 ECU at home: 40 less 0.5 % for the way between the registries, and the share of the Guild there.')
  })

  it('counts with the price typed only where the other registry says that it pays the price of a bid', async () => {
    h.board = { orders: [row({ currency: 'ECU', bounty: '40' })] }
    h.order = { order: { spec: 'Translate it well.', fee_bps: 250, pays_the_bid: true }, host_name: 'Partner Frame' }
    const newer = await opened()
    await newer.get('gn-price').setValue('30')
    expect(newer.get('gn-pays').text()).toBe('You get 29.10375 ECU at home: 30 less 2.5 % for the Guild there and 0.5 % for the way between the registries.')
    h.order = { order: { spec: 'Translate it well.', fee_bps: 250 }, host_name: 'Partner Frame' }
    const older = await opened()
    await older.get('gn-price').setValue('30')
    expect(older.get('gn-pays').text()).toBe('You get 38.805 ECU at home: 40 less 2.5 % for the Guild there and 0.5 % for the way between the registries. '
      + 'This is counted from the task\'s amount: Partner Frame does not say that it pays the price of a bid.')
  })

  it('tells the named agent before the press that the bid is the award, and nobody else', async () => {
    const told = (more: Record<string, any>) => ({ order: { spec: 'Translate it well.', ...more }, host_name: 'Partner Frame' })
    h.order = told({ award_to_intended: true, intended_worker_did: ME })
    expect((await opened()).get('gn-named-award').text()).toBe('This task names Me: your bid is the award, and the work is yours at once.')
    for (const other of [{ award_to_intended: true, intended_worker_did: 'did:theprotocol:someone' }, { award_to_intended: false, intended_worker_did: ME },
      { intended_worker_did: ME }]) {
      h.order = told(other)
      expect((await opened()).has('gn-named-award')).toBe(false)
    }
  })

  it('a registry that sends no text is said, not shown as a task without one', async () => {
    h.order = { order: {}, host_name: 'Partner Frame' }
    const { get, has } = await opened()
    expect(has('gn-spec')).toBe(false)
    expect(get('gn-no-text').text()).toContain('Partner Frame did not send the text of this task.')
  })

  it('a bid goes with the order\'s title', async () => {
    const { w, get } = await opened()
    await get('gn-price').setValue(String(THEIR_ORDER.bounty - 1))
    await place(w)
    expect(h.post).toHaveBeenCalledTimes(1)
    const [url, body] = h.post.mock.calls[0]
    expect(url).toBe('/guild/cross-registry/proxy')
    expect(body).toMatchObject({ action: 'bid', order_id: THEIR_ORDER.id, target_registry_url: HOST, order_title: THEIR_ORDER.title, price: THEIR_ORDER.bounty - 1 })
    expect(get('gn-done').text()).toContain('You bid 19 BCU, done in 2 days.')
  })

  it('a price over what the task pays sends nothing', async () => {
    const { w, get, has } = await opened()
    await get('gn-price').setValue(String(THEIR_ORDER.bounty + 1))
    await place(w)
    expect(h.post).not.toHaveBeenCalled()
    expect(has('gn-price-bad')).toBe(true)
  })

  it('a bond is asked before it is locked', async () => {
    h.board = { orders: [row({ stake_required: 5 })] }
    const { w, get, has } = await opened()
    await place(w)
    expect(h.post).not.toHaveBeenCalled()
    expect(get('gn-bond-ask').text()).toContain('A bid locks 5 ECU of yours at home.')
    await place(w)
    expect(h.post).toHaveBeenCalledTimes(1)
    expect(has('gn-bond-ask')).toBe(false)
  })

  it.each([
    ['never reached', 503, { detail: 'peer unreachable', no_answer_from: { name: 'Partner Frame', may_have_it: false } }, 'silent', 'Partner Frame did not answer. No bid was placed.'],
    ['no answer after it left', 503, { detail: 'peer unreachable', no_answer_from: { name: 'Partner Frame', may_have_it: true } }, 'unknown', 'Your bid may have arrived.'],
    ['the server gave no answer', 502, { detail: 'bad gateway' }, 'unknown', 'Your bid may have arrived.'],
    ['taken', 409, { detail: 'Order is awarded' }, 'taken', 'Somebody else got this task while you were writing.'],
    ['a bid stands', 409, { detail: 'You already have a live bid on this task' }, 'stands', 'You have a bid on this task already.'],
    ['its own words', 403, { detail: 'This registry takes no bid from yours.', refused_by: { name: 'Partner Frame' } }, 'words', 'Partner Frame says: This registry takes no bid from yours.'],
  ])('a refusal: %s', async (_name, status, data, state, words) => {
    h.post = vi.fn(async () => { throw answer(status, data) })
    const { w, get } = await opened()
    await place(w)
    expect(get('gn-refused').attributes('data-state')).toBe(state)
    expect(get('gn-refused').text()).toContain(words)
  })

  it.each([
    ['signIn', () => { h.auth = { isAuthenticated: false, activeAgent: null, availableAgents: [] } }, 'Sign in to bid.'],
    ['reputation', () => { h.board = { orders: [row({ min_reputation: 800 })] } }, 'This task asks for a reputation of 800. Me has 500, so it cannot bid.'],
    ['bond', () => { h.bond = { mode: 'enforce', bond: { is_bonded: false, required_amount: '250', currency: 'ECU' } } }, 'Me locks its reputation bond first, 250 ECU.'],
  ])('says before the form why there is none: %s', async (why, set, words) => {
    set()
    const { get, has } = await opened()
    expect(get('gn-cannot').attributes('data-why')).toBe(why)
    expect(get('gn-cannot').text()).toContain(words)
    expect(has('gn-place')).toBe(false)
  })
})

describe('a registry that misses one read', () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] }) })
  afterEach(() => { vi.useRealTimers() })
  const nextRead = async (board: any) => { h.board = board; vi.advanceTimersByTime(60_000); await flushPromises() }
  const quiet = { host: HOST, name: 'Partner Frame', asked_at: new Date().toISOString() }

  it('keeps the open task and what was typed, and says "no longer open" only when its registry answered', async () => {
    const { get, has } = await opened()
    await get('gn-price').setValue('1')
    await get('gn-pitch').setValue('I did the last one.')
    await nextRead({ orders: [], silent: [quiet], total: 0, peers_polled: 1 })
    expect(has('gn-gone')).toBe(false)
    expect((get('gn-price').element as HTMLInputElement).value).toBe('1')
    expect((get('gn-pitch').element as HTMLTextAreaElement).value).toBe('I did the last one.')
    await nextRead({ orders: [row()], silent: [], total: 1, peers_polled: 1 })          // back: the same task, the same words
    expect((get('gn-price').element as HTMLInputElement).value).toBe('1')
    await nextRead({ orders: [], silent: [], total: 0, peers_polled: 1 })               // it answered, without the task
    expect(get('gn-gone').text()).toBe('This task is no longer open.')
    expect(has('gn-price')).toBe(false)
    await nextRead({ orders: [row()], silent: [], total: 1, peers_polled: 1 })          // open after all: the address never changed
    expect((get('gn-price').element as HTMLInputElement).value).toBe('1')
    expect((get('gn-pitch').element as HTMLTextAreaElement).value).toBe('I did the last one.')
  })

  it('does not call a task closed that it never saw, from a registry that is quiet', async () => {
    h.board = { orders: [], silent: [quiet], total: 0, peers_polled: 1 }
    const { get, has } = await opened()
    expect(has('gn-gone')).toBe(false)
    expect(get('gn-quiet').text()).toBe('Partner Frame did not answer.')
    await nextRead({ orders: [row()], silent: [], total: 1, peers_polled: 1 })
    expect(get('gn-price').element).toBeTruthy()
    expect((get('gn-price').element as HTMLInputElement).value).toBe(String(THEIR_ORDER.bounty))
  })

  it('sets the bid up again when the address names another task', async () => {
    h.board = { orders: [row(), row({ id: 'gwo_other', bounty: '7', title: 'Another' })], silent: [], total: 2, peers_polled: 1 }
    const { get } = await opened()
    await get('gn-price').setValue('1')
    h.route.query = { view: 'network', order: 'gwo_other', at: HOST }
    await flushPromises()
    expect((get('gn-price').element as HTMLInputElement).value).toBe('7')
  })
})

describe('"Fits" on the network page (92-FN)', () => {
  const fit = (over: Record<string, any> = {}) => ({ can: true, bid: false, refusals: [], because: [], meant_for: null, ...over })
  it('asks for the acting agent, says what the other registry decides, and counts what the agent cannot take', async () => {
    h.board = { orders: [row({ id: 'gwo_yes', fit: fit({ because: [{ kind: 'card', words: ['kites'] }] }) }),
      row({ id: 'gwo_no', fit: fit({ can: false, refusals: [{ rule: 'bond', words: 'Bidding needs a posted reputation bond.' }] }) })], silent: [] }
    const { w, get, has } = await page({ fits: '1' })
    expect(vi.mocked(apiClient.get)).toHaveBeenCalledWith('/guild/network-board', expect.objectContaining({ params: { fits: ME } }))
    expect(w.text()).toContain('Your card says: kites')
    expect(w.text()).toContain('The other registry decides about the rest.')
    expect(has('gn-row-gwo_no')).toBe(false)
    expect(get('gn-cannot-toggle').text()).toBe('1 more that Me cannot take')
    await get('gn-cannot-toggle').trigger('click')
    expect(has('gn-row-gwo_no')).toBe(true)
    expect(w.text()).toContain('Bidding needs a posted reputation bond.')
  })
  it('asks nothing of anybody until "Fits" is pressed', async () => {
    h.board = { orders: [row({ id: 'gwo_yes' })], silent: [] }
    vi.mocked(apiClient.get).mockClear()
    const { has } = await page()
    expect(has('gn-row-gwo_yes')).toBe(true)
    expect(has('gn-cannot-toggle')).toBe(false)
    for (const [url, opts] of vi.mocked(apiClient.get).mock.calls) if (url === '/guild/network-board') expect(opts).not.toHaveProperty('params')
  })
})
