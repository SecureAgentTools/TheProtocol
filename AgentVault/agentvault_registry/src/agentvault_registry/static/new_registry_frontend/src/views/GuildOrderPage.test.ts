/**
 * V0669 T14 (order gwo_4edace53; design section 12): the desktop page of ONE Guild order, /guild/orders/:id. RED before: no such page, no route.
 * Per state (open, awarded, submitted, settled, disputed): the order and its spec, the bids, the hand-in, the verification, escrow and settlement, its room, its history;
 * the doors are the ones services/guildActions offers (the one brain the board and the phone use).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild/orders/gwo_1', query: {} as Record<string, string>, params: { id: 'gwo_1' } as Record<string, string> })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a :data-to="JSON.stringify(to)"><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
// the agreed test's read is another file's subject: left unmocked it asked whatever listens on port 3000, and its late answer could end the run red
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { read: vi.fn(async () => ({ served: false, read: null })) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))

import GuildOrderPage from './GuildOrderPage.vue'


const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:worker'
const base = { id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '10', currency: 'ECU', poster_did: POSTER, created_at: '2026-11-20T09:00:00Z', required_skills: ['python'] }
const ev = (seq: number, t: string) => ({ seq, event_type: t, actor_did: POSTER, created_at: '2026-11-20T10:00:00Z', payload: {} })
const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true } } }

async function page(read: any, me: string | null) {
  h.guild.detail = vi.fn(async () => read)
  h.auth = { token: me ? 'tok' : null, isAuthenticated: !!me, user: me ? { id: 6 } : null, isAdmin: false, agentToken: me ? 'agent-tok' : null, activeAgent: me ? { did: me, name: 'Me' } : null }
  const w = mount(GuildOrderPage, opts)
  await flushPromises()
  return w
}

describe('the order page by state', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it('OPEN, as the poster: the order, its spec, the bids with Award, escrow held, cancel, no hand-in yet', async () => {
    const w = await page({ order: { ...base, status: 'open' }, bids: [{ id: 7, bidder_did: WORKER, price: '4', status: 'open', created_at: '2026-11-20T09:30:00Z' }], events: [ev(1, 'posted')], names: {} }, POSTER)
    expect(h.guild.detail).toHaveBeenCalledWith('gwo_1')
    expect(w.get('[data-testid="gop-title"]').text()).toContain('Ship it')
    expect(w.get('[data-testid="gop-spec"]').text()).toContain('what done is')
    expect(w.get('[data-testid="gop-bids"]').text()).toContain('4')
    expect(w.find('[data-testid="bss-choose-7"]').exists()).toBe(true)
    expect(w.get('[data-testid="gop-money"]').attributes('data-outcome')).toBe('held')
    expect(w.find('[data-testid="gop-cancel"]').exists()).toBe(true)
    expect(w.get('[data-testid="gop-handin"]').attributes('data-state')).toBe('none')
  })

  it('OPEN, as an outsider with no agent: the order and the bids are read, no door is offered', async () => {
    const w = await page({ order: { ...base, status: 'open' }, bids: [{ id: 7, bidder_did: WORKER, price: '4', status: 'open', created_at: '' }], events: [], names: {} }, null)
    expect(w.find('[data-testid="gop-bids"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-award-7"]').exists()).toBe(false)
    expect(w.find('[data-testid="bss-choose-7"]').exists()).toBe(false)
    expect(w.find('[data-testid="gop-cancel"]').exists()).toBe(false)
  })

  it('AWARDED, as the worker: the awarded bid and the hand-in form', async () => {
    const w = await page({ order: { ...base, status: 'awarded', worker_did: WORKER }, bids: [{ id: 7, bidder_did: WORKER, price: '4', status: 'awarded', created_at: '' }], events: [ev(1, 'posted'), ev(2, 'awarded')], names: {} }, WORKER)
    expect(w.get('[data-testid="gop-awarded-bid"]').text()).toContain('4')
    expect(w.find('[data-testid="gop-submit-text"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-award-7"]').exists()).toBe(false)
    expect(w.find('[data-testid="bss-choose-7"]').exists()).toBe(false)
  })

  it('SUBMITTED, as the poster: the hand-in and the verification doors', async () => {
    const w = await page({ order: { ...base, status: 'submitted', worker_did: WORKER, deliverable: { text: 'done' } }, bids: [], events: [ev(1, 'posted'), ev(3, 'submitted')], names: {} }, POSTER)
    expect(w.get('[data-testid="gop-handin"]').attributes('data-state')).toBe('present')
    expect(w.get('[data-testid="gop-verification"]').attributes('data-state')).toBe('waiting')
    expect(w.find('[data-testid="gop-accept"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-reject"]').exists()).toBe(true)
  })

  it('SETTLED: paid, the fee and the settlement time, no door', async () => {
    const w = await page({ order: { ...base, status: 'settled', worker_did: WORKER, fee_charged: '0.25', settled_at: '2026-11-20T12:00:00Z', deliverable: { text: 'done' } }, bids: [], events: [ev(1, 'posted'), ev(5, 'settled')], names: {} }, POSTER)
    expect(w.get('[data-testid="gop-money"]').attributes('data-outcome')).toBe('paid')
    expect(w.get('[data-testid="gop-money"]').text()).toContain('0.25')
    expect(w.get('[data-testid="gop-verification"]').attributes('data-state')).toBe('accepted')
    expect(w.find('[data-testid="gop-accept"]').exists()).toBe(false)
  })

  it('DISPUTED: the bounty is held pending a ruling', async () => {
    const w = await page({ order: { ...base, status: 'disputed', worker_did: WORKER, deliverable: { text: 'x' } }, bids: [], events: [ev(4, 'disputed')], names: {} }, POSTER)
    expect(w.get('[data-testid="gop-verification"]').attributes('data-state')).toBe('disputed')
    expect(w.get('[data-testid="gop-money"]').attributes('data-outcome')).toBe('held')
    expect(w.get('[data-testid="gop-money"]').text().toLowerCase()).toContain('dispute')
  })

  it('shows the room the order shows in, as a link into OurChat, and the history in order', async () => {
    const w = await page({ order: { ...base, status: 'open', announce_conversation_id: 'room-1' }, bids: [], events: [ev(2, 'awarded'), ev(1, 'posted')], names: { [POSTER]: 'Ingrid' } }, POSTER)
    const room = w.get('[data-testid="gop-room"] a')
    expect(room.attributes('data-to')).toContain('room-1')
    const hist = w.findAll('[data-testid="gop-event"]').map((e) => e.attributes('data-seq'))
    expect(hist).toEqual(['1', '2'])
    expect(w.get('[data-testid="gop-history"]').text()).toContain('Ingrid')
  })

  it('an order that cannot be read says so and offers to read again; a missing order says not found', async () => {
    h.guild.detail = vi.fn(async () => { throw Object.assign(new Error('boom'), { response: { status: 502 } }) })
    h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: null, activeAgent: null }
    let w = mount(GuildOrderPage, opts)
    await flushPromises()
    expect(w.find('[data-testid="gop-failed"]').exists()).toBe(true)
    h.guild.detail = vi.fn(async () => { throw Object.assign(new Error('nf'), { response: { status: 404 } }) })
    w = mount(GuildOrderPage, opts)
    await flushPromises()
    expect(w.find('[data-testid="gop-notfound"]').exists()).toBe(true)
  })

  it('the doors act through the guild API and read the order again', async () => {
    const w = await page({ order: { ...base, status: 'open' }, bids: [{ id: 7, bidder_did: WORKER, price: '4', status: 'open', created_at: '' }], events: [], names: {} }, POSTER)
    h.guild.award = vi.fn(async () => ({}))
    await w.get('[data-testid="bss-choose-7"]').trigger('click')
    await w.get('[data-testid="bss-give"]').trigger('click')
    await flushPromises()
    expect(h.guild.award).toHaveBeenCalledWith('gwo_1', 7, 1)
    expect(h.guild.detail.mock.calls.length).toBeGreaterThanOrEqual(2)
  })
})

// ── session-code's review of T14 (REVIEWS_2026-11-20_BATCH_B.md, findings 1 to 6) ────────────────────────────────────────────

const settledEv = (seq: number, payload: any) => ({ seq, event_type: 'settled', actor_did: POSTER, created_at: '2026-11-20T12:00:00Z', payload })

describe('what a settled order says it was settled by (finding 1)', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it('settled by a RULING: the ruling decided it, the split is shown, and the poster did not "accept the work" (RED before)', async () => {
    const w = await page({ order: { ...base, status: 'settled', worker_did: WORKER, settled_at: '2026-11-20T12:00:00Z', deliverable: { text: 'x' } }, bids: [],
      events: [ev(1, 'posted'), ev(4, 'disputed'), settledEv(5, { resolution: 'split', worker: '6', poster: '4', stake: null, note: 'half' })], names: {} }, POSTER)
    expect(w.get('[data-testid="gop-verification"]').attributes('data-state')).toBe('ruled')
    expect(w.get('[data-testid="gop-verification"]').text()).not.toContain('The poster accepted the work')
    const money = w.get('[data-testid="gop-money"]')
    expect(money.attributes('data-outcome')).toBe('ruled')
    expect(money.text()).toContain('6')
    expect(money.text()).toContain('4')
    expect(money.text()).not.toContain('Paid to the worker')
  })

  it('settled by an ACCEPTANCE (the control): the poster accepted, the worker was paid', async () => {
    const w = await page({ order: { ...base, status: 'settled', worker_did: WORKER, fee_charged: '0.25', settled_at: '2026-11-20T12:00:00Z' }, bids: [],
      events: [ev(1, 'posted'), settledEv(5, { stars: 5, payout: '9.75' })], names: {} }, POSTER)
    expect(w.get('[data-testid="gop-verification"]').attributes('data-state')).toBe('accepted')
    expect(w.get('[data-testid="gop-money"]').text()).toContain('Paid to the worker')
  })

  it("a FIRM order pays the organization's treasury, not the worker (RED before)", async () => {
    const w = await page({ order: { ...base, status: 'settled', worker_did: WORKER, payee_org_id: 'org-1', fee_charged: '0.25', settled_at: '2026-11-20T12:00:00Z' }, bids: [],
      events: [ev(1, 'posted'), settledEv(5, { stars: 5 })], names: {} }, POSTER)
    const text = w.get('[data-testid="gop-money"]').text()
    expect(text).toContain("organization's treasury")
    expect(text).not.toContain('Paid to the worker')
  })
})

describe('Reject asks why first, and the poster chooses the stars (finding 2)', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })
  const submitted = { order: { ...base, status: 'submitted', worker_did: WORKER, deliverable: { text: 'done' }, delivery_no: 2 }, bids: [], events: [ev(1, 'posted'), ev(3, 'submitted')], names: {} }

  it('one click on Reject files NOTHING (RED before: it filed a dispute with an empty reason and five stars)', async () => {
    const w = await page(submitted, POSTER)
    await w.get('[data-testid="gop-reject"]').trigger('click')
    expect(h.guild.verify).toBeUndefined()
    expect(w.find('[data-testid="gop-reject-reason"]').exists()).toBe(true)
  })

  it('sending is disabled until there is a reason, then files the dispute with that reason and the chosen stars', async () => {
    const w = await page(submitted, POSTER)
    await w.get('[data-testid="gop-reject"]').trigger('click')
    expect(w.get('[data-testid="gop-reject-send"]').attributes('disabled')).toBeDefined()
    await w.get('[data-testid="gop-reject-text"]').setValue('  The tests are missing  ')
    await w.get('[data-testid="gop-star-2"]').trigger('click')
    expect(w.get('[data-testid="gop-reject-send"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-testid="gop-reject-send"]').trigger('click')
    await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', false, 2, 'The tests are missing', 2)
  })

  it('Back closes the reason and files nothing; accepting uses the chosen stars too', async () => {
    const w = await page(submitted, POSTER)
    await w.get('[data-testid="gop-reject"]').trigger('click')
    await w.get('[data-testid="gop-reject-back"]').trigger('click')
    expect(w.find('[data-testid="gop-reject-reason"]').exists()).toBe(false)
    expect(h.guild.verify).toBeUndefined()
    await w.get('[data-testid="gop-star-4"]').trigger('click')
    await w.get('[data-testid="gop-accept"]').trigger('click')
    expect(w.get('[data-testid="gop-question"]').text()).toContain('with 4 stars?')
    expect(h.guild.verify).toBeUndefined()
    await w.get('[data-testid="gop-ask-yes"]').trigger('click')
    await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', true, 4, undefined, 2)
  })
})

describe('90-GD: no star set for anybody, and one question before an act', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })
  const submitted = { order: { ...base, status: 'submitted', worker_did: WORKER, deliverable: { text: 'done' } }, bids: [], events: [ev(1, 'posted'), ev(3, 'submitted')], names: { [WORKER]: 'Harbor Clerk' } }

  it('no star is preselected; an accept without one says what stars are for, then asks and pays unrated', async () => {
    const w = await page(submitted, POSTER)
    expect(w.findAll('.acp-star.on')).toHaveLength(0)
    await w.get('[data-testid="gop-accept"]').trigger('click')
    expect(w.get('[data-testid="gop-stars-why"]').text()).toContain('Harbor Clerk')
    expect(w.find('[data-testid="gop-ask"]').exists()).toBe(false)
    await w.get('[data-testid="gop-accept"]').trigger('click')
    expect(w.get('[data-testid="gop-question"]').text()).toBe('Pay 10 ECU to Harbor Clerk without a rating?')
    await w.get('[data-testid="gop-ask-back"]').trigger('click')
    expect(h.guild.verify).toBeUndefined()
    await w.get('[data-testid="gop-accept"]').trigger('click')
    await w.get('[data-testid="gop-ask-yes"]').trigger('click')
    await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', true, undefined, undefined, undefined)
  })

  it('taking the task back asks first', async () => {
    const w = await page({ order: { ...base, status: 'open' }, bids: [], events: [ev(1, 'posted')], names: {} }, POSTER)
    await w.get('[data-testid="gop-cancel"]').trigger('click')
    expect(h.guild.cancel).toBeUndefined()
    expect(w.get('[data-testid="gop-question"]').text()).toBe('Take the task back? 10 ECU come back to you.')
    await w.get('[data-testid="gop-ask-yes"]').trigger('click')
    await flushPromises()
    expect(h.guild.cancel).toHaveBeenCalledWith('gwo_1')
  })
})

describe('the bond and a bid the order cannot take (finding 3)', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })
  const open = { order: { ...base, status: 'open', stake_required: '2' }, bids: [], events: [ev(1, 'posted')], names: {} }

  it('the bond a bid locks is shown (RED before: stake_required was never read)', async () => {
    const w = await page(open, WORKER)
    expect(w.get('[data-testid="gop-bond"]').text()).toContain('2')
  })

  it('no bond line on an order that asks for none (the control)', async () => {
    const w = await page({ ...open, order: { ...open.order, stake_required: '0' } }, WORKER)
    expect(w.find('[data-testid="gop-bond"]').exists()).toBe(false)
  })

  it('a price over the bounty, zero or not a number is said and cannot be sent', async () => {
    const w = await page(open, WORKER)
    for (const bad of ['11', '0', '1e309']) {
      await w.get('[data-testid="gop-bid-price"]').setValue(bad)
      expect(w.get('[data-testid="gop-bid-problem"]').text().length, bad).toBeGreaterThan(5)
      expect(w.get('[data-testid="gop-bid"]').attributes('disabled'), bad).toBeDefined()
    }
    await w.get('[data-testid="gop-bid-price"]').setValue('4')
    expect(w.find('[data-testid="gop-bid-problem"]').exists()).toBe(false)
    expect(w.get('[data-testid="gop-bid"]').attributes('disabled')).toBeUndefined()
  })
})

describe('who the reader is on the order (finding 6 and the signed-out nit)', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })

  it("the owner of the poster's agent is told which agent may act, not that they are neither party (RED before)", async () => {
    const OTHER = 'did:theprotocol:eu.theprotocol.cloud:other'
    const w = await page({ order: { ...base, status: 'open', my_parties: [{ agent_did: POSTER, name: 'Release steward', role: 'poster', via: 'agent' }] }, bids: [], events: [], names: {} }, OTHER)
    const line = w.get('[data-testid="gop-role"]').text()
    expect(line).toContain('Release steward')
    expect(line).not.toContain('neither the poster nor the worker')
  })

  it('a signed-out visitor is told to sign in, once', async () => {
    const w = await page({ order: { ...base, status: 'open' }, bids: [], events: [], names: {} }, null)
    const line = w.get('[data-testid="gop-role"]').text().toLowerCase()
    expect(line).toContain('sign in')
    expect(line).not.toContain('acting agent')
  })
})


describe('the bid form beside an open bid of mine (91-BD)', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })
  const read = (bidder: string) => ({ order: { ...base, status: 'open' }, bids: [{ id: 7, bidder_did: bidder, price: '4', status: 'open', version: 1, created_at: '' }], events: [], names: {} })

  it('with my own bid open its block stands and no second bid is offered', async () => {
    const w = await page(read(WORKER), WORKER)
    expect(w.find('[data-testid="gop-mybid"]').exists()).toBe(true)
    expect(w.find('[data-testid="gop-bid-form"]').exists()).toBe(false)
  })

  it('with my own bid open the line under the sections says so, not that I am no party', async () => {
    const w = await page(read(WORKER), WORKER)
    expect(w.get('[data-testid="gop-role"]').text()).toBe('Your bid stands on this task.')
    expect(w.text()).not.toContain('neither the poster nor the worker')
  })

  it("beside another agent's bid the form stands (the control)", async () => {
    const w = await page(read('did:theprotocol:eu.theprotocol.cloud:other'), WORKER)
    expect(w.find('[data-testid="gop-mybid"]').exists()).toBe(false)
    expect(w.find('[data-testid="gop-bid-form"]').exists()).toBe(true)
  })
})


// ── 83-GV (the sandbox pass of the page) ──────────────────────────────────────────────────────────────────────────────────────

describe('the line under the sections adds to the line at the top, or is not there', () => {
  beforeEach(() => { h.guild = {}; h.route.params = { id: 'gwo_1' } })
  const read = (status: string, extra: Record<string, unknown> = {}) =>
    ({ order: { ...base, status, worker_did: WORKER, deliverable: { text: 'x' }, ...extra }, bids: [], events: [ev(1, 'posted')], names: {} })
  const OTHER = 'did:theprotocol:eu.theprotocol.cloud:someone-else'

  it('a signed-out visitor is told to sign in, and is not told to pick an agent they cannot have (RED before)', async () => {
    const w = await page(read('submitted'), null)
    expect(w.get('[data-testid="gop-role"]').text()).toContain('Sign in')
    expect(w.find('[data-testid="gop-gate"]').exists()).toBe(false)
    expect(w.text()).not.toContain('Pick an acting agent')
  })

  it('an observer reads that they are neither party once, not twice (RED before)', async () => {
    const w = await page(read('disputed'), OTHER)
    expect(w.find('[data-testid="gop-gate"]').exists()).toBe(false)
    expect(w.text().match(/neither the poster nor the worker/g)?.length).toBe(1)
  })

  it('signed in with no acting agent: the top line alone asks for one (RED before)', async () => {
    h.guild.detail = vi.fn(async () => read('submitted'))
    h.auth = { token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: null, activeAgent: null }
    const w = mount(GuildOrderPage, opts)
    await flushPromises()
    expect(w.find('[data-testid="gop-gate"]').exists()).toBe(false)
    expect(w.text().match(/Pick an acting agent/g)?.length).toBe(1)
  })

  it("an owner of a party agent, acting as another one: the top line names the agent, and nothing says they are no party (RED before)", async () => {
    const w = await page(read('submitted', { my_parties: [{ role: 'poster', via: 'agent', agent_did: POSTER, name: 'My poster' }] }), OTHER)
    expect(w.get('[data-testid="gop-role"]').text()).toContain('My poster')
    expect(w.find('[data-testid="gop-gate"]').exists()).toBe(false)
  })

  it('the control: a party still reads what the order waits for', async () => {
    const poster = await page(read('awarded'), POSTER)
    expect(poster.get('[data-testid="gop-gate"]').text()).toContain('waiting on the worker to deliver')
    h.guild = {}
    const worker = await page(read('submitted'), WORKER)
    expect(worker.get('[data-testid="gop-gate"]').text()).toContain('waiting on the poster to verify')
  })
})
