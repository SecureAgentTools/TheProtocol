/**
 * §FESUITE (V0577): an open work order's detail (its bids) that could not be read said "No open bids yet."; it now
 * says the read failed, and Try again reads it.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({
  org: { listOrgWorkOrders: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
  guild: { detail: vi.fn() } as Record<string, ReturnType<typeof vi.fn>>,
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.org }))
vi.mock('@/services/api/guild', () => ({ guildApi: h.guild }))

import OrgWorkOrders from './OrgWorkOrders.vue'
import { OPEN } from '@/services/guild/otherNetwork.fixture'

describe('an org work order whose detail could not be read', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [{ id: 'o1', title: 'Index the ledger', status: 'open', bounty: '5', currency: 'ECU', bid_count: 2 }] })
  })

  it('says the read failed (not "No open bids yet."), and Try again reads it', async () => {
    h.guild.detail.mockRejectedValue(new Error('502'))
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await w.find('[data-testid="owo-row-o1"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="read-failed"]').exists(), 'the detail says its read failed').toBe(true)
    expect(w.text()).not.toContain('No open bids yet.')

    h.guild.detail.mockResolvedValue({ order: { id: 'o1', status: 'open', bounty: '5', currency: 'ECU' }, bids: [{ id: 1, status: 'open', bidder_did: 'did:theprotocol:x', price: '4' }] })
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="read-failed"]').exists()).toBe(false)
    expect(w.find('[data-testid="bss-choose-1"]').exists(), 'the bid that was read is offered').toBe(true)
  })
})

describe('a bid from another network (V0687 87-TG)', () => {
  it('names the bidder\'s network, and no other bidder\'s', async () => {
    setActivePinia(createPinia())
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [{ ...OPEN.order, bid_count: 2 }] })
    h.guild.detail.mockResolvedValue({ ...OPEN, bids: [OPEN.bids[0], { ...OPEN.bids[1], home_registry_url: null, home_root: null }] })
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await w.find(`[data-testid="owo-row-${OPEN.order.id}"]`).trigger('click')
    await flushPromises()
    const who = w.findAll('.bss-name').map((x) => x.text())
    expect(who[0]).toContain(', on another network (partner.example.net)')
    expect(who[1]).not.toContain('network')
  })
})

describe('a newer delivery than the one shown (90-HA)', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('a 409 reads the order again, so the next accept names the delivery that stands, and keeps the sentence', async () => {
    const at = (delivery_no: number) => ({ order: { id: 'o2', title: 'Ledger', status: 'submitted', delivery_no, deliverable: { note: 'done' } }, bids: [] })
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [{ id: 'o2', title: 'Ledger', status: 'submitted', bounty: '5', currency: 'ECU', bid_count: 1 }] })
    h.guild.detail.mockReset().mockResolvedValueOnce(at(1)).mockResolvedValue(at(2))
    const refused = Object.assign(new Error('A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.'), { status: 409, detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' })
    h.org.verifyOrgWorkOrder = vi.fn().mockRejectedValueOnce(refused).mockResolvedValue({ status: 'settled' })
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await w.find('[data-testid="owo-row-o2"]').trigger('click'); await flushPromises()
    const accept = async () => {      // 90-GD: what stars are for, then the question, then the act
      await w.get('[data-testid="owo-accept"]').trigger('click')
      await w.get('[data-testid="owo-accept"]').trigger('click')
      await w.get('[data-testid="owo-ask-yes"]').trigger('click'); await flushPromises()
    }
    await accept()
    expect(h.org.verifyOrgWorkOrder.mock.calls[0][2].delivery).toBe(1)
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(w.get('[data-testid="owo-act-err"]').text()).toContain('A newer delivery came at 10:00 UTC.')
    await accept()
    expect(h.org.verifyOrgWorkOrder.mock.calls[1][2].delivery).toBe(2)
  })

  it('a "no" names the delivery it answers too', async () => {
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [{ id: 'o2', title: 'Ledger', status: 'submitted', bounty: '5', currency: 'ECU', bid_count: 1 }] })
    h.guild.detail.mockReset().mockResolvedValue({ order: { id: 'o2', title: 'Ledger', status: 'submitted', delivery_no: 3, deliverable: { note: 'done' } }, bids: [] })
    h.org.verifyOrgWorkOrder = vi.fn().mockResolvedValue({ status: 'disputed' })
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await w.find('[data-testid="owo-row-o2"]').trigger('click'); await flushPromises()
    await w.get('[data-testid="owo-reject"]').trigger('click')
    await w.get('[data-testid="owo-reject-text"]').setValue('not what was asked')
    await w.get('[data-testid="owo-reject-send"]').trigger('click'); await flushPromises()
    expect(h.org.verifyOrgWorkOrder.mock.calls[0][2]).toMatchObject({ accept: false, feedback: 'not what was asked', delivery: 3 })
  })
})

// 91-IN: an act in a row can move units out of or back into the account shown above the list, and so can a posted order
describe('after an act the page is told that units may have moved', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.org.listOrgWorkOrders.mockResolvedValue({ orders: [{ ...OPEN.order, bid_count: 2 }] })
    h.guild.detail.mockResolvedValue(OPEN)
  })
  const post = async (w: any) => {
    await w.find('[data-testid="owo-post-door"]').trigger('click')
    const fields = w.findAll('.owo-form input')
    await fields[0].setValue('Paint the sign')
    await w.find('.owo-form input[type="number"]').setValue('6')
    await again(w)
  }
  const again = async (w: any) => { await w.find('[data-testid="owo-submit"]').trigger('click'); await flushPromises() }

  it('an act in an open row says so', async () => {
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await w.find(`[data-testid="owo-row-${OPEN.order.id}"]`).trigger('click')
    await flushPromises()
    expect(w.emitted('units-moved')).toBeUndefined()
    w.findComponent({ name: 'OrgWorkOrderDetail' }).vm.$emit('changed')
    await flushPromises()
    expect(w.emitted('units-moved')).toHaveLength(1)
  })

  it('a posted order says so, and one whose answer was lost says so too; a refused one does not', async () => {
    h.org.postOrgWorkOrder = vi.fn().mockRejectedValueOnce(Object.assign(new AxiosError('no'), { response: { status: 400, data: { detail: 'no' } } }))
      .mockRejectedValueOnce(new AxiosError('Network Error', 'ERR_NETWORK')).mockResolvedValue({ id: 'o9' })
    const w = mount(OrgWorkOrders, { props: { orgId: 'org-1', canManage: true } })
    await flushPromises()
    await post(w)
    expect(h.org.postOrgWorkOrder).toHaveBeenCalledTimes(1)
    expect(w.emitted('units-moved'), 'refused: nothing moved').toBeUndefined()
    await again(w)
    expect(w.emitted('units-moved'), 'lost answer: it may have moved').toHaveLength(1)
    await again(w)
    expect(w.emitted('units-moved')).toHaveLength(2)
  })
})
