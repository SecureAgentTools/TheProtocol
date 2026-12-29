/**
 * V0690 90-GD (G12): the desk's two filters that asked for an id are chosen by name. The address keeps the id; the screen never shows it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const h = vi.hoisted(() => ({ list: null as any, replace: null as any, route: null as any, discover: null as any, mine: null as any, listed: null as any, agents: [] as any[] }))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: (...a: any[]) => h.list(...a), getWorkItem: vi.fn() }))
vi.mock('@/services/api/discovery', async (orig) => ({ ...(await orig() as any), discoveryService: { discover: (...a: any[]) => h.discover(...a) } }))
vi.mock('@/services/api/organizationService', async (orig) => ({ ...(await orig() as any),
  organizationService: { listOrganizations: () => h.mine(), listListedOrganizations: () => h.listed() } }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route, useRouter: () => ({ replace: (...a: any[]) => h.replace(...a) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, availableAgents: h.agents }) }))

import GuildDesk from './GuildDesk.vue'

const CLERK = 'did:theprotocol:eu.test:clerk'
const REACH = 'did:theprotocol:asia.test:reach'
const party = (did: string, name: string) => ({ did, name, firm: null, home: { here: true, name: 'EU' } })
const row = { key: 'gwo_1', kind: 'order', order_id: 'gwo_1', contract_id: null, replica: false, origin: null, title: 'Work', amount: '80', currency: 'ECU',
  state: { status: 'in_progress', phase: 'agreed' }, deadline: null, created_at: null, parties: { payer: party(REACH, 'Reach'), provider: null },
  my_role: 'payer', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' } }
const mountIt = () => mount(GuildDesk, { global: { stubs: { Icon: true, WorkDetail: true, ContractPane: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the desk\'s filters by name', () => {
  beforeEach(() => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: {} as Record<string, any>, hash: '' })
    h.replace = vi.fn((loc: any) => { h.route.query = { ...(loc.query || {}) } })
    h.list = vi.fn(async () => ({ scope: 'mine', items: [row], next_cursor: null, filters: { applied: {}, not_applied: [] }, served: { tests: false } }))
    h.discover = vi.fn(async () => ({ results: [{ did: REACH, name: 'Reach' }] }))
    h.mine = vi.fn(async () => [{ id: 'o1', name: 'Harbor House' }])
    h.listed = vi.fn(async () => ({ organizations: [{ id: 'o2', name: 'Reach Ltd' }, { id: 'o1', name: 'Harbor House' }] }))
    h.agents = [{ did: CLERK, name: 'Harbor Clerk' }]
    vi.useRealTimers()
  })

  it('offers my agents before anything is typed, and a pick filters by its id without showing it', async () => {
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-f-agent-list').text()).toContain('Harbor Clerk')
    await tid(w, `wd-f-agent-pick-${CLERK}`).trigger('click'); await flushPromises()
    expect(h.replace).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ agent: CLERK }) }))
    expect(h.list).toHaveBeenLastCalledWith(expect.objectContaining({ agent: CLERK }))
    expect(tid(w, 'wd-f-agent').text()).toContain('Harbor Clerk')
    expect(tid(w, 'wd-f-agent').text()).not.toContain('did:')
  })

  it('finds another agent by name', async () => {
    vi.useFakeTimers()
    const w = mountIt(); await flushPromises()
    await tid(w, 'wd-f-agent-input').setValue('rea')
    await vi.advanceTimersByTimeAsync(300); await flushPromises()
    expect(h.discover).toHaveBeenCalledWith({ q: 'rea', limit: 6 })
    await tid(w, `wd-f-agent-pick-${REACH}`).trigger('click'); await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith(expect.objectContaining({ agent: REACH }))
    vi.useRealTimers()
  })

  it('an address opened cold names the agent as a row does, and never prints the id', async () => {
    h.route.query = { agent: REACH }
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-f-agent').text()).toContain('Reach')
    h.route.query = { agent: 'did:theprotocol:eu.test:nobody' }
    await flushPromises()
    expect(tid(w, 'wd-f-agent').text()).toContain('The chosen agent')
    expect(tid(w, 'wd-f-agent').text()).not.toContain('did:')
  })

  it('an organization is chosen from mine and the listed ones, each once', async () => {
    const w = mountIt(); await flushPromises()
    expect(h.mine).not.toHaveBeenCalled()                       // nothing is read for a filter nobody opened
    await tid(w, 'wd-f-org').trigger('focus'); await flushPromises()
    expect(tid(w, 'wd-f-org').findAll('option').map((o: any) => o.text())).toEqual(['Any organization', 'Harbor House', 'Reach Ltd'])
    await tid(w, 'wd-f-org').setValue('o2'); await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith(expect.objectContaining({ org: 'o2' }))
  })

  it('an address that carries an organization reads the names at once', async () => {
    h.route.query = { org: 'o2' }
    const w = mountIt(); await flushPromises()
    expect((tid(w, 'wd-f-org').element as HTMLSelectElement).selectedOptions[0].textContent).toBe('Reach Ltd')
  })
})
