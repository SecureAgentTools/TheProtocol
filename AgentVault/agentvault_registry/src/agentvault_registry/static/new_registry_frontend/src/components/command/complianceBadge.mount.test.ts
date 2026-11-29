import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

/**
 * V0679 79-CDG: the badge where it shows. The fleet deck's chip per registry (the map itself is a canvas and is never driven in a
 * browser), the selected node's console panel with the counts and the link to the peer's drawer, and the compliance monitor opening
 * that drawer from ?peer=, at mount and on a query-only change (the view is reused).
 */
vi.mock('@/services/api/client', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 404 } }))
  const c = { get: no, post: vi.fn() }
  return { default: c, apiClient: c }
})
const h = vi.hoisted(() => ({ overview: vi.fn() }))
vi.mock('@/services/api/consulApi', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 404 } }))
  return { consulApi: {
    getOverview: h.overview, getPeerTrust: no, getChecks: no, setCheckMode: no, getMode: no, getEvents: no, getDrifts: no,
    getTrustBundleMatrix: no, getPeerDetailByOperator: no, acceptBaseline: no, blacklist: no, liftQuarantine: no, manualQuarantine: no,
    pollPeerNow: no, previewQuarantine: no, runDriftScan: no, setMode: no, triggerFederationSync: no,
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

import FleetDeck from './FleetDeck.vue'
import RegistryConsole from './RegistryConsole.vue'
import ComplianceMonitor from '@/views/ComplianceMonitor.vue'

const entry = (over: Record<string, unknown>) => ({ key: 'x', name: 'x', trust_domain: null, frame: 'EU', tier: 'cloud_operator', currency: 'ECU',
  peer_type: 'cloud_operator', hop_distance: 1, is_local: false, card_software_version: null, card_last_pulled_at: null, capabilities: [],
  match: { names: [], trust_domain: null }, ...over }) as any
const drift = { state: 'drift', count: 1, counts: { drift: 1, unreadable: 2, soon: 0 }, source: 'peer_with_summary', peer: 'op-amsterdam',
  title: 'Compliance of op-amsterdam: 1 drift · 2 unreadable' } as any

describe('V0679 79-CDG: the deck chip', () => {
  it("each registry's chip carries its badge; a registry with none carries none", () => {
    const dir = { local_key: 'eu', registries: [entry({ key: 'eu', name: 'eu', is_local: true, tier: 'sovereign_mainframe' }),
                                                 entry({ key: 'op-amsterdam', name: 'op-amsterdam' }), entry({ key: 'stranger', name: 'stranger' })] }
    const badges = { eu: { state: 'quiet', count: 0, counts: { drift: 0, unreadable: 0, soon: 0 }, source: 'self', peer: null, title: 'q' },
                     'op-amsterdam': drift } as any
    const w = mount(FleetDeck, { props: { directory: dir, fleet: {}, treasury: {}, connectedKeys: [], selectedKey: null, busy: false, badges } as any,
                                 global: { stubs: { Icon: true } } })
    expect(w.find('[data-testid="gcc-cb-op-amsterdam"]').text()).toBe('1 drift')
    expect(w.find('[data-testid="gcc-cb-op-amsterdam"]').classes()).toContain('gcc-deck-cb--drift')
    expect(w.find('[data-testid="gcc-cb-op-amsterdam"]').attributes('title')).toContain('1 drift · 2 unreadable')
    expect(w.find('[data-testid="gcc-cb-eu"]').text()).toBe('ok')
    expect(w.find('[data-testid="gcc-cb-stranger"]').exists()).toBe(false)
  })
})

describe("V0679 79-CDG: the node's console panel", () => {
  const props = (compliance: any) => ({ entry: entry({ key: 'op-amsterdam', name: 'op-amsterdam' }), probe: undefined, localKey: 'eu',
    manageableOp: null, busyAction: null, session: null, hasStoredRefresh: false, localEmail: '', compliance })
  const RL = { props: ['to'], template: '<a :data-to="JSON.stringify(to)" v-bind="$attrs"><slot /></a>' }
  it('lists the counts whole and links to the peer\'s drawer in the monitor', () => {
    const w = mount(RegistryConsole, { props: props(drift) as any, global: { stubs: { Icon: true, Sparkline: true, RouterLink: RL, 'router-link': RL } } })
    expect(w.find('[data-testid="grc-compliance-text"]').text())
      .toBe("This registry's readings about it, with the checks summary it answered: 1 drift · 2 unreadable.")
    expect(JSON.parse(w.find('[data-testid="grc-compliance-link"]').attributes('data-to') as string))
      .toEqual({ name: 'consul-compliance-monitor', query: { peer: 'op-amsterdam' } })
  })
  it('a failed read says so; a registry this frame does not poll shows no section', () => {
    let w = mount(RegistryConsole, { props: props({ ...drift, state: 'unread', count: 0 }) as any,
                                     global: { stubs: { Icon: true, Sparkline: true, RouterLink: RL, 'router-link': RL } } })
    expect(w.find('[data-testid="grc-compliance-text"]').text()).toBe("The compliance monitor's data could not be read.")
    w = mount(RegistryConsole, { props: props(null) as any, global: { stubs: { Icon: true, Sparkline: true, RouterLink: RL, 'router-link': RL } } })
    expect(w.find('[data-testid="grc-compliance"]').exists()).toBe(false)
  })
})

describe('V0679 79-CDG: the monitor opens a peer\'s drawer from ?peer=', () => {
  it('at mount, and on a query-only change', async () => {
    setActivePinia(createPinia())
    const row = (id: string) => ({ operator_id: id, display_name: id, frame: 'EU', role: 'operator', cloud_url: null, peer_registry_id: 1,
      peer_name: id, peer_url: null, peer_status: 'ACTIVE', has_compliance_record: true, federation_status: 'federated', compliance_score: 100,
      drift_events_count: 0, consecutive_poll_failures: 0, last_poll_at: null, last_hash_mismatch_at: null, quarantine_reason: null,
      quarantine_since: null, grace_expires: null, admitted_at: null })
    h.overview.mockResolvedValue({ mode: 'dry_run', enforcement_env_flag: false, is_central_registry_env_flag: true, effective_enforcement: false,
      poller_enabled: true, poll_interval_seconds: 21600, peers_total: 2, peers_with_compliance: 2, peers_federated: 2, peers_quarantined: 0,
      peers_blacklisted: 0, peers_never_polled: 0, peers_unreachable_streak: 0, peers: [row('op-amsterdam'), row('op-lisbon')] })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/admin/compliance', name: 'consul-compliance-monitor', component: { template: '<div />' } }] })
    await router.push('/admin/compliance?peer=op-amsterdam')
    await router.isReady()
    const Drawer = { props: ['peer', 'open'], template: '<div data-testid="drawer" :data-peer="peer?.operator_id ?? \'\'" />' }
    const w = mount(ComplianceMonitor, { global: { plugins: [router], stubs: { Icon: true, CMEnforcementToggle: true, CMBlacklistModal: true,
      CMLiftDialog: true, CMPeerDrawer: Drawer, ConfirmActionModal: true, teleport: true } } })
    await flushPromises()
    expect(w.find('[data-testid="drawer"]').attributes('data-peer')).toBe('op-amsterdam')
    await router.push('/admin/compliance?peer=op-lisbon')
    await flushPromises()
    expect(w.find('[data-testid="drawer"]').attributes('data-peer')).toBe('op-lisbon')
    w.unmount()
  })
})
