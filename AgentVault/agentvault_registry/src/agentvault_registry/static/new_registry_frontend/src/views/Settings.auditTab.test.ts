import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0671 71-A2F (order gwo_6a0e62bd66eabdee89a78388; session-tester's finding, work room seq 607): Settings asks for the audit grants list only where
 * the registry serves it. With AUDIT_GRANTS_MODE off (production's posture) every route of the rail answers 404, and 71-A1's Settings asked for the
 * list on every load anyway, one failing call per load. Now the registry's config says so: off, no call and no Audit access tab; on, the call and
 * the tab, as before. BASE (V0671's cut): the call is made with the switch off.
 */
const h = vi.hoisted(() => ({ fetch: vi.fn(), get: vi.fn(), config: vi.fn() }))
// the registry's config, as Settings reads it (loadRegistryConfig); the rest of the module is the real one
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig<any>()), loadRegistryConfig: h.config }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() }
  return { apiClient: c, default: c }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { developer_id: 1, email: 'dev@example.org', is_admin: false }, token: 'tok', isAdmin: false }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/services/api/inviteCodes', () => ({ getRegistrationConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('vue-router', () => ({
  // opened on Security, as Settings.placeSearch opens on Location: the Profile tab needs a whole profile summary these stubs do not give
  useRoute: () => ({ query: { tab: 'security' }, path: '/settings' }),
  useRouter: () => ({ replace: vi.fn().mockResolvedValue(undefined), push: vi.fn().mockResolvedValue(undefined) }),
}))

import Settings from './Settings.vue'

const opts = {
  global: {
    stubs: { Icon: true, MultiFrameConsole: true, TwoFactorSettings: true, ConfirmActionModal: true, ThemeStudio: true,
      NotificationsPanel: true, PocketNotificationLog: true, InvitationsPanel: true, SpendApprovalsPanel: true,
      UserAvatar: true, McpAuditLogPanel: true, AuditAccessPanel: true, Teleport: true, teleport: true, RouterLink: true },
  },
}

/** The registry's config says what it says about the switch; every other fetch answers 404 (no such route: its documented default). */
function registryConfigSays(fields: Record<string, unknown>) {
  h.config.mockResolvedValue(fields)
  h.fetch.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }))
}
const grantsCalls = () => h.get.mock.calls.filter((c) => String(c[0]).startsWith('/audit-grants')).length
const tabLabels = (w: ReturnType<typeof mount>) => w.findAll('.st-tab-label').map((s) => s.text())

describe('Settings asks for audit grants only where the registry serves them', () => {
  beforeEach(() => {
    h.fetch.mockReset(); h.get.mockReset(); h.config.mockReset()
    h.get.mockImplementation(async (url: string) => ({ data: String(url).includes('api-keys') ? [] : String(url).startsWith('/audit-grants') ? { grants: [] } : {} }))
    vi.stubGlobal('fetch', h.fetch)
  })
  afterEach(() => { vi.unstubAllGlobals() })

  it("switch off (production's posture): no grants call and no Audit access tab", async () => {
    registryConfigSays({ audit_grants_enabled: false })
    const w = mount(Settings, opts)
    await flushPromises()
    await vi.waitFor(() => expect(h.config).toHaveBeenCalled())
    await flushPromises(); await flushPromises()        // the decision after the config read has run (and asked nothing)
    expect(grantsCalls(), 'no call to a route the registry says it does not serve').toBe(0)
    expect(tabLabels(w)).not.toContain('Audit access')
    w.unmount()
  })

  it('switch on: the call and the tab, as before', async () => {
    registryConfigSays({ audit_grants_enabled: true })
    const w = mount(Settings, opts)
    await flushPromises()
    // the config read and the grants call chain several promises: wait for the outcome, never a fixed number of flushes
    await vi.waitFor(() => expect(tabLabels(w)).toContain('Audit access'))
    expect(grantsCalls()).toBe(1)
    w.unmount()
  })

  it('an older registry that does not say: asked as before (its 404 hides the tab)', async () => {
    registryConfigSays({})
    h.get.mockImplementation(async (url: string) => {
      if (String(url).startsWith('/audit-grants')) throw Object.assign(new Error('404'), { response: { status: 404 } })
      return { data: String(url).includes('api-keys') ? [] : {} }
    })
    const w = mount(Settings, opts)
    await vi.waitFor(() => expect(grantsCalls()).toBe(1))
    await flushPromises()
    expect(tabLabels(w)).not.toContain('Audit access')
    w.unmount()
  })
})
