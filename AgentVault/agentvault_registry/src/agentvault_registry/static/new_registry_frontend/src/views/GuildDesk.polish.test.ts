/**
 * V0679 79-GP (sessionlogs2026/handins_v0679/79-GP_phase1.md, phase 2, the lead's ruling at work room seq 3350): the Guild board's polish on the
 * work desk. B1 the desk re-reads while on screen, B2 the work takes the width, B3 only the filters a tab can use, B4 one line a cell, B5 the
 * Board names the poster, My orders says no worker yet, B6 the deadline in words, B8 an empty tab says what lands on it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const h = vi.hoisted(() => ({ list: null as any, one: null as any, replace: null as any, route: null as any, admin: false }))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: (...a: any[]) => h.list(...a), getWorkItem: (...a: any[]) => h.one(...a) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => h.route, useRouter: () => ({ replace: (...a: any[]) => h.replace(...a) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7, is_admin: h.admin } }) }))
// 90-GD: "My work" reads the waiting bids beside the list
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { owned: async () => ({ orders: [], bids: [] }), relayedWork: async () => ({ orders: [] }) } }))

import GuildDesk from './GuildDesk.vue'

const party = (name: string | null, over: Record<string, any> = {}) => ({ did: `did:theprotocol:${name || 'x'}`, name, firm: null, home: { here: true, name: 'EU' }, ...over })
const row = (key: string, over: Record<string, any> = {}) => ({
  key, kind: 'order', order_id: key, contract_id: null, replica: false, origin: null, title: `Work ${key}`, amount: '80', currency: 'ECU',
  state: { status: 'in_progress', phase: 'agreed' }, deadline: '2026-12-01T00:00:00Z', created_at: '2026-11-27T10:00:00Z',
  parties: { payer: party('Sessions Treasury', { firm: { id: 'o1', name: 'TheProtocol Sessions' } }), provider: party('Reach', { firm: { id: 'o2', name: 'Reach Ltd' }, home: { here: false, name: 'ASIA' } }) },
  my_role: 'payer', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' }, ...over })
const page = (items: any[], over: Record<string, any> = {}) => ({ scope: 'mine', items, next_cursor: null, filters: { applied: {}, not_applied: [] }, served: { tests: false }, ...over })
const refusal = (status: number, detail: string) => Object.assign(new Error(detail), { response: { status, data: { detail } } })
const mountIt = () => mount(GuildDesk, { global: { stubs: { Icon: true, WorkDetail: { props: ['item'], template: '<div data-testid="stub-detail" />' }, ContractPane: { props: ['id'], template: '<div data-testid="stub-contract-pane">{{ id }}</div>' }, TemplatesTab: { emits: ['minted'], template: '<div data-testid="stub-templates" @click="$emit(\'minted\', { id: \'ctr_9\' })" />' }, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)


describe('the Guild board, polished (V0679 79-GP)', () => {
  beforeEach(() => {
    h.route = reactive({ name: 'guild', params: {}, query: {} as Record<string, any>, hash: '' })
    h.replace = vi.fn((loc: any) => { h.route.query = { ...(loc.query || {}) } })
    h.list = vi.fn(async () => page([row('gwo_1', { my_role: null, state: { status: 'open', phase: 'open' }, bid_count: 2, parties: {
      payer: party('Sessions Treasury', { firm: { id: 'o1', name: 'TheProtocol Sessions' } }), provider: null } })], { scope: 'board' }))
    h.one = vi.fn(); h.admin = false
  })
  afterEach(() => { vi.useRealTimers() })

  it('B1: the desk re-reads while on screen, rows in place, and says when it last read', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const w = mountIt(); await flushPromises()
    expect(h.list).toHaveBeenCalledTimes(1)
    expect(tid(w, 'wd-read-at').text()).toMatch(/Read \d/)
    h.list = vi.fn(async () => page([row('gwo_1', { my_role: null, state: { status: 'awarded', phase: 'agreed' }, bid_count: 0 })], { scope: 'board' }))
    vi.advanceTimersByTime(15_000); await flushPromises()
    expect(h.list).toHaveBeenCalledTimes(1)
    expect(tid(w, 'wd-state-gwo_1').attributes('data-phase')).toBe('agreed')   // an award shows without a reload
    w.unmount()
  })

  it('B1: a re-read that failed keeps the rows and says so, never an empty list', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const w = mountIt(); await flushPromises()
    h.list = vi.fn(async () => { throw refusal(503, 'the work items could not be read (OperationalError)') })
    vi.advanceTimersByTime(15_000); await flushPromises()
    expect(tid(w, 'wd-row-gwo_1').exists()).toBe(true)
    expect(tid(w, 'wd-read-at').text()).toContain('the next read failed')
    expect(tid(w, 'wd-read-at').text()).toContain('could not be read')
    w.unmount()
  })

  it('B2: no pane column until a row is chosen; the filters are one closed button, never a column', async () => {
    let w = mountIt(); await flushPromises()
    expect(w.find('.wd-body').classes()).not.toContain('chosen')
    expect(tid(w, 'wd-filters').element.tagName).toBe('DETAILS')
    expect(tid(w, 'wd-filters').attributes('open')).toBeUndefined()
    h.route.query = { item: 'gwo_1' }
    w = mountIt(); await flushPromises()
    expect(w.find('.wd-body').classes()).toContain('chosen')
  })

  it('B3: the Board offers no state or kind chips; elsewhere no Unknown unless a row carries it; saving only once a filter is set', async () => {
    let w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-fgroup-state').exists()).toBe(false)
    expect(tid(w, 'wd-fgroup-kind').exists()).toBe(false)
    expect(tid(w, 'wd-filters').text()).not.toContain('None yet')
    expect(tid(w, 'wd-saved-new').exists()).toBe(false)
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: { registry: 'here' } as Record<string, any>, hash: '' })
    w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-fgroup-state').exists()).toBe(true)
    expect(tid(w, 'wd-f-state-unknown').exists()).toBe(false)
    expect(tid(w, 'wd-saved-new').exists()).toBe(true)
    expect(tid(w, 'wd-filter-count').text()).toBe('1')
  })

  it('B4: a title is one line, the whole title on hover', async () => {
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-row-gwo_1').find('.wd-ttext').attributes('title')).toBe('Work gwo_1')
  })

  it("B5: the Board names the poster by firm and home on one line, 'yours' for the reader's own", async () => {
    let w = mountIt(); await flushPromises()
    expect(w.find('thead').text()).toContain('Posted by')
    const cell = tid(w, 'wd-with-gwo_1')
    expect(cell.text()).toBe('TheProtocol Sessions · EU')
    expect(cell.attributes('title')).toBe('Sessions Treasury')
    h.list = vi.fn(async () => page([row('gwo_1', { my_role: 'payer', state: { status: 'open', phase: 'open' } })], { scope: 'board' }))
    w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-with-gwo_1').text()).toContain('yours')
  })

  it('B5: on My orders an open order nobody works on yet says so with its bids, never a blank', async () => {
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-orders' }, query: {} as Record<string, any>, hash: '' })
    h.list = vi.fn(async () => page([row('gwo_1', { my_role: 'payer', state: { status: 'open', phase: 'open' }, bid_count: 3,
      parties: { payer: party('Sessions Treasury'), provider: null } })]))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-with-gwo_1').text()).toBe('no worker yet · 3 bids')
  })

  it('B6: the deadline in words, its exact time on hover, a shape when it is near or gone', async () => {
    vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-28T21:30:00Z'))
    h.list = vi.fn(async () => page([row('gwo_1', { deadline: '2026-11-29T00:30:00Z' }), row('gwo_2', { deadline: '2026-11-25T21:00:00Z' }),
      row('gwo_3', { deadline: '2026-12-24T09:00:00Z' })], { scope: 'board' }))
    const w = mountIt(); await flushPromises()
    const due = (k: string) => tid(w, `wd-due-${k}`)
    expect(due('gwo_1').text()).toBe('in 3 h')
    expect(due('gwo_1').attributes('data-due')).toBe('soon')
    expect(due('gwo_1').attributes('title')).toBe('2026-11-29 00:30 UTC')
    expect(due('gwo_2').text()).toBe('3 days overdue')
    expect(due('gwo_2').attributes('data-due')).toBe('past')
    expect(due('gwo_3').text()).toBe('in 25 days')
    expect(w.text()).not.toContain('2026-11-29')   // the bare date is gone from the row (it stays in the tooltip)
  })

  it('89-CS: ended work is never overdue: its deadline is only a date', async () => {
    vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-11-28T21:30:00Z'))
    h.list = vi.fn(async () => page([row('gwo_1', { deadline: '2026-11-25T21:00:00Z', state: { status: 'settled', phase: 'settled' } }),
      row('gwo_2', { deadline: '2026-11-25T21:00:00Z', state: { status: 'cancelled', phase: 'ended' } })], { scope: 'board' }))
    const w = mountIt(); await flushPromises()
    for (const k of ['gwo_1', 'gwo_2']) {
      expect(tid(w, `wd-due-${k}`).text()).toBe('2026-11-25')
      expect(tid(w, `wd-due-${k}`).attributes('data-due') || '').toBe('')
    }
  })

  it('B8: an empty tab says what lands on it and where to go; under filters it says the filters found nothing', async () => {
    h.list = vi.fn(async () => page([], { scope: 'board' }))
    let w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-empty').text()).toContain('A task you post is listed here')
    expect(JSON.parse(tid(w, 'wd-empty-door').attributes('data-to') || '{}')).toEqual({ name: 'guild', query: { post: '1' } })
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-work' }, query: {} as Record<string, any>, hash: '' })
    w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-empty').text()).toContain('Orders your agents won land here')
    expect(JSON.parse(tid(w, 'wd-empty-door').attributes('data-to') || '{}')).toEqual({ name: 'guild' })
    h.route = reactive({ name: 'guild-tab', params: { tab: 'my-work' }, query: { in_dispute: '1' } as Record<string, any>, hash: '' })
    w = mountIt(); await flushPromises()
    expect(tid(w, 'wd-empty').text()).toContain('No work matches these filters.')
    expect(tid(w, 'wd-empty-clear').exists()).toBe(true)
  })
})

describe("the cells drawn by render functions are styled (V0679 79-GP: the deadline's shape was invisible in the first build)", () => {
  // PartyLine and DueCell render through h(): an element inside them carries no scope attribute, so a scoped rule written for it
  // matches nothing. Every class they draw inside themselves is styled through :deep() from a cell the template renders, never bare.
  const style = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'GuildDesk.vue'), 'utf8').split('<style scoped>')[1] || ''
  it.each(['wd-due-shape', 'wd-home', 'wd-yours', 'wd-mute'])('.%s is reached through :deep()', (cls) => {
    expect(style).toContain(`:deep(.${cls}`)
  })
  // drawn only inside a render function: a bare rule for these would match nothing (wd-mute is also the template's own, so it keeps a bare rule)
  it.each(['wd-due-shape', 'wd-home', 'wd-yours'])('.%s has no bare rule', (cls) => {
    expect(style).not.toMatch(new RegExp(`(^|[\\s,}])\\.${cls}[\\s,{\\[]`, 'm'))
  })
})

