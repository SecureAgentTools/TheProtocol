import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

/**
 * V0681 80-F2 auditor 3 (gwo_04aab06be9d3a1446055510f): on Sandbox Gallery a grant Tomas holds read "an organization from developer #5003". The
 * list now carries the grantor's name and the name of what the grant covers (services/audit_grants._with_names), and the panel shows them; a
 * grantor nobody names reads as such, never as a number. The translator is the REAL bundle of the language. RED before: "#5003".
 */
const flat = (o: any, p = ''): Record<string, string> => Object.entries(o).reduce((a, [k, v]) => (typeof v === 'object' && v ? { ...a, ...flat(v, p ? `${p}.${k}` : k) } : { ...a, [p ? `${p}.${k}` : k]: String(v) }), {})
const BUNDLES: Record<string, Record<string, string>> = { en: flat(en), de: flat(de) }
const h = vi.hoisted(() => ({ loc: 'en', list: vi.fn(), get: vi.fn() }))
vi.mock('@/composables/useI18n', () => {
  const fill = (s: string, p: Record<string, unknown> = {}) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (k: string, fb: string) => BUNDLES[h.loc][k] ?? fb, tp: (k: string, fb: string, p: Record<string, unknown>) => fill(BUNDLES[h.loc][k] ?? fb, p) }) }
})
vi.mock('@/services/api/auditGrants', async (orig) => ({ ...(await orig<any>()), auditGrantsApi: { list: h.list, detail: vi.fn(), issue: vi.fn(), revoke: vi.fn(), read: vi.fn() } }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn() }, default: { get: h.get, post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 5005, is_admin: false } }) }))

import AuditAccessPanel from './AuditAccessPanel.vue'

const held = (id: string, names: Record<string, string | null>) => ({
  id, scope_kind: 'organization', scope_ref: '340c332b-1df4-4fd6-aef3-7c8e8c250e16', grantee_developer_id: 5005, purpose: 'the annual audit',
  reference: null, granted_by_developer_id: 5003, created_at: '2026-11-29T10:00:00Z', expires_at: '2026-12-20T10:00:00Z', revoked_at: null,
  revoke_reason: null, read_count: 0, last_read_at: null, state: 'live', reads_available: [], ...names,
})

async function open(loc: string, grants: any[]) {
  h.loc = loc
  h.list.mockReset().mockResolvedValue({ about_me: [], held: grants })
  const w = mount(AuditAccessPanel, { global: { stubs: { Icon: true, JsonViewer: true } } })
  await flushPromises()
  return w.findAll('[data-testid="audit-access-held"]').map((g) => g.find('.aap-grant-main').text())
}
beforeEach(() => { h.get.mockReset().mockResolvedValue({ data: [] }) })

describe('a grant you hold', () => {
  it('names the organization and who granted it, never a developer number', async () => {
    const [line] = await open('en', [held('g1', { granted_by_name: 'svc-tours (Sandbox Gallery)', scope_name: 'Lantern Row Cooperative' })])
    expect(line).toContain('Lantern Row Cooperative')
    expect(line).toContain('from svc-tours (Sandbox Gallery)')
    expect(line).not.toMatch(/#\s*5003|developer #/)
  })

  it('says so when nobody names the grantor, still without a number', async () => {
    const [line] = await open('en', [held('g2', { granted_by_name: null, scope_name: null })])
    expect(line).toContain('an organization')
    expect(line).toContain('from an account with no public name')
    expect(line).not.toMatch(/#\s*5003/)
  })

  it('names them in German too', async () => {
    const [line] = await open('de', [held('g3', { granted_by_name: 'svc-tours (Sandbox Gallery)', scope_name: 'Lantern Row Cooperative' })])
    expect(line).toContain('von svc-tours (Sandbox Gallery)')
  })
})
