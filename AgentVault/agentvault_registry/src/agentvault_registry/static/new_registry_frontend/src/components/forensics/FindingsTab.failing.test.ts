import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-S3 (F8): Ledger Forensics' Open Findings inbox says when its scanner is failing. The scanner skipped a source
 * it could not read and carried on, so an empty inbox read "No open findings." with a check even when the scanner had
 * read nothing. The findings read now carries the scanner's state from the worker vitals (`scanner_failing`, and
 * `scanner` with the last error and the last complete cycle); the inbox names the failure and its empty list no longer
 * carries the check. RED on F7 (053806d02): the inbox has no failing notice and shows the check. Controls: a scanner whose
 * last cycle was clean shows the check and no notice; a scanner that is off shows "Scanner inactive" and no notice.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post } }))

import FindingsTab from './FindingsTab.vue'

const opts = { global: { stubs: { Icon: true } } }
const scanner = (over: Record<string, unknown> = {}) => ({
  enabled: true, vitals_read: true, last_outcome: 'ok', last_cycle_at: '2026-12-05T03:10:00Z',
  last_success_at: '2026-12-05T03:10:00Z', last_error: null, ...over,
})

describe('the findings inbox says when its scanner is failing', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.get.mockReset()
    h.post.mockReset()
  })

  it('a failing scanner: the notice names the error and the empty list carries no check', async () => {
    h.get.mockResolvedValueOnce({ data: { findings: [], count: 0, scanner_inactive: false, scanner_failing: true,
      scanner: scanner({ last_outcome: 'error', last_success_at: null, last_error: 'could not read: store scan answered 503' }) } })
    const w = mount(FindingsTab, opts)
    await flushPromises()
    const notice = w.find('[data-testid="lff-failing"]')
    expect(notice.exists()).toBe(true)
    expect(notice.text()).toContain('Scanner failing.')
    expect(notice.text()).toContain('could not read: store scan answered 503')
    expect(notice.text()).toContain('Last complete cycle: none recorded.')
    expect(w.find('.lff-empty').text()).toContain('in what the scanner could read')
    expect(w.find('.lff-empty icon-stub').exists()).toBe(false)
    w.unmount()
  })

  it('control: a scanner whose last cycle was clean shows the check and no notice', async () => {
    h.get.mockResolvedValueOnce({ data: { findings: [], count: 0, scanner_inactive: false, scanner_failing: false, scanner: scanner() } })
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.find('[data-testid="lff-failing"]').exists()).toBe(false)
    expect(w.find('.lff-empty').text()).toContain('No open findings.')
    expect(w.find('.lff-empty icon-stub').attributes('name')).toBe('check')
    w.unmount()
  })

  it('control: a scanner that is off reads as inactive, with no failing notice', async () => {
    h.get.mockResolvedValueOnce({ data: { findings: [], count: 0, scanner_inactive: true, scanner_failing: false,
      scanner: scanner({ enabled: false, last_outcome: null, last_success_at: null }) } })
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.text()).toContain('Scanner inactive')
    expect(w.find('[data-testid="lff-failing"]').exists()).toBe(false)
    w.unmount()
  })
})
