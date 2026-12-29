/**
 * V0690 90-HA on the phone's sheet for a task on another registry: the host's read says a failed test left it open, the sheet says until when and
 * takes the next delivery with its number; a delivery whose test fails at once is not called handed in.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: null as any, act: null as any }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: any[]) => h.get(...a), post: vi.fn() } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { crossRegistryAct: (...a: any[]) => h.act(...a) } }))

import PocketWorkSheet from './PocketWorkSheet.vue'

const ME = 'did:theprotocol:eu.test:clerk'
const AGAIN = { until: '2099-01-02T18:00:00Z', number: 2 }
const row = (state: string | null) => ({ order_id: 'gwo_there', host_key: 'alpha.test', host_registry: 'https://alpha.test', host_name: 'Alpha', partner: false,
  bidder_did: ME, price: '5', title: 'A task', state })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function sheet(state: string | null, order: Record<string, any>) {
  h.get = vi.fn().mockResolvedValue({ data: { order: { id: 'gwo_there', currency: 'ECU', ...order }, host_name: 'Alpha' } })
  const w = mount(PocketWorkSheet, { props: { row: row(state) as any, did: ME }, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}
async function handIn(w: any) {
  await tid(w, 'relayed-hand-text').setValue('the fixed one')
  await tid(w, 'relayed-hand-submit').trigger('click'); await flushPromises()
}

describe('a failed test on another registry, on the phone', () => {
  beforeEach(() => { h.act = vi.fn().mockResolvedValue({ ok: true }) })

  it('says until when and takes delivery 2', async () => {
    const w = await sheet('awarded', { status: 'submitted', hand_in_again: AGAIN })
    expect(tid(w, 'pe-work-says').text()).toMatch(/^The test failed\. Hand it in again by .+\.$/)
    await handIn(w)
    expect(h.act).toHaveBeenCalledWith({ target_registry_url: 'https://alpha.test', order_id: 'gwo_there', action: 'submit',
      deliverable: { text: 'the fixed one' }, delivery: 2 })
    expect(w.emitted('done')).toHaveLength(1)
  })

  it('keeps the worker it has not named to the same, in words that do not say it is theirs', async () => {
    const w = await sheet(null, { status: 'submitted', hand_in_again: AGAIN })
    expect(tid(w, 'pe-work-says').text()).toContain('The worker can hand in again until')
    expect(tid(w, 'relayed-hand-in').exists()).toBe(true)
  })

  it('a delivery whose test fails at once is not "handed in": what was typed stays and the date is said', async () => {
    h.act = vi.fn().mockResolvedValue({ ok: true, hand_in_again: AGAIN })
    const w = await sheet('awarded', { status: 'awarded' })
    await handIn(w)
    expect(h.act.mock.calls[0][0]).not.toHaveProperty('delivery')
    expect(tid(w, 'relayed-hand-note').text()).toMatch(/^The test failed\. Hand it in again by /)
    expect(tid(w, 'relayed-hand-done').exists()).toBe(false)
    expect((tid(w, 'relayed-hand-text').element as HTMLTextAreaElement).value).toBe('the fixed one')
    expect(w.emitted('done')).toBeUndefined()
  })

  it('without the offer a submitted task is handed in, as before', async () => {
    const w = await sheet('awarded', { status: 'submitted' })
    expect(tid(w, 'pe-work-says').text()).toBe('Handed in. It waits for the poster at Alpha.')
    expect(tid(w, 'relayed-hand-in').exists()).toBe(false)
  })
})
