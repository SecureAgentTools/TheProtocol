// V0677 77-B3: an organization's backlog on its own page: the items its members see, each linking its page, and the way to the Backlog tab.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import OrgBacklog from './OrgBacklog.vue'

const stubs = { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } }
const item = (id: string, over: Record<string, any> = {}) => ({ id, scope: 'organization', title: `Item ${id}`, kind: 'code', size: 'M', state: 'accepted', hands: 2,
  line: { id: 'l1', slug: 'main' }, links: {}, ...over })

describe("an organization's backlog section", () => {
  it('lists its items, each linking its page, and opens the tab', () => {
    const w = mount(OrgBacklog, { props: { page: { items: [item('a'), item('b')], total: 3 } as any }, global: { stubs } })
    expect(w.findAll('[data-testid^="ob-item-"]')).toHaveLength(2)
    expect(w.find('[data-testid="ob-item-a"] a').attributes('data-to')).toContain('"itemId":"a"')
    expect(w.find('[data-testid="ob-tab"]').attributes('data-to')).toContain('code-changes-backlog')
    expect(w.text()).toContain('main')
    expect(w.text()).toContain('1 more in the Backlog tab')
  })
  it('says so when there is none', () => {
    const w = mount(OrgBacklog, { props: { page: { items: [], total: 0 } as any }, global: { stubs } })
    expect(w.find('[data-testid="ob-none"]').exists()).toBe(true)
  })
  // V0679 79-LOF: an item's order not live is named in its row, as on the item page and the tab
  it("names an item's order that is not live, with its end time, and never reads it as scheduled", () => {
    const order = { id: 'gwo_' + '1'.repeat(24), read: true, status: 'expired', live: false, ended: 'lapsed', ended_at: '2026-11-27T09:00:00+00:00',
  refunded: false, refund_owed: true, schedule_again: false, why_not: null }
    const w = mount(OrgBacklog, { props: { page: { items: [item('a', { state: 'scheduled', order }), item('b')], total: 2 } as any }, global: { stubs } })
    expect(w.find('[data-testid="ob-order-line-a"]').text()).toContain('lapsed')
    expect(w.find('[data-testid="ob-order-line-a"]').text()).toContain('its refund is still owed')
    expect(w.find('[data-testid="ob-item-a"] .ob-chip').text()).toBe('Its order lapsed')
    expect(w.find('[data-testid="ob-order-line-b"]').exists()).toBe(false)
    const unread = mount(OrgBacklog, { props: { page: { items: [item('c', { state: 'scheduled', order: { ...order, read: false, status: null, live: null, ended: null } })], total: 1 } as any },
      global: { stubs } })
    expect(unread.find('[data-testid="ob-order-line-c"]').text()).toContain('could not be read')
  })
})

