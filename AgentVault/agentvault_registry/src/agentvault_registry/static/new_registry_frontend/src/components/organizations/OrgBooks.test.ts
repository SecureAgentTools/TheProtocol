/**
 * §FESUITE (V0577): the org's Books showed a failed statement read as its error AND "No money records yet." under it;
 * the failed read now stands in the list's place, and Try again reads it.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get } }))

import OrgBooks from './OrgBooks.vue'

describe('the org Books over a statement read that failed', () => {
  it('says the read failed (no "No money records yet."), and Try again reads the statement', async () => {
    h.get.mockRejectedValue(new Error('Request failed with status code 502'))
    const w = mount(OrgBooks, { props: { orgId: 'org-1' } })
    await flushPromises()
    expect(w.find('[data-read-failed]').exists(), 'the books say the read failed').toBe(true)
    expect(w.find('[data-testid="ob-empty"]').exists(), 'no "No money records yet." over a failed read').toBe(false)

    h.get.mockResolvedValue({ data: { rows: [], note: null } })
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-read-failed]').exists()).toBe(false)
    expect(w.find('[data-testid="ob-empty"]').exists(), 'an answered empty statement says so').toBe(true)
  })
})

// V0690: the list shows words, a posted order says that its units were held and what became of them
describe('the org Books say what each row is', () => {
  it('words the kinds it knows and the state of a posted order, and leaves an unknown kind as it is', async () => {
    const row = (kind: string, state: string | null = null) => ({ at: null, source: 'audit', kind, amount: '1', currency: 'AVT', state })
    h.get.mockResolvedValue({ data: { note: null, rows: [
      row('treasury.fund'), row('work.commissioned'), row('org.treasury_sweep'), row('org.work_order_posted', 'held'),
      row('org.work_order_posted', 'returned'), row('org.work_order_posted', 'paid'), row('something.new'),
    ] } })
    const w = mount(OrgBooks, { props: { orgId: 'org-1' } })
    await flushPromises()
    expect(w.findAll('.ob-kind').map((c) => c.text())).toEqual([
      'Treasury funded an agent', 'Work order paid', 'Treasury swept to an agent', 'Work order posted (held)',
      'Work order posted (held, returned since)', 'Work order posted (held, paid since)', 'something.new',
    ])
  })
})

// V0691 91-AR: what reached the treasury from another registry, and a ledger that could not be read
describe('the org Books with payments from another registry', () => {
  const PAYER = 'did:theprotocol:far.example:client'
  const ORDER = 'gwo_0123456789abcdef01234567'
  const came = (over: Record<string, unknown>) => ({ at: null, source: 'ledger', kind: 'payment.arrived', amount: '9.5', currency: 'AVT',
    counterparty: PAYER, counterparty_name: null, registry: 'Sandbox Beta', memo: `guildref:${ORDER}:xf`, ref: 'tr-1',
    work: { kind: 'order', id: ORDER, here: true }, ...over })
  const books = async (rows: unknown[], over: Record<string, unknown> = {}) => {
    h.get.mockResolvedValue({ data: { rows, note: null, ...over } })
    const w = mount(OrgBooks, { props: { orgId: 'org-1' }, global: { stubs: { RouterLink: RouterLinkStub } } })
    await flushPromises()
    return w
  }

  it('names the payer and its registry, and writes the note as the payer\'s, linked where the order is here', async () => {
    const w = await books([came({}), came({ counterparty: null, registry: null, memo: 'thank you', work: null, ref: 'tr-2' })])
    const [first, second] = w.findAll('tbody tr')
    expect(first.find('.ob-kind').text()).toBe('Payment from another registry')
    expect(first.find('.ob-cp').text()).toContain('from Sandbox Beta')
    expect(first.find('.ob-memo').text()).toBe(`the payer's note: order ${ORDER}`)
    expect(first.findComponent(RouterLinkStub).props('to')).toBe(`/guild/orders/${ORDER}`)
    expect(second.find('.ob-cp').text()).toContain('payer not named')
    expect(second.find('.ob-cp').text()).toContain('from another registry')
    expect(second.find('.ob-memo').text()).toBe("the payer's note: thank you")
  })

  it('says of a payment through the exchange what was sent, and never that an unknown payer is from another registry', async () => {
    const through = { via: 'exchange', sent_amount: '1', sent_currency: 'AVTA', rate: '0.5' }
    const w = await books([came({ ...through, memo: null, work: null }),
      came({ counterparty: null, registry: null, memo: null, work: null, ref: 'tr-2', via: 'exchange' })])
    const [first, second] = w.findAll('tbody tr')
    expect(first.find('.ob-cp').text()).toContain('from Sandbox Beta')
    expect(first.find('.ob-cp').text()).toContain('sent 1 AVTA at a rate of 0.5, through the exchange')
    expect(second.find('.ob-cp').text()).toBe('through the exchange')
  })

  it('says that payments are missing when the ledger could not be read, over an empty list too', async () => {
    const w = await books([], { ledger_unread: true })
    expect(w.find('[data-testid="ob-ledger-unread"]').exists()).toBe(true)
    expect((await books([])).find('[data-testid="ob-ledger-unread"]').exists()).toBe(false)
  })
})

// 91-IN: the page counts the acts that may have moved units; the books are read again each time
describe('the org Books after an act on the page', () => {
  it('reads the statement again when told that units may have moved', async () => {
    h.get.mockReset()
    h.get.mockResolvedValue({ data: { rows: [], note: null } })
    const w = mount(OrgBooks, { props: { orgId: 'org-1', moved: 0 } })
    await flushPromises()
    expect(h.get).toHaveBeenCalledTimes(1)
    await w.setProps({ moved: 1 })
    await flushPromises()
    expect(h.get).toHaveBeenCalledTimes(2)
  })
})
