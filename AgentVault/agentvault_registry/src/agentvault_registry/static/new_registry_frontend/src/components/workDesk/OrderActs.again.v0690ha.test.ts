/**
 * V0690 90-HA in the desk's side pane (90-GD): a failed test leaves the order open for another delivery, every answer names the delivery it looked
 * at, and a 409 reads the order again without losing the sentence.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const POSTER = 'did:theprotocol:eu.test:halden'
const WORKER = 'did:theprotocol:eu.test:clerk'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any>, acting: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: h.guild }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: h.acting }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))

import OrderActs from './OrderActs.vue'

const AGAIN = { until: '2099-01-02T18:00:00Z', number: 2 }
const read = (over: Record<string, any> = {}) => ({
  order: { id: 'gwo_1', title: 'A task', status: 'submitted', bounty: '20', currency: 'ECU', poster_did: POSTER, worker_did: WORKER, delivery_no: 1,
    deliverable: { text: 'first' }, ...over },
  bids: [], events: [], names: {},
})
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const pane = (r: any) => mount(OrderActs, { props: { read: r, nameOf: () => 'Harbor Clerk' }, global: { stubs: { Icon: true } } })
async function accept(w: any) {
  await tid(w, 'wdp-accept').trigger('click')
  await tid(w, 'wdp-accept').trigger('click')
  await tid(w, 'wdp-ask-yes').trigger('click'); await flushPromises()
}

describe('the side pane after a failed test', () => {
  beforeEach(() => {
    h.acting = { did: WORKER, name: 'Harbor Clerk' }
    Object.assign(h.guild, { verify: vi.fn().mockResolvedValue({}), submitWork: vi.fn().mockResolvedValue({}) })
  })

  it('asks the worker to hand it in again, and the hand-in names delivery 2', async () => {
    const w = pane(read({ hand_in_again: AGAIN }))
    expect(tid(w, 'wdp-hand-again').text()).toMatch(/^The test failed\. Hand it in again by .+\.$/)
    await tid(w, 'wdp-submit-text').setValue('the fixed one')
    await tid(w, 'wdp-submit').trigger('click'); await flushPromises()
    expect(h.guild.submitWork).toHaveBeenCalledWith('gwo_1', { text: 'the fixed one' }, 2)
  })

  it('tells the poster until when, and an accept names the delivery that stands', async () => {
    h.acting = { did: POSTER, name: 'Halden' }
    const w = pane(read({ hand_in_again: AGAIN }))
    expect(tid(w, 'wdp-hand-again').text()).toContain('The worker can hand in again until')
    expect(tid(w, 'wdp-submit').exists()).toBe(false)
    await accept(w)
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', true, undefined, undefined, 1)
  })

  it('a 409 asks for the order again, keeps the sentence, and the desk list is not told', async () => {
    h.acting = { did: POSTER, name: 'Halden' }
    h.guild.verify.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC.' } } }))
    const w = pane(read())
    await accept(w)
    expect(w.emitted('stale')).toHaveLength(1)
    expect(w.emitted('acted')).toBeUndefined()
    await w.setProps({ read: read({ status: 'cancelled' }) })     // what lies there now offers nothing more
    expect(tid(w, 'wdp-order-act-error').text()).toContain('A newer delivery came at 10:00 UTC.')
  })

  it('a refusal that is no conflict asks for nothing', async () => {
    h.acting = { did: POSTER, name: 'Halden' }
    h.guild.verify.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 403, data: { detail: 'Not yours to verify' } } }))
    const w = pane(read())
    await accept(w)
    expect(w.emitted('stale')).toBeUndefined()
  })

  it('says nothing about a second delivery for a first one whose test did not fail', () => {
    const w = pane(read({ status: 'awarded', delivery_no: null, deliverable: null }))
    expect(tid(w, 'wdp-hand-again').exists()).toBe(false)
  })
})
