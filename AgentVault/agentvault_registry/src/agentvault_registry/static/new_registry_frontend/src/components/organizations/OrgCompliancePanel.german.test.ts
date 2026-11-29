import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import de from '@/i18n/locales/de.json'

/**
 * V0674 74-W29: the Compliance tab in German. The panel's translator is the REAL German bundle (a key it lacks falls back to the English fallback, which the test then sees), so what the
 * tab prints for a rule's values and a hold's kind is held to be German: no snake_case field name, no English phrase. The mapping itself is held to both bundles in
 * services/organizations/packWords.test.ts.
 */
const flat = (o: any, p = ''): Record<string, string> => Object.entries(o).reduce((a, [k, v]) => (typeof v === 'object' && v ? { ...a, ...flat(v, p ? `${p}.${k}` : k) } : { ...a, [p ? `${p}.${k}` : k]: String(v) }), {})
const DE = flat(de)
vi.mock('@/composables/useI18n', () => {
  const fill = (s: string, p: Record<string, unknown> = {}) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (k: string, fb: string) => DE[k] ?? fb, tp: (k: string, fb: string, p: Record<string, unknown>) => fill(DE[k] ?? fb, p), locale: { value: 'de' } }) }
})
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'de' }))
const h = vi.hoisted(() => ({ read: vi.fn(), reports: vi.fn() }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { getCompliancePack: h.read, getComplianceReports: h.reports, getComplianceReport: vi.fn() } }))

import OrgCompliancePanel from './OrgCompliancePanel.vue'

const ZERO = { would_hold: 0, held: 0, released: 0, would_refuse: 0, refused: 0 }
const VIEW = {
  org_id: 'org-s', frame_mode: 'shadow', active: true, window_days: 30,
  rules: [
    { rule: 'data_residency', packs: [{ pack: 'region', own_mode: 'shadow', effective_mode: 'shadow', values: { regions: ['de'] } }] },
    { rule: 'retention', packs: [{ pack: 'keep', own_mode: 'shadow', effective_mode: 'shadow', values: { audit_log_days: 90, chat_message_days: 30 } }] },
    { rule: 'approval_thresholds', packs: [{ pack: 'board', own_mode: 'enforce', effective_mode: 'shadow', values: { payment_amount: 100, contract_amount: 0 } }] },
    { rule: 'reporting', packs: [{ pack: 'rep', own_mode: 'shadow', effective_mode: 'shadow', values: { interval_days: 30 } }] },
  ],
  counts: { data_residency: { ...ZERO }, retention: { ...ZERO }, approval_thresholds: { ...ZERO, held: 2 }, reporting: { ...ZERO } },
  holds: [
    { approval_id: 'apr_1', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/teg/transfer', at: '2026-11-22T20:00:00Z', status: 'held', released_at: null, act: { kind: 'payment', amount: '500', currency: 'AVT' } },
    { approval_id: 'apr_2', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/contracts', at: '2026-11-21T20:00:00Z', status: 'held', released_at: null, act: { kind: 'contract', amount: '5', currency: 'AVT' } },
    { approval_id: 'apr_3', rule: 'approval_thresholds', pack: 'board', rail: 'POST /api/v1/x', at: '2026-11-20T20:00:00Z', status: 'held', released_at: null, act: { kind: 'treasury_draw', amount: '7', currency: 'AVT' } },
  ],
}

describe('the COMPLIANCE tab in German', () => {
  beforeEach(() => { h.read.mockReset().mockResolvedValue(VIEW); h.reports.mockReset().mockResolvedValue({ org_id: 'org-s', frame_mode: 'shadow', packs: [], reports: [] }) })

  it('prints a rule\'s values as German phrases, with no field name and no English phrase left', async () => {
    const w = mount(OrgCompliancePanel, { props: { orgId: 'org-s', active: true }, global: { stubs: { Icon: true } } })
    await flushPromises()
    const values = (rule: string) => w.find(`[data-testid="ocp-rule-${rule}"] .ocp-values`).text()
    expect(values('data_residency')).toBe('Regionen: DE')
    expect(values('retention')).toBe('Prüfprotokoll 90 Tage aufbewahrt · Chat-Nachrichten 30 Tage aufbewahrt')
    expect(values('approval_thresholds')).toBe('Zahlungen über 100 brauchen eine Freigabe · jeder Vertrag braucht eine Freigabe')
    expect(values('reporting')).toBe('Bericht alle 30 Tage')
    const all = ['data_residency', 'retention', 'approval_thresholds', 'reporting'].map(values).join(' ')
    expect(all).not.toMatch(/[a-z]+_[a-z]+|payments|need approval|kept|report every/)
  })

  it('prints a hold\'s kind as the German word', async () => {
    const w = mount(OrgCompliancePanel, { props: { orgId: 'org-s', active: true }, global: { stubs: { Icon: true } } })
    await flushPromises()
    expect(w.findAll('[data-testid="ocp-hold"] .ocp-hold-act').map((e) => e.text())).toEqual(['Zahlung 500 AVT', 'Vertrag 5 AVT', 'Entnahme 7 AVT'])
  })
})
