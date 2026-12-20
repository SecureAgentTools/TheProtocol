/**
 * V0687 87-TG: the sentence an order shows about a worker on another network, over the registry's own answers (otherNetwork.fixture.ts).
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ locale: 'en' }))
vi.mock('@/services/appLocale', async (orig) => ({ ...(await orig<any>()), appLocale: () => h.locale }))

import OtherNetworkWork from './OtherNetworkWork.vue'
import { OPEN, PAID, RETURNED, SUBMITTED, WAITS } from '@/services/guild/otherNetwork.fixture'

const shown = (read: { order: any; events: any[] }) => mount(OtherNetworkWork, { props: { order: read.order, events: read.events } })
afterEach(() => { h.locale = 'en' })

describe('an order whose worker is on another network', () => {
  it('says how the worker is paid and what is kept for it there', () => {
    const w = shown(SUBMITTED)
    expect(w.text().replace(/\s+/g, ' ')).toBe('The worker is on another network (partner.example.net) and is paid in its unit, at the rate on the day of the payment. '
      + 'Room kept there for the payment: 5.25 BCU.')
    expect(w.find('[data-testid="other-network-waits"]').exists()).toBe(false)
  })

  it('writes the amount as the reader does, and names none when the award does not', () => {
    h.locale = 'de'
    expect(shown(SUBMITTED).text()).toContain('5,25 BCU')
    const bare = shown({ order: SUBMITTED.order, events: [] })
    expect(bare.find('[data-testid="other-network-pay"]').text()).toMatch(/at the rate on the day of the payment\.$/)
  })

  it('says who ends the order and why, in place of how the worker is paid', () => {
    const w = shown(WAITS)
    const said = w.find('[data-testid="other-network-waits"]')
    expect(said.attributes('role')).toBe('note')
    expect(said.text()).toBe('An administrator of this registry ends this order: the room kept for it has ended (closed by the ledger of pframe.example.net: the treaty with its frame has ended here). '
      + 'Until then the bounty stays in escrow.')
    expect(w.find('[data-testid="other-network-pay"]').exists()).toBe(false)
  })

  it.each([['an open order', OPEN], ['an order whose bounty went back', RETURNED], ['a paid order', PAID]])('says nothing of %s', (_n, read) => {
    expect(shown(read).text()).toBe('')
  })
})
