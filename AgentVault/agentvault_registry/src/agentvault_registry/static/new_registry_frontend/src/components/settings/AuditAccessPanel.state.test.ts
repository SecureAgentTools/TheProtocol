import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

/**
 * V0674 74-W29: the Audit access panel names a grant's state as a word in the person's language (live, revoked, expired: `aktiv`, `widerrufen`, `abgelaufen`), not as the server's code,
 * and its first sentence says what a read leaves out and what it shows as written. 73-D2's measurement: free text in a read is not scrubbed, so "A read never carries an e-mail
 * address" promised more than a read does; § 4.11 of the privacy policy states the real limit and the line now follows it. The translator is the REAL bundle of the language.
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
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, is_admin: false } }) }))

import AuditAccessPanel from './AuditAccessPanel.vue'

const grant = (id: string, state: 'live' | 'revoked' | 'expired') => ({
  id, scope_kind: 'account', scope_ref: '1', grantee_developer_id: 9, purpose: 'the annual audit', reference: null, granted_by_developer_id: 1,
  created_at: '2026-11-01T10:00:00Z', expires_at: '2026-11-30T10:00:00Z', revoked_at: state === 'revoked' ? '2026-11-10T10:00:00Z' : null, revoke_reason: null,
  read_count: 2, last_read_at: null, state, reads_available: [],
})
const GRANTS = { about_me: [grant('g1', 'live'), grant('g2', 'revoked'), grant('g3', 'expired')], held: [grant('g4', 'live'), grant('g5', 'expired')] }

async function open(loc: string) {
  h.loc = loc
  const w = mount(AuditAccessPanel, { global: { stubs: { Icon: true, JsonViewer: true } } })
  await flushPromises()
  return w
}
beforeEach(() => { h.list.mockReset().mockResolvedValue(GRANTS); h.get.mockReset().mockResolvedValue({ data: [] }) })

describe('a grant\'s state chip', () => {
  it('reads as a word in English, and keeps the server\'s code in its data attribute', async () => {
    const w = await open('en')
    const chips = (id: string) => w.findAll(`[data-testid="${id}"] .aap-state`).map((c) => c.text())
    expect(chips('audit-access-about')).toEqual(['live', 'revoked', 'expired'])
    expect(chips('audit-access-held')).toEqual(['live', 'expired'])
    expect(w.findAll('[data-testid="audit-access-about"]').map((g) => g.attributes('data-state'))).toEqual(['live', 'revoked', 'expired'])
  })

  it('reads as the German word in German', async () => {
    const w = await open('de')
    expect(w.findAll('[data-testid="audit-access-about"] .aap-state').map((c) => c.text())).toEqual(['aktiv', 'widerrufen', 'abgelaufen'])
    expect(w.findAll('[data-testid="audit-access-held"] .aap-state').map((c) => c.text())).toEqual(['aktiv', 'abgelaufen'])
  })
})

describe('the panel\'s first sentence says what a read leaves out and what it shows as written', () => {
  const sub = (w: ReturnType<typeof mount>) => w.text()

  it('English: names what is left out, and says text a person wrote is shown as written; it no longer says a read never carries an e-mail address', async () => {
    const t = sub(await open('en'))
    expect(t).toMatch(/never carries the account's e-mail address, a password, a key, a secret, two-factor material, a sign-in credential or a direct message/)
    expect(t).toMatch(/text a person wrote, such as a description or a note, is shown as written/)
    expect(t).not.toMatch(/A read never carries an e-mail address, a key or a secret\./)
  })

  it('German says the same: what is left out, and that written text is shown as written', async () => {
    const t = sub(await open('de'))
    expect(t).toMatch(/nie die E-Mail-Adresse des Kontos, ein Passwort, einen Schlüssel, ein Geheimnis, Material der Zwei-Faktor-Authentifizierung, Anmeldedaten oder eine Direktnachricht/)
    expect(t).toMatch(/Text, den ein Mensch selbst geschrieben hat, etwa eine Beschreibung oder eine Notiz, wird so gezeigt, wie er geschrieben wurde/)
    expect(t).not.toMatch(/enthält nie eine E-Mail-Adresse, einen Schlüssel oder ein Geheimnis/)
  })
})

describe('the English fallback in the panel equals the bundle', () => {
  it('auditAccess.sub as written in the component is the bundle\'s sentence', async () => {
    const src: string = (await import('./AuditAccessPanel.vue?raw')).default
    const m = src.match(/t\('auditAccess\.sub', '((?:[^'\\]|\\.)*)'\)/)
    expect(m).not.toBeNull()
    expect(m![1].replace(/\\'/g, "'")).toBe(BUNDLES.en['auditAccess.sub'])
  })
})
