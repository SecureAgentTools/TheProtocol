/**
 * V0690 90-GD: the desk's "Waiting for an answer" group: bids on this registry and bids on others that nobody has answered, as one list, each
 * opening where it can be read. A read that failed is said, never shown as no bids.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const CLERK = 'did:theprotocol:eu.test:clerk'
const h = vi.hoisted(() => ({ owned: null as any, relayed: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { owned: () => h.owned(), relayedWork: () => h.relayed() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, availableAgents: [{ did: CLERK, name: 'Harbor Clerk' }] }) }))

import WaitingBids from './WaitingBids.vue'

const HERE = { bid_id: 3, order_id: 'gwo_here', title: 'Sort the archive', price: '18', currency: 'ECU', eta_seconds: 172800, stake_amount: '0', deadline: null, bidder_did: CLERK }
const AWAY = { order_id: 'gwo_away', host_key: 'asia.test', host_registry: 'https://asia.test', host_name: 'ASIA', partner: false, bidder_did: CLERK, price: '30', title: 'Read the log', state: null }
const WON = { ...AWAY, order_id: 'gwo_won', title: 'Already won', state: 'awarded' }
async function group() {
  const w = mount(WaitingBids, { global: { stubs: { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
  await flushPromises()
  return w
}
const rows = (w: any) => w.findAll('[data-testid="wd-waiting-row"]')

describe('the bids that wait, on the desk', () => {
  beforeEach(() => {
    h.owned = vi.fn().mockResolvedValue({ orders: [], bids: [HERE] })
    h.relayed = vi.fn().mockResolvedValue({ orders: [AWAY, WON] })
  })

  it('shows both kinds as one group, and leaves out what its registry has already answered', async () => {
    const w = await group()
    expect(rows(w).map((r: any) => r.find('.wb-title').text())).toEqual(['Sort the archive', 'Read the log'])
    expect(rows(w)[0].text()).toContain('This registry')
    expect(rows(w)[0].text()).toContain('18 ECU')
    expect(rows(w)[0].text()).toContain('Harbor Clerk')
    expect(rows(w)[1].text()).toContain('ASIA')
    expect(w.text()).not.toContain('Already won')
    expect(w.text()).not.toContain('did:')
  })

  it('opens the order here, and the task on the Network page elsewhere', async () => {
    const w = await group()
    expect(JSON.parse(rows(w)[0].attributes('data-to')!)).toEqual({ name: 'guild-order', params: { id: 'gwo_here' } })
    expect(JSON.parse(rows(w)[1].attributes('data-to')!)).toEqual({ name: 'guild', query: { view: 'network', order: 'gwo_away', at: 'https://asia.test' } })
  })

  it('nothing waiting is no group at all', async () => {
    h.owned = vi.fn().mockResolvedValue({ orders: [], bids: [] })
    h.relayed = vi.fn().mockResolvedValue({ orders: [WON] })
    const w = await group()
    expect(w.find('[data-testid="wd-waiting"]').exists()).toBe(false)
  })

  it("reads again with each of the desk's polls, so an awarded bid leaves the group", async () => {
    const w = await group()
    expect(rows(w)).toHaveLength(2)
    h.owned.mockResolvedValue({ orders: [], bids: [] })
    await w.setProps({ tick: 1 }); await flushPromises()
    expect(h.owned).toHaveBeenCalledTimes(2)
    expect(rows(w).map((r: any) => r.find('.wb-title').text())).toEqual(['Read the log'])
  })

  it('drops an answer that a later read has overtaken', async () => {
    let late: (v: any) => void = () => {}
    h.owned = vi.fn().mockImplementationOnce(() => new Promise((done) => { late = done })).mockResolvedValue({ orders: [], bids: [] })
    const w = await group()
    await w.setProps({ tick: 1 }); await flushPromises()
    late({ orders: [], bids: [HERE] }); await flushPromises()
    expect(w.text()).not.toContain('Sort the archive')
  })

  it('a read that failed is said, and the other read still shows', async () => {
    h.relayed = vi.fn().mockRejectedValue(new Error('down'))
    const w = await group()
    expect(rows(w)).toHaveLength(1)
    expect(w.find('[data-testid="wd-waiting-error"]').text()).toBe('Your bids on other registries could not be read just now.')
  })
})
