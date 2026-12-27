/**
 * Order 89-AN: the last six status routes say what they could not read. Where a screen shows one of them, such an answer
 * (that part's numbers and lists null, the place under "unread") was drawn as its opposite: a paused fleet that reads
 * "SCHEDULING" or "running", a worker with "NO LEADER", "No compliance events on the ledger yet". Each screen is mounted
 * here with such an answer: it names what could not be read and claims neither state.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ get: vi.fn(), events: vi.fn(), opa: vi.fn() }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/composables/usePolledData', async () => {
  const { ref } = await import('vue')
  return {
    usePolledData: (fn: () => Promise<unknown>) => {
      const data = ref<unknown>(null); const loading = ref(false); const lastFetchAt = ref<Date | null>(null)
      const run = async () => { try { data.value = await fn() } catch { /* the page's error */ } }
      void run()
      return { data, loading, lastFetchAt, refetch: run, pause() {}, resume() {} }
    },
  }
})
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/services/api/consulApi', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 404 } }))
  return { consulApi: {
    getEvents: h.events, getPeerTrust: no, getChecks: no, setCheckMode: no, getMode: no, getOverview: no, getDrifts: no,
    getTrustBundleMatrix: no, getPeerDetailByOperator: no, acceptBaseline: no, blacklist: no, liftQuarantine: no,
    manualQuarantine: no, pollPeerNow: no, previewQuarantine: no, runDriftScan: no, setMode: no, triggerFederationSync: no,
  } }
})
vi.mock('@/composables/useFrameManifest', async () => {
  const { ref } = await import('vue')
  return { useFrameManifest: () => ({ frames: ref([]), byKey: () => null }) }
})
vi.mock('@/composables/useLiveRefresh', async () => {
  const { ref } = await import('vue')
  return { useLiveRefresh: () => ({ lastFetchedAt: ref(null), lastRefreshedLabel: ref(''), nextRefreshInSeconds: ref(0), paused: ref(false), markFetched: () => {} }) }
})
vi.mock('@/composables/usePermissions', () => ({ usePermissions: () => ({ can: () => true }) }))
vi.mock('@/services/api/opaAdmin', () => {
  const api = {
    status: () => h.opa(), policies: async () => ({ enabled: true, count: 0, policies: [] }),
    decisions: async () => ({ source: 'worker-local', decisions: [] }), simulate: async () => ({}),
  }
  return { default: api, opaAdminApi: api }
})

import AdminCanaries from './AdminCanaries.vue'
import ComplianceMonitor from './ComplianceMonitor.vue'
import OpaConsole from './OpaConsole.vue'
import FleetOverview from '@/components/command/FleetOverview.vue'
import WorkerTasksPanel from '@/components/admin/WorkerTasksPanel.vue'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

const stubs = { Icon: true, CMEnforcementToggle: true, CMBlacklistModal: true, CMLiftDialog: true, CMPeerDrawer: true,
  ConfirmActionModal: true, teleport: true }
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
const notice = (w: ReturnType<typeof mount>) => w.find('[data-testid="unread-notice"]')

describe('a status that could not be read claims neither state', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.get.mockReset(); h.events.mockReset(); h.opa.mockReset() })

  const canaries = {
    summary: { active_paths: 2, total_paths: 3, pass_rate_24h: 100, passes_24h: 40, failures_24h: 0, pending_count: 0, tests_per_minute_5m: 0.5 },
    paths: [], agents: [], recent_failures: [],
  }
  const fleet = {
    mode: 'master', fleet_paused: null, paused_at: null, local_paths: { active: 2, total: 3 }, unread: ['database', 'redis'],
    remote_paths: [{ id: 1, home_registry: 'asia', remote_path_id: 7, path_label: 'far', interval_sec: 1800, is_active: true,
      notes: null, last_dispatch: null }],
    dispatch_24h_by_home: {},
  }

  it('the canary cockpit: neither SCHEDULING nor PAUSED, no switch, and no "no dispatch" over an unread one', async () => {
    h.get.mockImplementation(async (url: string) => ({ data: url === '/admin/canary/fleet/status' ? fleet : canaries }))
    const w = mount(AdminCanaries, { global: { stubs } })
    await settle()
    const bar = w.find('[data-testid="cn-fleet-cockpit"]').text()
    expect(bar).not.toContain('SCHEDULING')
    expect(bar).not.toContain('PAUSED')
    expect(w.find('[data-testid="cn-fleet-pause"]').exists()).toBe(false)
    expect(notice(w).text()).toContain('Redis')
    expect(w.text()).not.toContain('NO DISPATCH')
    w.unmount()
  })

  it('the fleet overview: the canaries are not "running", and neither switch is offered', () => {
    const w = mount(FleetOverview, { props: { directory: null, fleet: {}, intel: {}, busyAction: '',
      canary: { fleet_paused: null, unread: ['redis'] } } as any, global: { stubs } })
    const row = w.find('.gfo-canary').text()
    expect(row).toContain('Could not read')
    expect(row).not.toContain('running')
    expect(row).not.toContain('PAUSED')
    expect(w.find('.gfo-canary').findAll('button')).toHaveLength(0)
    w.unmount()
  })

  it('the Workers panel with no roster read: dashes and the notice, not an empty filter result', async () => {
    h.get.mockImplementation(async (url: string) => {
      if (url !== '/admin/workers/status') throw new Error('not here')
      return { data: { unread: ['redis'], workers: null, snapshot_at: '2026-12-25T12:00:00Z', roster_size: null, source: null,
        summary: { total: null, with_leader: null, no_leader: null, not_in_roster: null } } }
    })
    const w = mount(WorkerTasksPanel, { global: { stubs } })
    await settle()
    expect(notice(w).text()).toContain('Redis')
    expect(w.findAll('.wt-stat-value').slice(0, 4).map((v) => v.text())).toEqual(['—', '—', '—', '—'])
    expect(w.text()).not.toContain('No workers match the current filter')
    w.unmount()
  })

  it('a worker whose lease was not read has no leader word', async () => {
    h.get.mockImplementation(async (url: string) => {
      if (url !== '/admin/workers/status') throw new Error('not here')
      return { data: { unread: ['redis'], snapshot_at: '2026-12-25T12:00:00Z',
        summary: { total: 1, with_leader: null, no_leader: null, not_in_roster: 0 },
        workers: [{ name: 'supply_auditor', description: 'audit', schedule_label: '60s', category: 'audit',
          has_leader: null, leader_worker: null, lease_ttl_seconds: null }] } }
    })
    const w = mount(WorkerTasksPanel, { global: { stubs } })
    await settle()
    const cards = w.findAll('.wt-grid .wt-card')
    expect(cards).toHaveLength(1)
    const card = cards[0]!
    expect(card.find('.wt-card-name').text()).toBe('supply_auditor')
    expect(card.text()).not.toContain('NO LEADER')
    expect(card.text()).not.toContain('LEADER')
    expect(card.classes()).not.toContain('wt-card--warn')
    expect(card.classes()).not.toContain('wt-card--ok')
    w.unmount()
  })

  it('the Compliance Monitor: no count and no "no events yet" over a store that did not answer', async () => {
    h.get.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 404 } }))
    h.events.mockResolvedValue({ total: null, events: null, unread: ['event_store'], unreadable: [],
      error: 'the event store could not be read' })
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await settle()
    expect(w.text()).toContain('Recent compliance events · —')
    expect(w.text()).not.toContain('No compliance events on the ledger yet')
    expect(w.find('[data-testid="cm-events-error"]').text()).toContain('the event store could not be read')
    w.unmount()
  })

  it('the Compliance Monitor: a list read only in part does not say there are no events', async () => {
    h.get.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 404 } }))
    h.events.mockResolvedValue({ total: 0, events: [], unread: ['event_store'],
      unreadable: [{ event_type: 'RegistryBlacklisted', reason: 'HTTP 500' }] })
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await settle()
    expect(w.text()).not.toContain('No compliance events on the ledger yet')
    expect(w.find('[data-testid="cm-events-unreadable"]').exists()).toBe(true)
    w.unmount()
  })

  it('the OPA console: the notice and dashes where the window was not read', async () => {
    h.opa.mockResolvedValue({ opa_enabled: true, opa_enforce: false, mode: 'shadow', sidecar: { reachable: true },
      unread: ['redis'], divergence: { retained: null, capacity: 500, mismatches: null, opa_errors: null,
        agreement_pct: null, latency_ms_avg: null, latency_ms_max: null, scope: 'worker-local' } })
    const w = mount(OpaConsole, { global: { stubs } })
    await settle()
    expect(notice(w).text()).toContain('Redis')
    w.unmount()
  })

  it('every language has a word for the token engine as a place', () => {
    for (const bundle of [en, de, es, fr, ja, ko, pt, ru, zh] as any[]) {
      expect(bundle.common.readFailed.place.teg).toMatch(/TEG/)
    }
  })
})
