import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-SM: the event store answers forensic search, trace and scan only to its own frame's services, so on an
 * operator (whose store is its parent frame's) the registry answers the store's 403 with one sentence and `refused`
 * (routers/admin_health.py, _forensics_failure). The tabs showed "0 events" with "eventstore 403" over "No events match
 * in this window.", or a failed read with Try again; they now say the sentence alone. A refusal is an answer: the chain
 * asks once, with no retries and no walk back through older windows.
 */
const SENTENCE = "This registry's event store answers forensic search, trace and scan only to its own frame's "
  + "services, so an operator's forensics run on its parent frame's console."
const refused = () => ({ events: [], count: 0, frame: 'sandboxalpha', error: SENTENCE, refused: true })

const h = vi.hoisted(() => ({ frameGet: vi.fn(), get: vi.fn() }))
vi.mock('@/composables/useAdminFrames', () => ({
  useAdminFrames: () => ({ frameGet: h.frameGet, resolveOption: () => ({ label: 'EU', frameParam: 'local' }) }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), put: vi.fn() } }))

import TraceTab from './TraceTab.vue'
import QueryTab from './QueryTab.vue'
import { fetchAggregateChain } from '@/services/api/eventChain'

const opts = { props: { frame: 'local' as any }, global: { stubs: { Icon: true, JsonViewer: true, RouterLink: true } } }

async function trace(mode: 'txid' | 'aggregate', anchor: string) {
  const w = mount(TraceTab, opts)
  await w.find('select').setValue(mode)
  await w.find('input').setValue(anchor)
  await w.find('button.lft-btn').trigger('click')
  await flushPromises()
  return w
}

describe("the forensics tabs name the store's refusal in one sentence", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.frameGet.mockReset()
    h.get.mockReset()
  })

  it('Query: the sentence alone; no count, no "No events match", no Try again', async () => {
    h.frameGet.mockResolvedValueOnce(refused())
    const w = mount(QueryTab, opts)
    await w.find('button.lfq-btn').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="lfq-refused"]').text()).toBe(SENTENCE)
    expect(w.find('.lfq-summary').exists()).toBe(false)
    expect(w.text()).not.toContain('No events match in this window.')
    expect(w.text()).not.toContain('eventstore 403')
    expect(w.find('[data-read-failed]').exists()).toBe(false)
    w.unmount()
  })

  it('Query: an answered empty search still counts 0 and says none (the control)', async () => {
    h.frameGet.mockResolvedValueOnce({ events: [], count: 0 })
    const w = mount(QueryTab, opts)
    await w.find('button.lfq-btn').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="lfq-refused"]').exists()).toBe(false)
    expect(w.find('.lfq-summary').text()).toContain('0 events')
    expect(w.text()).toContain('No events match in this window.')
    w.unmount()
  })

  it('Trace by transaction: the sentence alone; not "No events for", no Try again, no error line', async () => {
    h.frameGet.mockResolvedValueOnce(refused())
    const w = await trace('txid', 'tx-123')
    expect(w.find('[data-testid="lft-refused"]').text()).toBe(SENTENCE)
    expect(w.text()).not.toContain('No events for')
    expect(w.find('[data-read-failed]').exists()).toBe(false)
    expect(w.find('.lft-error').exists()).toBe(false)
    w.unmount()
  })

  it('Trace by aggregate: asked once, the sentence alone', async () => {
    h.frameGet.mockResolvedValue(refused())
    const w = await trace('aggregate', 'did:theprotocol:someone')
    expect(w.find('[data-testid="lft-refused"]').text()).toBe(SENTENCE)
    expect(h.frameGet).toHaveBeenCalledTimes(1)
    expect(w.text()).not.toContain('No events for')
    expect(w.find('[data-read-failed]').exists()).toBe(false)
    w.unmount()
  })

  it('Trace: a refusal does not outlive the next answer', async () => {
    h.frameGet.mockResolvedValueOnce(refused())
    const w = await trace('txid', 'tx-123')
    expect(w.find('[data-testid="lft-refused"]').exists()).toBe(true)
    h.frameGet.mockResolvedValueOnce({ events: [], count: 0 })
    await w.find('button.lft-btn').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="lft-refused"]').exists()).toBe(false)
    expect(w.text()).toContain('No events for')
    w.unmount()
  })

  it('the chain stops at a refused page: no retry, no older window', async () => {
    const fetchPage = vi.fn().mockResolvedValue(refused())
    const r = await fetchAggregateChain(fetchPage, 'did:theprotocol:someone')
    expect(r.refused).toBe(true)
    expect(r.error).toBe(SENTENCE)
    expect(r.events).toEqual([])
    expect(fetchPage).toHaveBeenCalledTimes(1)
  })
})
