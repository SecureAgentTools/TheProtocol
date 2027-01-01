/**
 * 91-IN: the one list. It never says "nothing waits" over something it could not read, a tap takes the right side first
 * and opens nothing when that cannot be done, and the delivery's link is the only thing that leaves the console.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import type { WaitingRow } from '@/services/api/waiting'

const h = vi.hoisted(() => ({ store: null as any, auth: null as any, push: null as any, mode: null as any }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: (...a: unknown[]) => h.push(...a) }) }))
vi.mock('@/stores/waiting', () => ({ useWaitingStore: () => h.store }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (v: unknown) => String(v) }) }))
vi.mock('@/services/uiMode', () => ({ rememberUiMode: (...a: unknown[]) => h.mode(...a) }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { isSealedLocked: () => false } }))

import WaitingList from './WaitingList.vue'
import { doorOf } from '@/services/waiting/doors'

const NOW = '2026-12-28T12:00:00Z'
const row = (over: Partial<WaitingRow> = {}): WaitingRow => ({
  id: 'r1', kind: 'delivery', group: 'holds', title: 'Build the index',
  for: { agent_did: 'did:a', agent_name: 'Baker', org_id: null, org_name: null },
  from: { did: 'did:b', name: 'Scout' }, amount: '12.5', currency: 'SBXA', until: '2027-01-02T12:30:00Z', since: NOW,
  says: 'All chapters are in it.', link: 'https://example.net/index', count: null, to: null,
  opens: { page: 'order', id: 'gwo_1', act_as: 'did:a', org_id: null, ref: null }, ...over,
})
function seed(items: WaitingRow[], over: Record<string, unknown> = {}) {
  h.store = reactive({
    answer: { items, number: items.filter(r => r.group !== 'know' && r.group !== 'votes').length, groups: {}, not_read: [], more: {}, server_time: NOW },
    readAt: Date.now(), readOnce: true, ready: true, failed: false, loading: false, foreign: [], foreignFailed: [], foreignTotal: 0,
    foreignDone: true,
    start: vi.fn(), stop: vi.fn(), load: vi.fn(), ...over,
  })
}
const show = (inPocket = false) => mount(WaitingList, { props: { inPocket }, global: { stubs: { Icon: true } } })

beforeEach(() => {
  h.auth = reactive({ activeAgent: { did: 'did:other' }, availableAgents: [{ did: 'did:a' }], fetchAvailableAgents: vi.fn(async () => {}),
    switchAgent: vi.fn(async (did: string) => { h.auth.activeAgent = { did }; return true }) })
  h.push = vi.fn(async () => {})
  h.mode = vi.fn()
  seed([row()])
})

describe('91-IN: what a row shows', () => {
  it('a spend request names whom it pays AND shows the end of that one\'s DID, since a name is chosen freely', () => {
    const spend = (title: string, to: string | null) => {
      seed([row({ id: 's1', kind: 'spend', title, to, from: null, says: null, link: null, opens: { page: 'spend', id: 's1', act_as: null, org_id: null, ref: null } })])
      return show().find('.wl-title').text()
    }
    expect(spend('Bob', 'did:theprotocol:eu.test:abcd12345678')).toBe('Pay Bob (…12345678)')
    expect(spend('did:theprotocol:eu.test:abcd12345678', 'did:theprotocol:eu.test:abcd12345678')).toBe('Pay …12345678')
    expect(spend('', null)).toBe('Spend request')
  })

  it("an organization's owner reads whose agent asks and in which organization", () => {
    const line = (org_name: string | null, agent_name: string | null) => {
      seed([row({ id: 's2', kind: 'spend', title: 'Bob', to: 'did:x:12345678', from: { did: 'did:x:a', name: 'Scout' }, says: null, link: null,
        for: { agent_did: 'did:x:a', agent_name, org_id: org_name ? 'o1' : null, org_name }, opens: { page: 'spend', id: 's2', act_as: null, org_id: null, ref: null } })])
      return show().find('[data-testid="wl-row-spend"]').text()
    }
    expect(line('Harbor House', 'Scout')).toContain('for Scout · Harbor House')
    expect(line(null, 'Scout')).toContain('for Scout')
    expect(line(null, 'Scout')).not.toContain('·')
  })

  it('what it is, for whom, from whom, the sum, the time left, the words and the link', () => {
    const t = show().text()
    for (const part of ['Work handed in', 'Build the index', 'for Baker', 'from Scout', '12.5', 'SBXA', '5d 0h left', 'All chapters are in it.',
      'example.net/index']) expect(t).toContain(part)
  })

  it('one bid is one bid, more are bids', () => {
    for (const [count, said] of [[1, '1 bid'], [2, '2 bids']] as const) {
      seed([row({ kind: 'bids', count, from: null, says: null, link: null })])
      expect(show().find('.wl-who').text().split(' · ').pop()).toBe(said)
    }
  })

  it('the link opens the delivery on its own and tells the other page nothing about this one', () => {
    const a = show().find('[data-testid="wl-link"]')
    expect(a.attributes('href')).toBe('https://example.net/index')
    expect(a.attributes('rel')).toBe('noopener noreferrer')
    expect(a.attributes('target')).toBe('_blank')
    expect(a.element.closest('button'), 'a link inside the row\'s button would open both').toBeNull()
  })

  it('groups stand in the order of what presses, votes last but one, good to know folded', () => {
    seed([row({ id: 'k', kind: 'work', group: 'know' }), row({ id: 'v', kind: 'vote', group: 'votes' }), row({ id: 'r', group: 'rest' }),
      row({ id: 'n', kind: 'spend', group: 'now', title: 'Scout' }), row({ id: 'h' })])
    const w = show()
    expect(w.findAll('section').map(s => s.attributes('data-testid'))).toEqual(['wl-group-now', 'wl-group-holds', 'wl-group-rest', 'wl-group-votes'])
    const good = w.find('[data-testid="wl-good"]')
    expect(good.element.tagName).toBe('DETAILS')
    expect((good.element as HTMLDetailsElement).open).toBe(false)
    expect(w.find('[data-testid="wl-group-now"]').text()).toContain('Pay Scout')
  })

  it('what the list left out of one sort is said', () => {
    seed([row()], {})
    h.store.answer.more = { offer: 7 }
    expect(show().find('[data-testid="wl-more"]').text()).toBe('7 more: Offer')
  })
})

describe('91-IN: what it says when there is nothing, or no answer', () => {
  it('one plain sentence when nothing waits, the folded notes beneath', () => {
    seed([row({ kind: 'work', group: 'know' })])
    const w = show()
    expect(w.find('[data-testid="wl-clear"]').text()).toContain('Nothing is waiting for your decision.')
    expect(w.find('[data-testid="wl-good"]').exists()).toBe(true)
  })

  it('never "nothing waits" over a sort that was not read, a read that failed or another registry\'s rows', () => {
    for (const over of [{ failed: true }, { foreignTotal: 1, foreign: [{ host: 'other.example', count: 1 }] }]) {
      seed([], over)
      expect(show().find('[data-testid="wl-clear"]').exists(), JSON.stringify(over)).toBe(false)
    }
    seed([])
    h.store.answer.not_read = [{ kind: 'vote', reason: 'x' }]
    h.store.answer.number = null
    const w = show()
    expect(w.find('[data-testid="wl-clear"]').exists()).toBe(false)
    expect(w.find('[data-testid="wl-notread"]').text()).toContain('Vote')
  })

  it('a registry that could not be reached is named, and the all-clear is not for everything', () => {
    seed([], { foreignFailed: ['other.example'] })
    const w = show()
    expect(w.find('[data-testid="wl-clear"]').exists()).toBe(false)
    expect(w.find('[data-testid="wl-clear-partial"]').text()).toContain('Not every registry')
    expect(w.find('[data-testid="wl-foreign-failed"]').text()).toContain('other.example')
  })

  it('offers to read again when the read failed or a sort was not read, and not otherwise', async () => {
    seed([row()])
    expect(show().find('.wl-again').exists()).toBe(false)
    seed([row()], { failed: true })
    await show().find('.wl-again').trigger('click')
    expect(h.store.load).toHaveBeenCalled()
  })

  it('before the first read it claims nothing', () => {
    seed([], { readOnce: false, ready: false })
    const w = show()
    expect(w.find('[data-testid="wl-loading"]').exists()).toBe(true)
    expect(w.find('[data-testid="wl-clear"]').exists()).toBe(false)
    expect(w.attributes('data-ready')).toBe('false')
  })
})

describe('91-IN: a tap', () => {
  it('takes the right side first, then opens the page', async () => {
    const w = show()
    await w.find('[data-testid="wl-open-r1"]').trigger('click')
    await flushPromises()
    expect(h.auth.switchAgent).toHaveBeenCalledWith('did:a')
    expect(h.push).toHaveBeenCalledWith({ path: '/guild/orders/gwo_1' })
    expect(w.emitted('opened')).toBeTruthy()
  })

  it('opens nothing where this browser cannot act as that agent, and says so', async () => {
    h.auth.switchAgent = vi.fn(async () => false)
    const w = show()
    await w.find('[data-testid="wl-open-r1"]').trigger('click')
    await flushPromises()
    expect(h.push).not.toHaveBeenCalled()
    expect(w.find('[data-testid="wl-note"]').text()).toContain('cannot act as Baker')
  })

  it('a row whose button is in the full console says so on the phone, and takes the person there', async () => {
    seed([row({ for: { agent_did: null, agent_name: null, org_id: 'o1', org_name: 'Harbor House' },
      opens: { page: 'order', id: 'gwo_1', act_as: null, org_id: 'o1', ref: null } })])
    const w = show(true)
    expect(w.text()).toContain('opens the full console')
    await w.find('[data-testid="wl-open-r1"]').trigger('click')
    await flushPromises()
    expect(h.mode).toHaveBeenCalledWith('advanced')
    expect(h.auth.switchAgent).not.toHaveBeenCalled()
  })

  it("91-OL2: a look to vote on names its organization and who votes, and opens the organization's part Look without an agent", async () => {
    seed([row({ id: 'look_vote:ct_1', kind: 'look_vote', group: 'votes', title: 'Our new line', from: { did: 'did:p', name: 'Mara' }, amount: null,
      currency: null, says: null, link: null, for: { agent_did: null, agent_name: null, org_id: 'o1', org_name: 'Harbor House' },
      opens: { page: 'look', id: 'ct_1', act_as: null, org_id: 'o1', ref: null } })])
    const w = show()
    for (const part of ['Look to vote on', 'Our new line', 'for Harbor House', 'you vote as an owner or admin']) expect(w.text()).toContain(part)
    await w.find('[data-testid="wl-open-look_vote:ct_1"]').trigger('click')
    await flushPromises()
    expect(h.push).toHaveBeenCalledWith({ path: '/organization', query: { org: 'o1', tab: 'look' } })
    expect(h.auth.switchAgent).not.toHaveBeenCalled()
  })

  it('a ballot with no acting agent takes one of the person\'s first', async () => {
    h.auth.activeAgent = null
    seed([row({ kind: 'vote', group: 'votes', link: null, opens: { page: 'vote', id: 'p1', act_as: null, org_id: null, ref: null } })])
    const w = show()
    await w.find('[data-testid="wl-open-r1"]').trigger('click')
    await flushPromises()
    expect(h.auth.switchAgent).toHaveBeenCalledWith('did:a')
    expect(h.push).toHaveBeenCalledWith({ path: '/senate' })
  })
})

describe('91-PD: payments a service collects', () => {
  const claim = (over: Partial<WaitingRow> = {}) => row({ id: 'claim:did:a:did:b', kind: 'claim', title: '', count: 2, says: null, link: null,
    amount: '3.5', opens: { page: 'payments', id: 'did:b', act_as: 'did:a', org_id: null, ref: null }, ...over })

  it('names who asks, how many, and what silence does', () => {
    seed([claim()])
    const w = show()
    expect(w.find('.wl-title').text()).toBe('Scout asks for 2 payments')
    expect(w.find('.wl-who').text()).toContain('the first is paid on')
    seed([claim({ count: 1 })])
    expect(show().find('.wl-title').text()).toBe('Scout asks for a payment')
  })

  it('"Pay" and "Do not pay" act as the payer first and open the sheet for that service', async () => {
    seed([claim()])
    const w = mount(WaitingList, { props: {}, global: { stubs: { Icon: true, ClaimSheet: true } } })
    await w.find('[data-testid="wl-refuse-claim:did:a:did:b"]').trigger('click')
    await flushPromises()
    expect(h.auth.switchAgent).toHaveBeenCalledWith('did:a')
    const sheet = w.findComponent({ name: 'ClaimSheet' })
    expect([sheet.props('service'), sheet.props('refusing')]).toEqual(['did:b', true])
  })

  it('opens nothing where this browser cannot act as the payer', async () => {
    seed([claim()])
    h.auth.switchAgent = vi.fn(async () => false)
    const w = mount(WaitingList, { props: {}, global: { stubs: { Icon: true, ClaimSheet: true } } })
    await w.find('[data-testid="wl-pay-claim:did:a:did:b"]').trigger('click')
    await flushPromises()
    expect(w.findComponent({ name: 'ClaimSheet' }).exists()).toBe(false)
    expect(w.text()).toContain('This browser cannot act as Baker now')
  })

  it('the row itself opens the payments of the agent that pays', async () => {
    seed([claim()])
    await show().find('[data-testid="wl-open-claim:did:a:did:b"]').trigger('click')
    await flushPromises()
    expect(h.push).toHaveBeenCalledWith({ path: '/my-agents', query: { payments: 'did:a' } })
  })
})


describe('92-M4: a proposal of the memory', () => {
  const memory = { kind: 'rule' as const, lane: 'eu-release', role: null, replaces: true, plain: false, only_you: true, marked: false }
  const memoryRow = (over: Partial<WaitingRow> = {}) => row({ id: 'memory:me_9', kind: 'memory', group: 'now', title: 'Reply within two days', link: null,
    amount: null, currency: null, until: null, says: null, memory, opens: { page: 'memory', id: 'me_9', act_as: null, org_id: null, ref: null }, ...over })

  it('says which kind, which lane, who wants it, and that only you can answer', () => {
    seed([memoryRow()])
    const t = show().text()
    for (const part of ['Memory', 'Rule in eu-release', 'Scout wants to change it', 'Reply within two days']) expect(t).toContain(part)
    expect(show().find('[data-testid="wl-only-you"]').text()).toBe('Only you')
  })

  it('has no tag where a named agent may answer, and says "proposes it" for something new', () => {
    seed([memoryRow({ memory: { ...memory, replaces: false, only_you: false } })])
    const w = show()
    expect(w.find('[data-testid="wl-only-you"]').exists()).toBe(false)
    expect(w.text()).toContain('Scout proposes it')
  })

  it('says a row holds a stranger\'s words where the list gives no title for them', () => {
    seed([memoryRow({ title: '', memory: { ...memory, marked: true } })])
    expect(show().find('.wl-title').text()).toContain('Holds a stranger\'s words')
  })

  it('opens the proposal itself, on the phone as a page of the full console', async () => {
    seed([memoryRow()])
    const w = show()
    await w.find('[data-testid="wl-open-memory:me_9"]').trigger('click')
    await flushPromises()
    expect(h.push).toHaveBeenCalledWith({ name: 'memory-proposal', params: { id: 'me_9' } })
    expect(doorOf(memoryRow(), true)).toEqual({ to: { name: 'memory-proposal', params: { id: 'me_9' } }, console: true })
  })
})

describe('the group of votes and questions says what stands in it', () => {
  const title = (kinds: string[]) => {
    seed(kinds.map((kind, i) => row({ id: `v${i}`, kind: kind as WaitingRow['kind'], group: 'votes' })))
    return show().find('[data-testid="wl-group-votes"] h2, [data-testid="wl-group-votes"] h3').text()
  }
  it('votes, questions, or both', () => {
    expect(title(['vote', 'code_vote'])).toMatch(/^Votes( \d+)?$/)
    expect(title(['question'])).toMatch(/^Questions( \d+)?$/)
    expect(title(['question', 'vote'])).toMatch(/^Votes and questions( \d+)?$/)
  })
})
