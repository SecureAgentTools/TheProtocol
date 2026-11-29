import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0679 79-CDS (N1): on a frame, each operator's tile in the federation roster says its checks' summary as the operator answered
 * this frame (its parent): "4 ok · 1 drift (read 15:02Z)". An operator that sends none says "no summary", never a zero (the other
 * frame's operators answer this frame no summary by design); the frame's own tile and other frames carry no line. The drawer lists
 * the summary per check, audit grants without counts, and links to the operator's own console.
 */
const h = vi.hoisted(() => ({ overview: vi.fn() }))
vi.mock('@/services/api/client', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 404 } }))
  const c = { get: no, post: vi.fn() }
  return { default: c, apiClient: c }
})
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

import ComplianceMonitor from './ComplianceMonitor.vue'
import CMPeerDrawer from '@/components/consul/CMPeerDrawer.vue'

const stubs = { Icon: true, CMEnforcementToggle: true, CMBlacklistModal: true, CMLiftDialog: true, CMPeerDrawer: true,
  ConfirmActionModal: true, teleport: true }
const recent = new Date(Date.now() - 5 * 60000).toISOString()
const summary = {
  at: recent, master_mode: 'dry_run',
  checks: {
    licence: { mode: 'dry_run', last_cycle: recent, counts: { ok: 4, drift: 1, soon: 0, unreadable: 0, not_applicable: 0 } },
    audit_grants: { mode: 'enforcing', last_cycle: recent },
  },
}
const row = (over: Record<string, unknown>) => ({
  operator_id: 'x', display_name: 'x', frame: 'EU', role: 'operator', cloud_url: null, peer_registry_id: 1, peer_name: 'x', peer_url: null,
  peer_status: 'ACTIVE', has_compliance_record: true, federation_status: 'federated', compliance_score: 100, drift_events_count: 0,
  consecutive_poll_failures: 0, last_poll_at: recent, last_hash_mismatch_at: null, quarantine_reason: null, quarantine_since: null,
  grace_expires: null, admitted_at: null, trust_domain: 'eu.example', ...over,
})

describe('V0679 79-CDS: the roster says each operator\'s checks', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.overview.mockReset() })

  it('an operator with a summary, one without, the frame itself and another frame', async () => {
    h.overview.mockResolvedValue({
      mode: 'dry_run', enforcement_env_flag: false, is_central_registry_env_flag: true, effective_enforcement: false, poller_enabled: true,
      poll_interval_seconds: 21600, peers_total: 4, peers_with_compliance: 4, peers_federated: 4, peers_quarantined: 0, peers_blacklisted: 0,
      peers_never_polled: 0, peers_unreachable_streak: 0,
      peers: [
        row({ operator_id: 'op-amsterdam', display_name: 'op-amsterdam', peer_checks: summary, peer_checks_at: recent }),
        row({ operator_id: 'op-shenzhen', display_name: 'op-shenzhen', trust_domain: 'asia.example', peer_checks: null }),
        row({ operator_id: 'eu', display_name: 'eu', role: 'mainframe' }),
        row({ operator_id: 'asia', display_name: 'asia', role: 'frame', trust_domain: 'asia.example' }),
      ],
    })
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await flushPromises()
    const ams = w.find('[data-testid="cm-tile-checks-op-amsterdam"]')
    expect(ams.exists()).toBe(true)
    expect(ams.text()).toMatch(/^checks: 4 ok · 1 drift \(read \d\d:\d\dZ\)$/)
    expect(ams.classes()).toContain('cm-tile-checks-alarm')
    expect(w.find('[data-testid="cm-tile-checks-op-shenzhen"]').text()).toBe('checks: no summary')
    expect(w.find('[data-testid="cm-tile-checks-eu"]').exists(), 'the frame itself').toBe(false)
    expect(w.find('[data-testid="cm-tile-checks-asia"]').exists(), 'another frame sends none').toBe(false)
    w.unmount()
  })
})

describe("V0679 79-CDS: the peer drawer lists the operator's checks", () => {
  it('per check, audit grants without counts, and the operator\'s own console as the link to its readings', async () => {
    const peer: any = row({ operator_id: 'op-amsterdam', display_name: 'op-amsterdam', cloud_url: 'https://op-amsterdam.example/',
                            peer_checks: summary, peer_checks_at: recent })
    const detail: any = { ...peer, quarantine_events: [], admitted_policy_hash: null, live_policy_hash: null, hash_match: null,
                          live_policy_fetched: false, live_fetch_error: null, admitted_policy_json: null, live_policy_json: null, diff: null }
    const w = mount(CMPeerDrawer, { props: { open: true, peer, detail, loadingDetail: false, polling: false, quarantining: false },
                                    global: { stubs: { Icon: true, teleport: true } } })
    await flushPromises()
    const sec = w.find('[data-testid="cm-peer-checks"]')
    expect(sec.exists()).toBe(true)
    expect(w.find('[data-testid="cm-peer-check-licence"]').text()).toContain('4 ok · 1 drift')
    expect(w.find('[data-testid="cm-peer-check-audit_grants"]').text()).toContain('counts not shared (audit grants)')
    expect(w.find('[data-testid="cm-peer-check-audit_grants"]').text()).not.toMatch(/\d+ (ok|drift)/)
    expect(w.find('[data-testid="cm-peer-checks-link"]').attributes('href')).toBe('https://op-amsterdam.example/ui#/admin/compliance')
    w.unmount()
  })

  // V0679 79-PR: the link is built from the peer's own data, so it goes through safeExternalUrl like every external href: an address
  // that is not http(s) draws no link, and the sentence still ends
  it('a peer address that is not http(s) draws no link to its readings', async () => {
    for (const cloud_url of ['javascript:alert(1)//', 'data:text/html,x']) {
      const peer: any = row({ operator_id: 'op-x', display_name: 'op-x', cloud_url, peer_checks: summary, peer_checks_at: recent })
      const w = mount(CMPeerDrawer, { props: { open: true, peer, detail: { ...peer, quarantine_events: [], diff: null }, loadingDetail: false,
                                               polling: false, quarantining: false }, global: { stubs: { Icon: true, teleport: true } } })
      await flushPromises()
      expect(w.find('[data-testid="cm-peer-checks"]').exists()).toBe(true)
      expect(w.find('[data-testid="cm-peer-checks-link"]').exists(), cloud_url).toBe(false)
      expect(w.find('[data-testid="cm-peer-checks"]').html()).not.toContain('javascript:')
      w.unmount()
    }
  })

  it('a peer with no summary shows no checks section', async () => {
    const peer: any = row({ peer_checks: null })
    const w = mount(CMPeerDrawer, { props: { open: true, peer, detail: { ...peer, quarantine_events: [], diff: null }, loadingDetail: false,
                                             polling: false, quarantining: false }, global: { stubs: { Icon: true, teleport: true } } })
    await flushPromises()
    expect(w.find('[data-testid="cm-peer-checks"]').exists()).toBe(false)
    w.unmount()
  })
})
