// V0677 77-B3: the roadmap page's read-only list of the protocol's backlog, for everyone (the Commander's decision 3, with session-lead's addition:
// a security-sensitive item is never there). No act on it; on a registry whose backlog is off or unreadable it shows nothing at all.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ list: null as any }))
vi.mock('@/services/api/backlog', async (orig) => ({ ...(await orig() as any), listBacklog: (...a: any[]) => h.list(...a) }))

import RoadmapBacklog from './RoadmapBacklog.vue'

const item = (id: string, over: Record<string, any> = {}) => ({ id, scope: 'protocol', title: `Item ${id}`, kind: 'docs', size: 'S', state: 'accepted', security_sensitive: false,
  paths: [], hands: 0, my_hand: false, you_decide: false, links: {}, ...over })
const mountIt = () => mount(RoadmapBacklog, { global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })

describe("the roadmap's backlog", () => {
  beforeEach(() => { h.list = vi.fn(async () => ({ items: [item('a'), item('b', { security_sensitive: true }), item('c', { state: 'dropped' })], total: 3 })) })

  it('lists the public items, never a security-sensitive one, with no act', async () => {
    const w = mountIt(); await flushPromises()
    expect(h.list).toHaveBeenCalledWith(expect.objectContaining({ scope: 'protocol' }))
    expect(w.findAll('[data-testid^="rb-item-"]').map((x) => x.attributes('data-testid'))).toEqual(['rb-item-a'])
    expect(w.find('button').exists()).toBe(false)
  })

  it('shows nothing where the backlog is off or cannot be read', async () => {
    h.list = vi.fn(async () => { throw Object.assign(new Error('off'), { response: { status: 403, data: { code: 'switched_off', detail: 'off' } } }) })
    const w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="rb-root"]').exists()).toBe(false)
  })
  // V0679 79-LOF: the roadmap is public: an item's order not live is named in one line, and nothing else of it shows (no link to the order,
  // no offer to schedule again, never the registry's sentence that holds an offer)
  it("names an item's order that is not live, and offers nothing", async () => {
    const order = { id: 'gwo_' + '1'.repeat(24), read: true, status: 'expired', live: false, ended: 'lapsed', ended_at: '2026-11-27T09:00:00+00:00',
  refunded: false, refund_owed: true, schedule_again: false, why_not: null }
    h.list = vi.fn(async () => ({ items: [item('a', { state: 'scheduled', order, links: { order_id: order.id } }), item('b')], total: 2 }))
    const w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="rb-order-line-a"]').text()).toContain('lapsed')
    expect(w.find('[data-testid="rb-item-a"] .rb-chip').text()).toBe('Its order lapsed')
    expect(w.find('[data-testid="rb-order-line-b"]').exists()).toBe(false)
    expect(w.find('button').exists()).toBe(false)
    expect(w.html()).not.toContain(order.id)
    expect(w.findAll('a').map((x) => x.attributes('data-to') || '').some((to) => to.includes('/guild'))).toBe(false)
  })
})

