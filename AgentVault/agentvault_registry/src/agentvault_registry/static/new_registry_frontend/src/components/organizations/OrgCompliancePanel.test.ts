import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0673 73-P8: the COMPLIANCE tab of the organization dashboard (any member). It reads only once open, and once per organization; it names the registry's
 * switch for packs and says what each state means; it lists each rule with the packs that carry it and BOTH modes (the pack's own and the effective one, which
 * the frame's switch can lower); it shows the 30-day counts by rule and the holds (held until released, each with its approval); a failed read says so and
 * never reads as "nothing happened". It writes nothing and draws no control that would. BASE (V0672): the component does not exist.
 */
const h = vi.hoisted(() => ({ read: vi.fn(), reports: vi.fn(), envelope: vi.fn() }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: { getCompliancePack: h.read, getComplianceReports: h.reports, getComplianceReport: h.envelope },
}))

import OrgCompliancePanel from './OrgCompliancePanel.vue'

const ZERO = { would_hold: 0, held: 0, released: 0, would_refuse: 0, refused: 0 }
const VIEW = {
  org_id: 'org-s', frame_mode: 'shadow', active: true, window_days: 30,
  rules: [
    { rule: 'data_residency', packs: [{ pack: 'region', own_mode: 'shadow', effective_mode: 'shadow', values: { regions: ['EU'] } }] },
    { rule: 'retention', packs: [] },
    { rule: 'approval_thresholds', packs: [{ pack: 'board', own_mode: 'enforce', effective_mode: 'shadow', values: { payment_amount: 100, contract_amount: 1000 } }] },
    { rule: 'reporting', packs: [] },
  ],
  counts: { data_residency: { ...ZERO, would_refuse: 2 }, retention: { ...ZERO }, approval_thresholds: { ...ZERO, would_hold: 3, held: 1, released: 1 }, reporting: { ...ZERO } },
  holds: [
    { approval_id: 'apr_new', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/teg/transfer', at: '2026-11-22T20:00:00Z', status: 'held',
      released_at: null, act: { kind: 'payment', amount: '500', currency: 'AVT', threshold: '100' } },
    { approval_id: 'apr_old', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/contracts', at: '2026-11-20T10:00:00Z', status: 'released',
      released_at: '2026-11-20T11:00:00Z', act: { kind: 'contract', amount: '5000', currency: 'AVT', threshold: '1000' } },
  ],
}

const opts = { global: { stubs: { Icon: true } } }
const mountIt = (props = { orgId: 'org-s', active: true }) => mount(OrgCompliancePanel, { ...opts, props })

const LAST = { id: 41, pack: 'board', number: 3, interval_days: 30, period_start: '2026-10-23T00:00:00Z', period_end: '2026-11-22T00:00:00Z',
  settled_seq: 9120, digest: 'd'.repeat(64), created_at: '2026-11-22T00:05:00Z' }
const REPORTS: any = {
  org_id: 'org-s', frame_mode: 'shadow',
  packs: [
    { pack: 'board', mode: 'enforce', interval_days: 30, label: 'Quarterly review', last: LAST, state: 'current', due_at: '2026-12-22T00:00:00Z', overdue_at: '2027-01-21T00:00:00Z' },
    { pack: 'region', mode: 'shadow', interval_days: 7, label: null, last: null, state: 'shadow', due_at: null, overdue_at: null },
  ],
  reports: [LAST, { ...LAST, id: 38, number: 2, period_start: '2026-09-23T00:00:00Z', period_end: '2026-10-23T00:00:00Z', created_at: '2026-10-23T00:04:00Z' }],
}
const ENVELOPE = { envelope_version: 1, registry_spiffe_id: 'spiffe://x/registry', kind: 'compliance.pack.report', subject: 'org-s', digest: 'd'.repeat(64), report: { number: 3 }, signature: { alg: 'EdDSA' } }

describe('the COMPLIANCE tab', () => {
  beforeEach(() => {
    h.read.mockReset(); h.read.mockResolvedValue(VIEW)
    h.reports.mockReset(); h.reports.mockResolvedValue(REPORTS)
    h.envelope.mockReset(); h.envelope.mockResolvedValue(ENVELOPE)
  })

  it('reads nothing while closed, and once when opened (and once per organization)', async () => {
    const w = mountIt({ orgId: 'org-s', active: false })
    await flushPromises()
    expect(h.read).not.toHaveBeenCalled()
    await w.setProps({ active: true }); await flushPromises()
    expect(h.read).toHaveBeenCalledTimes(1)
    expect(h.read).toHaveBeenCalledWith('org-s')
    await w.setProps({ active: false }); await w.setProps({ active: true }); await flushPromises()
    expect(h.read).toHaveBeenCalledTimes(1)
    await w.setProps({ orgId: 'org-t' }); await flushPromises()
    expect(h.read).toHaveBeenCalledTimes(2)
  })

  it('names the registry\'s switch and what that state means', async () => {
    const w = mountIt(); await flushPromises()
    const sw = w.find('[data-testid="ocp-frame"]')
    expect(sw.attributes('data-mode')).toBe('shadow')
    expect(sw.text()).toMatch(/shadow/i)
    expect(sw.text()).toMatch(/nothing is held or refused/i)
    h.read.mockResolvedValue({ ...VIEW, frame_mode: 'off', active: false })
    const off = mountIt({ orgId: 'org-o', active: true }); await flushPromises()
    expect(off.find('[data-testid="ocp-frame"]').text()).toMatch(/off/i)
    expect(off.find('[data-testid="ocp-frame"]').text()).toMatch(/nothing below acts/i)
  })

  it('lists every rule with the packs that carry it, each with its own mode and its effective mode', async () => {
    const w = mountIt(); await flushPromises()
    expect(w.findAll('[data-testid^="ocp-rule-"]').map((e) => e.attributes('data-testid'))).toEqual([
      'ocp-rule-data_residency', 'ocp-rule-retention', 'ocp-rule-approval_thresholds', 'ocp-rule-reporting'])
    const hold = w.find('[data-testid="ocp-rule-approval_thresholds"]')
    const pack = hold.find('[data-testid="ocp-pack-board"]')
    expect(pack.text()).toContain('board')
    expect(pack.find('[data-testid="ocp-own"]').text()).toMatch(/enforce/i)
    expect(pack.find('[data-testid="ocp-effective"]').text()).toMatch(/shadow/i)       // the frame's shadow lowers the rule's enforce
    expect(pack.text()).toContain('payments above 100 need approval')          // V0674 74-W29: a phrase, not the server's field name
    expect(pack.text()).toContain('contracts above 1,000 need approval')
    expect(pack.text()).not.toMatch(/payment_amount|contract_amount/)
    expect(w.find('[data-testid="ocp-rule-retention"]').text()).toMatch(/no pack carries this rule/i)
  })

  it('every rule\'s values read as phrases: retention, reporting and residency too, and a threshold of 0 says every one needs approval', async () => {
    h.read.mockResolvedValue({ ...VIEW, rules: [
      { rule: 'data_residency', packs: [{ pack: 'region', own_mode: 'shadow', effective_mode: 'shadow', values: { regions: ['de', 'de-by'] } }] },
      { rule: 'retention', packs: [{ pack: 'keep', own_mode: 'shadow', effective_mode: 'shadow', values: { audit_log_days: 90, chat_message_days: 1 } }] },
      { rule: 'approval_thresholds', packs: [{ pack: 'all', own_mode: 'shadow', effective_mode: 'shadow', values: { payment_amount: 0, contract_amount: 0 } }] },
      { rule: 'reporting', packs: [{ pack: 'rep', own_mode: 'shadow', effective_mode: 'shadow', values: { interval_days: 30, label: 'Quarterly review' } }] },
    ] })
    const w = mountIt(); await flushPromises()
    const values = (rule: string) => w.find(`[data-testid="ocp-rule-${rule}"] .ocp-values`).text()
    expect(values('data_residency')).toBe('regions: DE, DE-BY')
    expect(values('retention')).toBe('audit log kept 90 days · chat messages kept 1 day')
    expect(values('approval_thresholds')).toBe('every payment needs approval · every contract needs approval')
    expect(values('reporting')).toBe('report every 30 days · label: Quarterly review')
  })

  it('a hold\'s kind reads as a word: a payment, a contract, a draw on the treasury', async () => {
    h.read.mockResolvedValue({ ...VIEW, holds: [...VIEW.holds,
      { approval_id: 'apr_draw', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/x', at: '2026-11-21T10:00:00Z', status: 'held', released_at: null, act: { kind: 'treasury_draw', amount: '7', currency: 'AVT', threshold: '1' } }] })
    const w = mountIt(); await flushPromises()
    const acts = w.findAll('[data-testid="ocp-hold"] .ocp-hold-act').map((e) => e.text())
    expect(acts).toEqual(['payment 500 AVT', 'contract 5000 AVT', 'treasury draw 7 AVT'])
    expect(acts.join(' ')).not.toContain('treasury_draw')
  })

  it('shows the thirty-day counts by rule', async () => {
    const w = mountIt(); await flushPromises()
    const row = w.find('[data-testid="ocp-counts-approval_thresholds"]')
    expect(row.find('[data-outcome="would_hold"]').text()).toBe('3')
    expect(row.find('[data-outcome="held"]').text()).toBe('1')
    expect(row.find('[data-outcome="released"]').text()).toBe('1')
    expect(w.find('[data-testid="ocp-counts-data_residency"] [data-outcome="would_refuse"]').text()).toBe('2')
    expect(w.find('[data-testid="ocp-counts"]').text()).toMatch(/30 days/)
  })

  it('lists the holds newest first, each held or released with its approval', async () => {
    const w = mountIt(); await flushPromises()
    const rows = w.findAll('[data-testid="ocp-hold"]')
    expect(rows.map((r) => r.attributes('data-approval'))).toEqual(['apr_new', 'apr_old'])
    expect(rows[0].attributes('data-status')).toBe('held')
    expect(rows[1].attributes('data-status')).toBe('released')
    expect(rows[0].text()).toContain('payment')
    expect(rows[0].text()).toContain('500 AVT')
    expect(rows[0].text()).toMatch(/held/i)
    expect(rows[1].text()).toMatch(/released/i)
  })

  it('says so when nothing was held, and when a pack-less organization has nothing to show', async () => {
    h.read.mockResolvedValue({ ...VIEW, holds: [] })
    const w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="ocp-no-holds"]').exists()).toBe(true)
    expect(w.findAll('[data-testid="ocp-hold"]')).toHaveLength(0)
  })

  it('shows a failed read as a failed read, never as an empty page', async () => {
    h.read.mockRejectedValue(new Error('boom'))
    const w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="ocp-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="ocp-no-holds"]').exists()).toBe(false)
    expect(w.find('[data-testid^="ocp-rule-"]').exists()).toBe(false)
  })

  it('draws no control that writes', async () => {
    const w = mountIt(); await flushPromises()
    expect(w.findAll('input, select, textarea')).toHaveLength(0)
    expect(w.findAll('button').every((b) => /try again|retry|download/i.test(b.text()))).toBe(true)   // a download is a read
  })
})

describe('the Reporting card (73-P8b)', () => {
  beforeEach(() => {
    h.read.mockReset(); h.read.mockResolvedValue(VIEW)
    h.reports.mockReset(); h.reports.mockResolvedValue(REPORTS)
    h.envelope.mockReset(); h.envelope.mockResolvedValue(ENVELOPE)
  })

  it('reads the reports with the page, once per organization, and never while closed', async () => {
    const w = mountIt({ orgId: 'org-s', active: false }); await flushPromises()
    expect(h.reports).not.toHaveBeenCalled()
    await w.setProps({ active: true }); await flushPromises()
    expect(h.reports).toHaveBeenCalledTimes(1)
    expect(h.reports).toHaveBeenCalledWith('org-s')
    await w.setProps({ active: false }); await w.setProps({ active: true }); await flushPromises()
    expect(h.reports).toHaveBeenCalledTimes(1)
  })

  it('shows each reporting pack with its mode, its interval and its state', async () => {
    const w = mountIt(); await flushPromises()
    const board = w.find('[data-testid="ocp-report-pack-board"]')
    expect(board.attributes('data-state')).toBe('current')
    expect(board.text()).toContain('Quarterly review')
    expect(board.text()).toMatch(/every 30 days/i)
    expect(board.find('[data-testid="ocp-report-state"]').text()).toMatch(/current/i)
    const region = w.find('[data-testid="ocp-report-pack-region"]')
    expect(region.attributes('data-state')).toBe('shadow')
    expect(region.text()).toMatch(/counted, nothing is written/i)
    expect(region.text()).toMatch(/no report yet/i)
  })

  it('shows the latest report\'s number, period and time, with a download for it', async () => {
    const w = mountIt(); await flushPromises()
    const last = w.find('[data-testid="ocp-report-pack-board"] [data-testid="ocp-report-last"]')
    expect(last.text()).toMatch(/report 3/i)
    expect(last.text()).toMatch(/2026/)
    expect(last.find('[data-testid="ocp-report-download"]').exists()).toBe(true)
  })

  it('warns only when a pack is overdue (current, due and shadow do not warn)', async () => {
    let w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="ocp-overdue"]').exists()).toBe(false)
    h.reports.mockResolvedValue({ ...REPORTS, packs: [{ ...REPORTS.packs[0], state: 'due' }, REPORTS.packs[1]] })
    w = mountIt({ orgId: 'org-d', active: true }); await flushPromises()
    expect(w.find('[data-testid="ocp-overdue"]').exists()).toBe(false)
    expect(w.find('[data-testid="ocp-report-pack-board"] [data-testid="ocp-report-state"]').text()).toMatch(/due/i)
    h.reports.mockResolvedValue({ ...REPORTS, packs: [{ ...REPORTS.packs[0], state: 'overdue' }, REPORTS.packs[1]] })
    w = mountIt({ orgId: 'org-o', active: true }); await flushPromises()
    const warn = w.find('[data-testid="ocp-overdue"]')
    expect(warn.exists()).toBe(true)
    expect(warn.text()).toMatch(/board/)
    expect(warn.text()).toMatch(/overdue/i)
    expect(warn.attributes('role')).toBe('status')
  })

  it('downloads the signed envelope exactly as the registry sent it', async () => {
    const created: Blob[] = []
    ;(URL as any).createObjectURL = vi.fn((b: Blob) => { created.push(b); return 'blob:x' })
    ;(URL as any).revokeObjectURL = vi.fn()
    const clicked: string[] = []
    const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { clicked.push(this.download) })
    const w = mountIt(); await flushPromises()
    await w.find('[data-testid="ocp-report-pack-board"] [data-testid="ocp-report-download"]').trigger('click'); await flushPromises()
    expect(h.envelope).toHaveBeenCalledWith('org-s', 41)
    expect(created).toHaveLength(1)
    expect(JSON.parse(await created[0].text())).toEqual(ENVELOPE)
    expect(clicked).toEqual(['compliance-report-board-3.json'])
    spy.mockRestore()
  })

  it('lists the reports, newest first, each with its own download', async () => {
    const w = mountIt(); await flushPromises()
    const rows = w.findAll('[data-testid="ocp-report-row"]')
    expect(rows.map((r) => r.attributes('data-report'))).toEqual(['41', '38'])
    expect(rows[1].text()).toMatch(/report 2/i)
    expect(rows.every((r) => r.find('[data-testid="ocp-report-download"]').exists())).toBe(true)
  })

  it('says a failed download failed, and a failed reports read in the card only (the page stays)', async () => {
    h.envelope.mockRejectedValue(new Error('boom'))
    const w = mountIt(); await flushPromises()
    await w.find('[data-testid="ocp-report-row"] [data-testid="ocp-report-download"]').trigger('click'); await flushPromises()
    expect(w.find('[data-testid="ocp-download-failed"]').exists()).toBe(true)
    h.reports.mockRejectedValue(new Error('boom'))
    const w2 = mountIt({ orgId: 'org-f', active: true }); await flushPromises()
    expect(w2.find('[data-testid="ocp-reports-failed"]').exists()).toBe(true)
    expect(w2.find('[data-testid="ocp-failed"]').exists()).toBe(false)               // the page itself still shows
    expect(w2.find('[data-testid="ocp-rule-approval_thresholds"]').exists()).toBe(true)
  })

  it('says nothing is reported while no pack has a reporting rule', async () => {
    h.reports.mockResolvedValue({ ...REPORTS, packs: [], reports: [] })
    const w = mountIt(); await flushPromises()
    expect(w.find('[data-testid="ocp-no-reporting"]').exists()).toBe(true)
    expect(w.findAll('[data-testid="ocp-report-row"]')).toHaveLength(0)
  })
})
