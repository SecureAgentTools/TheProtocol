/**
 * V0687 87-EV: what a person typed in an act (a reason, a note) is kept in the audit log, and the event names that row. A
 * registry puts the text beside the event it answers with: `words`, and for an administrator `by`. Every page that shows such
 * a text reads it from there; an event of an earlier release, which carries both in its own data, reads as before.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, reactive } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), frameGet: vi.fn(), events: vi.fn(), query: {} as Record<string, string> }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/api/consulApi', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 502 } }))
  return { consulApi: {
    getEvents: h.events, getPeerTrust: no, getChecks: no, setCheckMode: no, getMode: no, getOverview: no, getDrifts: no, getTrustBundleMatrix: no,
    getPeerDetailByOperator: no, acceptBaseline: no, blacklist: no, liftQuarantine: no, manualQuarantine: no,
    pollPeerNow: no, previewQuarantine: no, runDriftScan: no, setMode: no, triggerFederationSync: no,
  } }
})
vi.mock('@/services/api/eventStoreAdmin', async (orig) => ({
  ...(await orig<any>()),
  eventStoreAdminService: { emissionPolicyTypes: async () => [], stats: async () => ({}) },
}))
vi.mock('@/composables/useAdminFrames', () => {
  const local = { key: 'local', label: 'EU', sub: '', accentHex: '#0ff', isLocal: true, frameParam: 'local' }
  return {
    FrameNotConnectedError: class extends Error {},
    useAdminFrames: () => ({
      selectableFrames: computed(() => [local]), resolveOption: () => local, ensureTargets: async () => {},
      frameGet: (...a: unknown[]) => h.frameGet(...a),
    }),
  }
})
vi.mock('@/composables/useFrameManifest', async () => {
  const { ref } = await import('vue')
  return { useFrameManifest: () => ({ frames: ref([]), byKey: () => null }) }
})
vi.mock('@/composables/useLiveRefresh', async () => {
  const { ref } = await import('vue')
  return { useLiveRefresh: () => ({ lastFetchedAt: ref(null), lastRefreshedLabel: ref(''), nextRefreshInSeconds: ref(0), paused: ref(false), markFetched: () => {} }) }
})
vi.mock('@/composables/usePermissions', async (orig) => ({ ...(await orig<any>()), usePermissions: () => ({ can: () => true }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig<any>()), loadRegistryConfig: async () => ({}) }))
vi.mock('@/services/api/inviteCodes', () => ({ getRegistrationConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 1, developer_id: 1, email: 'dev@example.org', admin_federation: true }, token: 'tok', isAdmin: true }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => reactive({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn(), setActiveFrame: vi.fn(), activeFrame: null }) }))
vi.mock('vue-router', () => ({
  useRoute: () => reactive({ query: h.query, path: '/' }),
  useRouter: () => ({ replace: vi.fn(async () => {}), push: vi.fn(async () => {}) }),
}))

import { eventBy, eventDataWithWords, eventWord, eventWordsLine } from './eventWords'
import AdminDevelopers from '@/views/AdminDevelopers.vue'
import AdminEvents from '@/views/AdminEvents.vue'
import ComplianceMonitor from '@/views/ComplianceMonitor.vue'
import Settings from '@/views/Settings.vue'
import PeerDetailDrawer from '@/components/federation/PeerDetailDrawer.vue'

const WHY = 'two complaints in one week'
const WHO = 'admin@example.org'
const AT = '2026-12-20T10:00:00Z'
/** The same act as this release answers it, and as an event of an earlier one carries it. */
const act = (event_type: string, data: Record<string, unknown> = {}) => ({
  id: 'e1', event_type, aggregate_id: 'x', aggregate_type: 'Peer', timestamp: AT, version: 1, source_service: 'registry',
  data: { ...data, audit_id: '5d6f', actor_developer_id: 7 }, words: { reason: WHY }, by: WHO })
const before = (event_type: string, data: Record<string, unknown>) => ({
  id: 'e0', event_type, aggregate_id: 'x', aggregate_type: 'Peer', timestamp: AT, data: { reason: WHY, ...data } })
const stubs = { Icon: true, JsonViewer: true, RouterLink: true, ConfirmActionModal: true, Teleport: true, teleport: true, PeerOrb: true,
  CMEnforcementToggle: true, CMBlacklistModal: true, CMLiftDialog: true, CMPeerDrawer: true, DevQuotaModal: true, FundingRequestsPanel: true,
  McpAuditLogPanel: true, MultiFrameConsole: true, TwoFactorSettings: true, ThemeStudio: true, NotificationsPanel: true, PocketNotificationLog: true,
  InvitationsPanel: true, SpendApprovalsPanel: true, UserAvatar: true, AuditAccessPanel: true }
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }

describe('the words beside an event', () => {
  it('a kept text is read before what the event says, a code or an older text', () => {
    expect(eventWord({ data: { reason: 'administrator' }, words: { reason: WHY } }, 'reason')).toBe(WHY)
    expect(eventWord({ data: { reason: WHY } }, 'reason')).toBe(WHY)
    expect(eventWord({ data: { reason: null }, words: null }, 'reason')).toBe('')
    expect(eventWord(undefined, 'reason')).toBe('')
  })
  it('who acted is read beside the event, else under the older name', () => {
    expect(eventBy({ data: {}, by: WHO }, 'changed_by')).toBe(WHO)
    expect(eventBy({ data: { changed_by: WHO } }, 'changed_by')).toBe(WHO)
    expect(eventBy({ data: { actor_developer_id: 7 } }, 'changed_by')).toBe('')
  })
  it('in a line and in the raw data', () => {
    expect(eventWordsLine({ words: { ack_notes: WHY }, by: WHO })).toBe(`ack notes: ${WHY} · ${WHO}`)
    expect(eventWordsLine({ words: { reason: WHY } })).toBe(`reason: ${WHY}`)
    expect(eventWordsLine({ data: { reason: WHY }, by: WHO })).toBe('')
    expect(eventDataWithWords({ data: { a: 1 }, words: { reason: WHY }, by: WHO })).toEqual({ a: 1, words: { reason: WHY }, by: WHO })
    expect(eventDataWithWords({ data: { a: 1 } })).toEqual({ a: 1 })
  })
})

describe('the pages that show what was typed in an act', () => {
  let w: VueWrapper
  beforeEach(() => {
    setActivePinia(createPinia())
    h.get.mockReset(); h.frameGet.mockReset(); h.events.mockReset()
    h.query = {}
    h.get.mockResolvedValue({ data: {} })
  })

  it("the compliance monitor's events: who, why, and both in the raw view", async () => {
    h.events.mockResolvedValue({ total: 4, events: [
      act('ComplianceBaselineAccepted', { peer_name: 'asia' }), act('ComplianceEnforcementModeChanged', { previous_mode: 'dry_run', new_mode: 'live' }),
      act('RegistryBlacklisted', { peer_name: 'asia' }), before('ComplianceBaselineAccepted', { peer_name: 'eu', accepted_by: WHO })] })
    w = mount(ComplianceMonitor, { global: { stubs } })
    await settle()
    const lines = w.findAll('.cm-event-summary').map((x) => x.text())
    expect(lines).toEqual([`asia · baseline accepted by ${WHO} · ${WHY}`, `dry_run → live · by ${WHO}`, `asia · by ${WHO}`,
      `eu · baseline accepted by ${WHO} · ${WHY}`])
    await w.findAll('.cm-event-toggle')[1].trigger('click')
    expect(w.find('.cm-event-raw').text()).toContain(WHY)
    expect(w.find('.cm-event-raw').text()).toContain(WHO)
    w.unmount()
  })

  it("the compliance monitor's events when the log could not be read: no empty \"by\"", async () => {
    const bare = (type: string, data: Record<string, unknown>) => ({ ...act(type, data), words: undefined, by: undefined })
    h.events.mockResolvedValue({ total: 3, events: [
      bare('ComplianceBaselineAccepted', { peer_name: 'asia' }), bare('RegistryBlacklisted', { peer_name: 'asia' }),
      bare('ComplianceEnforcementModeChanged', { previous_mode: 'off', new_mode: 'dry_run' })] })
    w = mount(ComplianceMonitor, { global: { stubs } })
    await settle()
    expect(w.findAll('.cm-event-summary').map((x) => x.text())).toEqual(['asia · baseline accepted', 'asia', 'off → dry_run'])
    w.unmount()
  })

  it("the event browser's open row", async () => {
    h.frameGet.mockResolvedValue({ events: [act('RegistryBlacklisted'), { ...act('AgentCreated'), id: 'e2', words: undefined, by: undefined }], count: 2 })
    w = mount(AdminEvents, { global: { stubs } })
    await settle()
    const rows = w.findAll('.ae-row')
    expect(rows.length, 'two rows').toBe(2)
    await rows[0].trigger('click')
    expect(w.find('[data-testid="ae-words"]').text()).toContain(`reason: ${WHY} · ${WHO}`)
    await w.findAll('.ae-row')[1].trigger('click')
    expect(w.find('.ae-detail').exists()).toBe(true)
    expect(w.find('[data-testid="ae-words"]').exists(), 'an event without a kept text').toBe(false)
    w.unmount()
  })

  it("an account's activity on the administrators' page", async () => {
    const dev = { id: 9, name: 'Mara', email: 'mara@example.org', agents: [], api_keys: [], agent_count: 0, created_at: AT }
    h.get.mockImplementation(async (url: string) => ({ data: url === '/admin/developers' ? { developers: [dev], total: 1 }
      : url === '/admin/developers/9' ? dev : url === '/admin/developers/9/activity' ? [act('DeveloperSuspended')] : {} }))
    w = mount(AdminDevelopers, { global: { stubs } })
    await settle()
    await w.find('.devs-row').trigger('click')
    await settle()
    const tab = w.findAll('.devs-drawer-tab').find((x) => /activity/i.test(x.text()))
    await tab!.trigger('click')
    await settle()
    expect(w.find('[data-testid="devs-activity-words"]').text()).toBe(`reason: ${WHY} · ${WHO}`)
    w.unmount()
  })

  it("a peer's events, of this release and of an earlier one", async () => {
    h.get.mockImplementation(async (url: string) => ({ data: String(url).endsWith('/events')
      ? { events: [act('RegistryQuarantined', { reason: 'administrator' }), before('PeerRegistryDeactivated', {})] } : {} }))
    const peer = { id: 9, name: 'asia', peer_type: 'frame', status: 'ACTIVE', base_url: 'https://asia.example' } as any
    w = mount(PeerDetailDrawer, { props: { open: true, peer, localName: 'eu' }, global: { stubs } })
    await settle()
    ;(w.vm as any).activeTab = 'events'
    await settle()
    expect(w.findAll('.pdd-event-detail').map((x) => x.text())).toEqual([WHY, WHY])
    w.unmount()
  })

  it("a person's own activity says why, and names nobody", async () => {
    h.query = { tab: 'activity' }
    const mine = { ...act('AgentSuspended', { target_agent_did: 'did:theprotocol:x' }), by: undefined }
    h.get.mockImplementation(async (url: string) => ({ data: url === '/developers/me/activity' ? { events: [mine] } : String(url).includes('api-keys') ? [] : {} }))
    w = mount(Settings, { global: { stubs } })
    await settle()
    await vi.waitFor(() => expect(w.find('.st-event-sub').exists()).toBe(true))
    expect(w.find('.st-event-sub').text()).toBe(`reason: ${WHY}`)
    w.unmount()
  })
})
