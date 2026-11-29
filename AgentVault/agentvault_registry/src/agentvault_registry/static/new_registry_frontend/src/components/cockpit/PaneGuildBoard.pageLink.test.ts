/**
 * V0669 T14: a row of the cockpit's Guild board pane opens the order's own page (RED before: the title was plain text). Session-code's review, finding 5: the
 * address comes from the ONE record map (services/cockpit/recordDoor.ts: a route NAME with the id as a param, resolved by the router), never a path built in a template.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const resolved: any[] = []
vi.mock('@/services/api/client', () => ({
  apiClient: { get: vi.fn(async () => ({ data: { orders: [{ id: 'gwo_a/b c', title: 'Ship it', bounty: 12, currency: 'ECU', bid_count: 1, deadline: null }] } })) },
}))
vi.mock('@/services/cockpit/pollJitter', () => ({ setJitteredInterval: () => 0 }))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), resolve: (loc: any) => { resolved.push(loc); return { name: loc.name, href: '#/guild/orders/' + encodeURIComponent(loc.params?.id ?? '') } } }),
}))

import PaneGuildBoard from './PaneGuildBoard.vue'

describe('the Guild board pane', () => {
  it("links each order to its page through the record map: the route name 'guild-order' with the id as its param", async () => {
    const w = mount(PaneGuildBoard)
    await flushPromises()
    const a = w.get('[data-testid="gb-row"] a[data-record-kind="guildOrder"]')
    expect(a.attributes('href')).toBe('#/guild/orders/gwo_a%2Fb%20c')
    expect(a.text()).toBe('Ship it')
    expect(resolved.some((l) => l.name === 'guild-order' && l.params?.id === 'gwo_a/b c')).toBe(true)
  })

  it('builds no path of its own', async () => {
    const src = (await import('./PaneGuildBoard.vue?raw')).default as string
    expect(src).not.toContain("'#/guild/orders/'")
  })
})
