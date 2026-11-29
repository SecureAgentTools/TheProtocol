/**
 * V0677 77-B3: one backlog item's page, #/code-changes/backlog/:itemId. Public for a protocol item (an organization's: its members; a security-sensitive one:
 * its deciders), and the decider's acts only where the rail says this person decides: accept a proposed item, drop with a reason before it is scheduled,
 * record the release that carried it. A refusal is the registry's sentence. A scheduled item links its order (taken there: bid, or propose a change).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: null as any, accept: null as any, drop: null as any, ship: null as any, mark: null as any, hand: null as any, repo: null as any,
  schedule: null as any }))
vi.mock('@/services/api/backlog', async (orig) => ({ ...(await orig() as any), getItem: (...a: any[]) => h.get(...a), acceptItem: (...a: any[]) => h.accept(...a),
  dropItem: (...a: any[]) => h.drop(...a), recordShipped: (...a: any[]) => h.ship(...a), markSensitive: (...a: any[]) => h.mark(...a), raiseHand: (...a: any[]) => h.hand(...a), scheduleItem: (...a: any[]) => h.schedule(...a) }))
vi.mock('@/services/api/repoAccount', () => ({ getRepoAccount: () => h.repo() }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => ({ params: { itemId: ID } }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))

import BacklogItem from './BacklogItem.vue'

const ID = 'bli_' + '7'.repeat(24)
const item = (over: Record<string, any> = {}) => ({ id: ID, scope: 'protocol', organization: null, line: null, title: 'Show the payee', problem: 'The order page does not say who is paid.',
  proof: 'A test reads the payee', proof_test: null, paths: ['views/GuildBoard.vue'], kind: 'code', size: 'M', suggested_bounty: 40, security_sensitive: false,
  state: 'proposed', drop_reason: null, proposer: 'Member #4', links: { order_id: null, code_change_id: null, released_in: null, shipped_at: null },
  hands: 2, my_hand: false, you_decide: false, ...over })
const refusal = (status: number, code: string, detail: string) => Object.assign(new Error(detail), { response: { status, data: { code, detail } } })
const mountIt = () => mount(BacklogItem, { global: { stubs: { Icon: true, CodeChangesTabs: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe("a backlog item's page", () => {
  beforeEach(() => {
    h.get = vi.fn(async () => item()); h.accept = vi.fn(); h.drop = vi.fn(); h.ship = vi.fn(); h.mark = vi.fn(); h.hand = vi.fn()
    h.repo = vi.fn(async () => ({ enabled: true, linked: true, state: 'active' }))
  })

  it('shows the item: what is wrong, what proves it done, the paths, the suggested bounty as a plain number', async () => {
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-title').text()).toBe('Show the payee')
    expect(tid(w, 'bli-problem').text()).toContain('does not say who is paid')
    expect(tid(w, 'bli-proof').text()).toContain('A test reads the payee')
    expect(tid(w, 'bli-paths').text()).toContain('views/GuildBoard.vue')
    expect(tid(w, 'bli-bounty').text()).toContain('40')
    expect(tid(w, 'bli-decide').exists()).toBe(false)                    // not a decider: no decider's act
  })

  it("a decider accepts a proposed item, and the page shows the rail's answer", async () => {
    h.get = vi.fn(async () => item({ you_decide: true }))
    h.accept = vi.fn(async () => item({ you_decide: true, state: 'accepted' }))
    const w = mountIt(); await flushPromises()
    await tid(w, 'bli-accept').trigger('click'); await flushPromises()
    expect(h.accept).toHaveBeenCalledWith(ID)
    expect(tid(w, 'bli-state').attributes('data-state')).toBe('accepted')
    expect(tid(w, 'bli-accept').exists()).toBe(false)
  })

  it('a drop needs its reason, and a refusal is the registry sentence', async () => {
    h.get = vi.fn(async () => item({ you_decide: true, state: 'accepted' }))
    h.drop = vi.fn(async () => { throw refusal(409, 'state', 'the item is scheduled: its order holds its bounty') })
    const w = mountIt(); await flushPromises()
    await tid(w, 'bli-drop-open').trigger('click')
    expect(tid(w, 'bli-drop').attributes('disabled')).toBeDefined()
    await tid(w, 'bli-drop-reason').setValue('done elsewhere')
    await tid(w, 'bli-drop').trigger('click'); await flushPromises()
    expect(h.drop).toHaveBeenCalledWith(ID, 'done elsewhere')
    expect(tid(w, 'bli-error').text()).toContain('its order holds its bounty')
  })

  it('records the release that carried it', async () => {
    h.get = vi.fn(async () => item({ you_decide: true, state: 'accepted' }))
    h.ship = vi.fn(async () => item({ you_decide: true, state: 'done', links: { order_id: null, code_change_id: null, released_in: 'V0678', shipped_at: '2026-11-28T00:00:00Z' } }))
    const w = mountIt(); await flushPromises()
    await tid(w, 'bli-ship-release').setValue('V0678')
    await tid(w, 'bli-ship').trigger('click'); await flushPromises()
    expect(h.ship).toHaveBeenCalledWith(ID, 'V0678')
    expect(tid(w, 'bli-released').text()).toContain('V0678')
  })

  it('a scheduled item links its order, where it is taken', async () => {
    h.get = vi.fn(async () => item({ state: 'scheduled', links: { order_id: 'gwo_' + 'a'.repeat(24), code_change_id: null, released_in: null, shipped_at: null } }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-order').attributes('data-to')).toContain('gwo_' + 'a'.repeat(24))
  })

  it('an item this person may not see reads as no item', async () => {
    h.get = vi.fn(async () => { throw refusal(404, 'not_found', 'no backlog item with that id') })
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-missing').text()).toContain('no backlog item with that id')
  })

  // V0679 79-LO: a Backlog item whose order lapsed says so
  const LAPSED = { id: 'gwo_' + '1'.repeat(24), read: true, status: 'expired', live: false, ended: 'lapsed', ended_at: '2026-11-27T09:00:00+00:00',
    refunded: true, refund_owed: false, schedule_again: true, why_not: null }
  const lapsedItem = (over: Record<string, any> = {}, order: Record<string, any> = {}) => item({ state: 'scheduled', you_decide: true,
    links: { order_id: LAPSED.id, code_change_id: null, released_in: null, shipped_at: null }, order: { ...LAPSED, ...order }, ...over })

  it('a lapsed order is said in one line with its end time, never offered to take, and a decider schedules the item again', async () => {
    h.get = vi.fn(async () => lapsedItem())
    h.schedule = vi.fn(async () => lapsedItem({}, { id: 'gwo_' + '2'.repeat(24), status: 'open', live: true, ended: null, ended_at: null, refunded: null,
      refund_owed: null, schedule_again: false }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-order-line').text()).toContain('lapsed')
    expect(tid(w, 'bli-order-line').text()).toContain('its bounty is back')
    expect(tid(w, 'bli-state').attributes('data-order')).toBe('lapsed')            // the chip does not read as still scheduled
    expect(tid(w, 'bli-order').exists()).toBe(false)                                 // a lapsed order is not offered to take
    await tid(w, 'bli-schedule-again').trigger('click'); await flushPromises()
    expect(h.schedule).toHaveBeenCalledWith(ID)
    expect(tid(w, 'bli-order-line').exists()).toBe(false)                            // its new order is live
    expect(tid(w, 'bli-order').exists()).toBe(true)
  })

  it("a refund still owed holds the offer with the registry's sentence; a non-decider is not offered", async () => {
    h.get = vi.fn(async () => lapsedItem({}, { refunded: false, refund_owed: true, why_not: 'its refund is owed: the item is scheduled again once it has come back' }))
    let w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-order-line').text()).toContain('its refund is still owed')
    expect(tid(w, 'bli-schedule-again').attributes('disabled')).toBeDefined()
    expect(tid(w, 'bli-schedule-why').text()).toContain('its refund is owed')
    h.get = vi.fn(async () => lapsedItem({ you_decide: false }, { schedule_again: false }))
    w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-order-line').exists()).toBe(true)
    expect(tid(w, 'bli-schedule-again').exists()).toBe(false)
  })

  it("a refused schedule shows the registry's sentence; an order the read could not find is said so, never as scheduled", async () => {
    h.get = vi.fn(async () => lapsedItem())
    h.schedule = vi.fn(async () => { throw refusal(409, 'refund_owed', 'the refund is owed') })
    let w = mountIt(); await flushPromises()
    await tid(w, 'bli-schedule-again').trigger('click'); await flushPromises()
    expect(w.text()).toContain('the refund is owed')
    h.get = vi.fn(async () => lapsedItem({}, { read: false, status: null, live: null, ended: null, ended_at: null, refunded: null, refund_owed: null,
      schedule_again: false }))
    w = mountIt(); await flushPromises()
    expect(tid(w, 'bli-order-line').text()).toContain('could not be read')
    expect(tid(w, 'bli-state').attributes('data-order')).toBe('unread')
    expect(tid(w, 'bli-order').exists()).toBe(false)
  })
})
