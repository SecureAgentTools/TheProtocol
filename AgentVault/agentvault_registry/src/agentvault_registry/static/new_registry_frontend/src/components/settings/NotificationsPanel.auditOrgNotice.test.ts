/**
 * V0674 74-GN: the two notification types an organization's members get when an audit grant opens or ends
 * (`audit.org_grant_opened`, `audit.org_grant_ended`) are labelled in the notification settings, in English and in German, by the catalog's own
 * rule (`notifCatalog.<key with dots as underscores>.label`). The panel's translator is the REAL bundle of each language (a key it lacks falls back
 * to the prettified type key, which the test then sees), so a missing label cannot pass.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

const flat = (o: any, p = ''): Record<string, string> => Object.entries(o).reduce((a, [k, v]) => (typeof v === 'object' && v ? { ...a, ...flat(v, p ? `${p}.${k}` : k) } : { ...a, [p ? `${p}.${k}` : k]: String(v) }), {} as Record<string, string>)
const BUNDLE: Record<string, Record<string, string>> = { en: flat(en), de: flat(de) }
const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), patch: vi.fn(), lang: 'en' }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb: string) => BUNDLE[h.lang][k] ?? fb, locale: { value: h.lang } }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, put: h.put, patch: h.patch } }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: ref({}) }),
}))

import NotificationsPanel from './NotificationsPanel.vue'

const eff = { enabled: true, source: 'default', threshold: null }
const type = (key: string, severity: string) => ({
  key, category: 'security', severity, mandatory: false, audience: 'developer', legacy_managed: false, emitter: true,
  threshold_kind: 'none', threshold_default: null, coalesce_window_s: 0,
  default_enabled: { inapp: true },
  effective: { inapp: eff, email: { ...eff, enabled: false }, push_desktop: { ...eff, enabled: false }, push_mobile: { ...eff, enabled: false } },
})
const TYPES = [type('audit.org_grant_opened', 'warning'), type('audit.org_grant_ended', 'info')]

async function panel() {
  h.get.mockImplementation(async (url: string) => (url === '/notifications/prefs/effective' ? { data: { types: TYPES, mode: 'on' } } : { data: {} }))
  const w = mount(NotificationsPanel, { global: { stubs: { ReadFailedNotice: true } } })
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}
const label = (w: any, key: string) => w.find(`[data-type="${key}"]`).text()

describe('the notification settings label the audit grant notices of an organization', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.get.mockReset(); h.put.mockReset(); h.patch.mockReset() })

  it('in English', async () => {
    h.lang = 'en'
    const w = await panel()
    expect(label(w, 'audit.org_grant_opened')).toContain('An audit grant was opened over your organization')
    expect(label(w, 'audit.org_grant_ended')).toContain('An audit grant over your organization was withdrawn or closed early')
  })

  it('in German, from the real German bundle', async () => {
    h.lang = 'de'
    const w = await panel()
    expect(label(w, 'audit.org_grant_opened')).toContain('Ein Prüfzugriff wurde für Ihre Organisation eröffnet')
    expect(label(w, 'audit.org_grant_ended')).toContain('Ein Prüfzugriff auf Ihre Organisation wurde widerrufen oder vorzeitig beendet')
    expect(label(w, 'audit.org_grant_opened')).not.toContain('An audit grant')
  })

  it('both bundles carry both labels, by the catalog rule, and the German is not the English', () => {
    for (const k of ['audit_org_grant_opened', 'audit_org_grant_ended']) {
      const id = `notifCatalog.${k}.label`
      expect(BUNDLE.en[id], `en ${id}`).toBeTruthy()
      expect(BUNDLE.de[id], `de ${id}`).toBeTruthy()
      expect(BUNDLE.de[id]).not.toBe(BUNDLE.en[id])
    }
  })
})
