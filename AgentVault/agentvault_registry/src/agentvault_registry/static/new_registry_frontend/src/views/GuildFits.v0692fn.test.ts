/**
 * V0692 92-FN, "Fits": the desk asks the open tasks for the acting agent. A row says why a task fits; what the agent cannot take is counted under
 * the list, with the bid's own words and the door to the bond. Who may not ask for the agent is told so and reads the list without.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ list: null as any, replace: null as any, route: null as any, auth: null as any, guild: {} as Record<string, any> }))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: (...a: any[]) => h.list(...a), getWorkItem: vi.fn() }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route, useRouter: () => ({ replace: (...a: any[]) => h.replace(...a), push: vi.fn(), resolve: (to: any) => ({ href: `#/guild/orders/${to.params.id}` }) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: vi.fn(async () => ({ conversations: [] })) } }))
vi.mock('@/services/api/acceptance', () => ({ acceptanceApi: { read: vi.fn(async () => ({ served: false, read: null })) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))

import GuildDesk from './GuildDesk.vue'
import WhoCould from '@/components/guild/WhoCould.vue'
import { orderAsItem } from '@/services/workDesk/boardOrders'
import { fitLine, takes, type TaskFit } from '@/services/guild/fit'
import { askFromQuery, askParams } from '@/services/guild/taskAsk'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const ME = 'did:theprotocol:eu.theprotocol.cloud:me'
const fit = (over: Partial<TaskFit> = {}): TaskFit => ({ can: true, bid: false, refusals: [], because: [], meant_for: null, ...over })
const NEEDS_BOND = fit({ can: false, refusals: [{ rule: 'bond', words: 'Bidding needs a posted reputation bond.' }] })
const row = (id: string, title: string, f?: TaskFit) => ({ ...orderAsItem({ id, title, bounty: '40', currency: 'ECU', status: 'open', poster_did: POSTER,
  created_at: '2026-12-20T09:00:00Z', deadline: null, bid_count: 0 }, { [POSTER]: 'Iris' }), ...(f ? { fit: f } : {}) })
const page = (items: any[]) => ({ scope: 'board', items, next_cursor: null, filters: { applied: {}, not_applied: [] }, served: {} })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const desk = async () => {
  const w = mount(GuildDesk, { global: { stubs: { Icon: true, RouterLink: true, WaitingBids: true, WorkDetail: true } } })
  await flushPromises()
  return w
}

beforeEach(() => {
  h.auth = { isAuthenticated: true, user: { id: 7 }, activeAgent: { did: ME, name: 'Maestro' } }
  h.route = reactive({ name: 'guild', params: {}, query: {} as Record<string, any>, hash: '' })
  h.replace = vi.fn((loc: any) => { h.route.query = { ...(loc.query || {}) } })
  h.list = vi.fn(async (q: any) => page(q.fits
    ? [row('gwo_a', 'Translate the terms', fit({ because: [{ kind: 'done', times: 4 }] })), row('gwo_b', 'Audit the export', NEEDS_BOND),
       row('gwo_c', 'Price watch', fit({ meant_for: 'Juniper' }))]
    : [row('gwo_a', 'Translate the terms'), row('gwo_b', 'Audit the export'), row('gwo_c', 'Price watch')]))
  h.guild = {}
})

describe('what a row says', () => {
  const t = (_k: string, s: string) => s
  const tp = (_k: string, s: string, p: Record<string, any>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
  it('the standing bid first, then whom it is meant for, then the strongest reason', () => {
    const because: TaskFit['because'] = [{ kind: 'skill', skills: ['data checking'] }, { kind: 'done', times: 2 }]
    expect(fitLine(fit({ bid: true, because, meant_for: 'Juniper' }), t, tp)).toBe('Your bid stands.')
    expect(fitLine(fit({ because, meant_for: 'Juniper' }), t, tp)).toBe('Meant for Juniper. You can bid, the poster sees that.')
    expect(fitLine(fit({ because }), t, tp)).toBe('Skill: data checking')
    expect(fitLine(fit({ because: [{ kind: 'done', times: 1 }] }), t, tp)).toBe('You did this kind of work once')
    expect(fitLine(fit({ because: [{ kind: 'done', times: 4 }] }), t, tp)).toBe('You did this kind of work 4 times')
    expect(fitLine(fit({ because: [{ kind: 'card', words: ['summaries'] }] }), t, tp)).toBe('Your card says: summaries')
    expect(fitLine(fit(), t, tp)).toBe('')
  })
  it('a row is set apart only when a bid would be refused and none stands', () => {
    expect([takes(undefined), takes(fit()), takes(NEEDS_BOND), takes({ ...NEEDS_BOND, bid: true })]).toEqual([true, true, false, true])
  })
  it('the address asks "fits" and the read is told for whom', () => {
    expect(askFromQuery({ fits: '1', q: 'x' })).toEqual({ q: 'x', fits: '1' })
    expect(askFromQuery({ fits: 'did:someone' })).toEqual({})
    expect(askParams({ fits: '1' }, ME)).toEqual({ fits: ME })
    expect(askParams({ fits: '1' })).toEqual({})
  })
})

describe('the desk with "Fits"', () => {
  it('is off until pressed; pressed, the read asks for the acting agent and the rows say why', async () => {
    const w = await desk()
    expect(h.list.mock.calls.at(-1)[0]).not.toHaveProperty('fits')
    expect(tid(w, 'ts-fits').text()).toBe('Fits Maestro')
    await tid(w, 'ts-fits').trigger('click')
    await flushPromises()
    expect(h.route.query).toEqual({ fits: '1' })
    expect(h.list.mock.calls.at(-1)[0]).toMatchObject({ scope: 'board', fits: ME })
    expect(tid(w, 'wd-row-order:gwo_a').text()).toContain('You did this kind of work 4 times')
    expect(tid(w, 'wd-row-order:gwo_c').text()).toContain('Meant for Juniper')
    expect(tid(w, 'wd-row-order:gwo_b').exists()).toBe(false)
    expect(tid(w, 'wd-cannot').text()).toBe('1 more that Maestro cannot take')
    expect(tid(w, 'wd-head').text()).toBe('Open 2')     // what it cannot take is "more", so not counted above
    await tid(w, 'wd-cannot').trigger('click')
    expect(tid(w, 'wd-row-order:gwo_b').text()).toContain('Bidding needs a posted reputation bond.')
    expect(tid(w, 'wd-row-order:gwo_b').find('[data-testid="fw-bond"]').exists()).toBe(true)
  })

  it('is not offered for orders that are no longer open, and not without an acting agent', async () => {
    h.route.query = { state: 'agreed', fits: '1' }
    h.guild.board = vi.fn(async () => ({ orders: [], next_cursor: null }))
    const w = await desk()
    expect(tid(w, 'ts-fits').exists()).toBe(false)
    expect(h.guild.board).toHaveBeenCalledWith('awarded', 50, undefined, { fits: '1' }, undefined)
    w.unmount()
    h.auth = { isAuthenticated: true, user: { id: 7 }, activeAgent: null }
    h.route.query = { fits: '1' }
    const bare = await desk()
    expect(tid(bare, 'ts-fits').exists()).toBe(false)
    expect(h.list.mock.calls.at(-1)[0]).not.toHaveProperty('fits')
  })

  it('a refusal to ask for this agent is said, and the list is read without', async () => {
    h.route.query = { fits: '1' }
    h.list = vi.fn(async (q: any) => {
      if (q.fits) throw Object.assign(new Error('403'), { response: { status: 403, data: { detail: 'Only the agent itself or its owner may ask which tasks fit it.' } } })
      return page([row('gwo_a', 'Translate the terms')])
    })
    const w = await desk()
    await flushPromises()
    expect(tid(w, 'wd-fits-refused').text()).toContain('Only the agent itself or its owner')
    expect(tid(w, 'wd-row-order:gwo_a').exists()).toBe(true)
    expect(h.list.mock.calls.at(-1)[0]).not.toHaveProperty('fits')
  })
})

describe('who could do this', () => {
  const stubs = { global: { stubs: { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } }
  it('names whoever has done such work first, with a message whose words carry the task', async () => {
    h.guild.whoCould = vi.fn(async () => ({ agents: [
      { did: 'did:theprotocol:here:twice', name: 'Twice', times: 2, stars: 4.5, skills: [], words: ['translate'] },
      { did: 'did:theprotocol:here:card', name: null, times: 0, stars: null, skills: [], words: ['translate'] }] }))
    const w = mount(WhoCould, { props: { orderId: 'gwo_1', title: 'Translate the manual' }, ...stubs })
    await flushPromises()
    expect(h.guild.whoCould).toHaveBeenCalledWith('gwo_1')
    const rows = w.findAll('[data-testid="wc-row"]')
    expect(rows.map((r) => r.find('.wc-why').text())).toEqual(['Did this kind of work 2 times · ★ 4.5', 'The card says: translate'])
    expect(rows[1].find('.wc-name').text()).toBe('did:theprotocol:here:card')
    const to = JSON.parse(rows[0].find('[data-testid="wc-message"]').attributes('data-to')!)
    expect(to).toMatchObject({ path: '/ourchat', query: { to: 'did:theprotocol:here:twice' } })
    expect(to.query.draft).toContain('Translate the manual')
    expect(to.query.draft).toContain('#/guild/orders/gwo_1')
  })
  it('says so when nobody has, and shows nothing to whom the read is refused', async () => {
    h.guild.whoCould = vi.fn(async () => ({ agents: [] }))
    const none = mount(WhoCould, { props: { orderId: 'gwo_1', title: 'x' }, ...stubs })
    await flushPromises()
    expect(none.find('[data-testid="wc-none"]').exists()).toBe(true)
    h.guild.whoCould = vi.fn(async () => { throw new Error('403') })
    const not = mount(WhoCould, { props: { orderId: 'gwo_1', title: 'x' }, ...stubs })
    await flushPromises()
    expect(not.find('[data-testid="gop-who"]').exists()).toBe(false)
  })
})
