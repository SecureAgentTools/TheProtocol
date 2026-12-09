import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-SW: the findings inbox shows the swarm scanner's findings with their evidence and lets a person decide.
 * A finding opens a drawer with what the scanner saw (the payers or the chain, the account, the window) and a link to the
 * agent on the Enforcement page, where a person may hold its funds; resolve, dismiss and open again write the decision
 * with a note and read the inbox again; a refusal is shown in the registry's words. The swarm scanner says it runs in
 * shadow, or that its last cycle failed; its findings stay listed while the rail scanner is off. The accounts it leaves
 * out are read only when their panel opens, and are added and removed there.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), del: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post, delete: h.del } }))

import FindingsTab from './FindingsTab.vue'

const opts = { global: { stubs: { Icon: true } } }
const SINK = 'did:theprotocol:sbx.test:sink-1'
const swarm = (over: Record<string, unknown> = {}) => ({ mode: 'shadow', enabled: true, vitals_read: true, last_outcome: 'ok',
  last_cycle_at: '2026-12-08T02:00:00Z', last_success_at: '2026-12-08T02:00:00Z', last_error: null, ...over })
const scanner = (over: Record<string, unknown> = {}) => ({ enabled: true, vitals_read: true, last_outcome: 'ok',
  last_cycle_at: '2026-12-08T02:00:00Z', last_success_at: '2026-12-08T02:00:00Z', last_error: null, ...over })
const fanin = (over: Record<string, unknown> = {}) => ({
  finding_key: `swarm:fanin:${SINK}`, source: 'swarm', detector: 'fanin', detector_version: 1, severity: 'high',
  title: 'Many small payments into one account', detail: '60 accounts of 3 owners paid one account', count: 60,
  status: 'open', subject: SINK, window_seconds: 900, first_payment_at: '2026-12-08T01:50:00Z',
  evidence: { payers: 60, owners: 3, new_payers: 60, payments: 60, middle_amount: '0.01', small_amount: '0.05',
    payers_sample: [{ payer: 'did:theprotocol:sbx.test:p0', owner: 7001, new: 'new', first_at: '2026-12-08T01:50:00Z', amount: '0.01' }] },
  ...over,
})
const peel = () => ({
  finding_key: 'swarm:peel:did:theprotocol:sbx.test:c0', source: 'swarm', detector: 'peel', detector_version: 1, severity: 'warn',
  title: 'Fast pass-through chain', count: 4, status: 'open', subject: 'did:theprotocol:sbx.test:c0', window_seconds: 900,
  evidence: { hops: 4, seconds: 60, first_amount: '500', last_amount: '470', search_cut_short: true, chain: [
    { payer: 'did:theprotocol:sbx.test:c0', payee: 'did:theprotocol:sbx.test:c1', amount: '500', at: '2026-12-08T01:59:00Z' },
    { payer: 'did:theprotocol:sbx.test:c3', payee: 'did:theprotocol:sbx-b.test:far', amount: '470', at: '2026-12-08T01:59:40Z',
      fx_swap: 'swap-9', amount_out: '465.3', unit_out: 'SBXB' },
  ] },
})
const inbox = (findings: unknown[], over: Record<string, unknown> = {}) => ({ data: { findings, count: findings.length,
  scanner_inactive: false, scanner_failing: false, scanner: scanner(), swarm: swarm(), swarm_failing: false, ...over } })

describe('the findings inbox shows the swarm scanner and a person decides', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.get.mockReset(); h.post.mockReset(); h.del.mockReset()
  })

  it('a finding opens its evidence: the payers, the window, and a link to hold the account on Enforcement', async () => {
    h.get.mockResolvedValueOnce(inbox([fanin()]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.find('[data-testid="lff-drawer"]').exists()).toBe(false)
    await w.find('[data-testid="lff-details"]').trigger('click')
    const d = w.find('[data-testid="lff-drawer"]')
    expect(d.exists()).toBe(true)
    expect(d.text()).toContain(SINK)
    expect(d.text()).toContain('15 min')
    expect(d.text()).toContain('new payers 60')
    expect(w.find('[data-testid="lff-payers"]').text()).toContain('did:theprotocol:sbx.test:p0')
    expect(w.find('[data-testid="lff-hold-link"]').attributes('href')).toBe(`#/admin/enforcement?did=${encodeURIComponent(SINK)}`)
    w.unmount()
  })

  it('a chain shows its hops, the FX hop and that its search stopped at its budget', async () => {
    h.get.mockResolvedValueOnce(inbox([peel()]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    await w.find('[data-testid="lff-details"]').trigger('click')
    const rows = w.find('[data-testid="lff-chain"]').findAll('tbody tr')
    expect(rows.length).toBe(2)
    expect(rows[1].text()).toContain('465.3 SBXB')
    expect(w.find('[data-testid="lff-drawer"]').text()).toContain('stopped at its budget')
    w.unmount()
  })

  it('resolve writes the decision with the note and reads the inbox again under the filter on screen', async () => {
    h.get.mockResolvedValueOnce(inbox([fanin()]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    await w.find('[data-testid="lff-details"]').trigger('click')
    await w.find('[data-testid="lff-note"]').setValue('a payroll run, checked with the owner')
    h.post.mockResolvedValueOnce({ data: { finding_key: `swarm:fanin:${SINK}`, status: 'resolved' } })
    h.get.mockResolvedValueOnce(inbox([]))
    await w.find('[data-testid="lff-resolve"]').trigger('click')
    await flushPromises()
    expect(h.post).toHaveBeenCalledWith(`/admin/forensics/findings/${encodeURIComponent(`swarm:fanin:${SINK}`)}/state`,
      { state: 'resolved', note: 'a payroll run, checked with the owner' })
    expect(h.get.mock.calls[h.get.mock.calls.length - 1]?.[1]).toEqual({ params: { status: 'open' } })
    w.unmount()
  })

  it('a refused decision is shown in the registry\'s words and the finding stays', async () => {
    h.get.mockResolvedValueOnce(inbox([fanin()]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    h.post.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 404'),
      { response: { status: 404, data: { detail: 'no finding has that key' } } }))
    await w.find('[data-testid="lff-dismiss"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="lff-decide-error"]').text()).toBe('no finding has that key')
    expect(w.text()).toContain('Many small payments into one account')
    expect(h.get).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('a resolved or dismissed finding can be opened again, and carries no ack', async () => {
    h.get.mockResolvedValueOnce(inbox([fanin({ status: 'dismissed', resolved_by: 'admin@test', note: 'checked' })]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.find('button.lff-ack').exists()).toBe(false)
    expect(w.find('[data-testid="lff-resolve"]').exists()).toBe(false)
    h.post.mockResolvedValueOnce({ data: {} })
    h.get.mockResolvedValueOnce(inbox([]))
    await w.find('[data-testid="lff-reopen"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls[0][1]).toEqual({ state: 'open' })
    w.unmount()
  })

  it('the swarm scanner says it runs in shadow; a failing one names its error and its empty inbox carries no check', async () => {
    h.get.mockResolvedValueOnce(inbox([]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.find('[data-testid="lff-swarm-on"]').text()).toContain('acts on no account')
    expect(w.find('.lff-empty icon-stub').attributes('name')).toBe('check')
    w.unmount()
    h.get.mockResolvedValueOnce(inbox([], { swarm: swarm({ last_outcome: 'error', last_success_at: null,
      last_error: "could not read: the store's export of TokensTransferred: ConnectError: refused" }), swarm_failing: true }))
    const w2 = mount(FindingsTab, opts)
    await flushPromises()
    const n = w2.find('[data-testid="lff-swarm-failing"]')
    expect(n.text()).toContain('Swarm scanner failing.')
    expect(n.text()).toContain('ConnectError: refused')
    expect(n.text()).toContain('Last complete cycle: none recorded.')
    expect(w2.find('[data-testid="lff-swarm-on"]').exists()).toBe(false)
    expect(w2.find('.lff-empty').text()).toContain('in what the scanner could read')
    expect(w2.find('.lff-empty icon-stub').exists()).toBe(false)
    w2.unmount()
  })

  it('swarm findings stay listed while the rail scanner is off; with both off the inbox claims nothing', async () => {
    h.get.mockResolvedValueOnce(inbox([fanin()], { scanner_inactive: true, scanner: scanner({ enabled: false, last_outcome: null }) }))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(w.text()).toContain('Scanner inactive')
    expect(w.text()).toContain('Many small payments into one account')
    w.unmount()
    h.get.mockResolvedValueOnce(inbox([], { scanner_inactive: true, scanner: scanner({ enabled: false, last_outcome: null }),
      swarm: swarm({ mode: 'off', enabled: false, last_outcome: null }) }))
    const w2 = mount(FindingsTab, opts)
    await flushPromises()
    expect(w2.text()).toContain('Scanner inactive')
    expect(w2.find('.lff-empty').exists()).toBe(false)
    expect(w2.find('[data-testid="lff-swarm-on"]').exists()).toBe(false)
    expect(w2.find('[data-testid="lff-ex-toggle"]').exists()).toBe(false)
    w2.unmount()
  })

  it('the accounts left out are read only when their panel opens, and are added and counted again there', async () => {
    h.get.mockResolvedValueOnce(inbox([]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    expect(h.get).toHaveBeenCalledTimes(1)
    h.get.mockResolvedValueOnce({ data: { exclusions: [{ id: 4, kind: 'developer', value: '681', reason: 'the simulator', created_by: 'admin@test' }], count: 1 } })
    await w.find('[data-testid="lff-ex-toggle"]').trigger('click')
    await flushPromises()
    expect(h.get.mock.calls[1][0]).toBe('/admin/forensics/swarm/exclusions')
    expect(w.find('[data-testid="lff-ex"]').text()).toContain('the simulator')
    await w.find('[data-testid="lff-ex-value"]').setValue('did:theprotocol:sbx.test:payroll')
    await w.find('[data-testid="lff-ex-reason"]').setValue('the payroll agent')
    h.post.mockResolvedValueOnce({ data: { id: 5 } })
    h.get.mockResolvedValueOnce({ data: { exclusions: [], count: 0 } })
    await w.find('[data-testid="lff-ex-add"]').trigger('click')
    await flushPromises()
    expect(h.post).toHaveBeenCalledWith('/admin/forensics/swarm/exclusions',
      { kind: 'agent', value: 'did:theprotocol:sbx.test:payroll', reason: 'the payroll agent' })
    h.get.mockResolvedValueOnce({ data: { exclusions: [{ id: 4, kind: 'developer', value: '681', reason: 'the simulator' }], count: 1 } })
    await w.find('[data-testid="lff-ex-toggle"]').trigger('click')
    await w.find('[data-testid="lff-ex-toggle"]').trigger('click')
    await flushPromises()
    h.del.mockResolvedValueOnce({ data: {} })
    h.get.mockResolvedValueOnce({ data: { exclusions: [], count: 0 } })
    await w.findAll('.lff-ex-row button')[0].trigger('click')
    await flushPromises()
    expect(h.del).toHaveBeenCalledWith('/admin/forensics/swarm/exclusions/4')
    expect(w.find('[data-testid="lff-ex"]').text()).toContain('None.')
    w.unmount()
  })

  it('an exclusion the registry refuses says why', async () => {
    h.get.mockResolvedValueOnce(inbox([]))
    const w = mount(FindingsTab, opts)
    await flushPromises()
    h.get.mockResolvedValueOnce({ data: { exclusions: [], count: 0 } })
    await w.find('[data-testid="lff-ex-toggle"]').trigger('click')
    await flushPromises()
    await w.find('[data-testid="lff-ex-value"]').setValue('not-a-did')
    await w.find('[data-testid="lff-ex-reason"]').setValue('x')
    h.post.mockRejectedValueOnce(Object.assign(new Error('422'), { response: { status: 422, data: { detail: 'an agent is named by its DID' } } }))
    await w.find('[data-testid="lff-ex-add"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="lff-ex-error"]').text()).toBe('an agent is named by its DID')
    w.unmount()
  })
})
