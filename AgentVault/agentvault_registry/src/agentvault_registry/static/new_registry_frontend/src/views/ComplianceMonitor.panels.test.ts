import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * §FESUITE V0577 (2026-10-05, agentvault2-09): the Compliance Monitor's degradation-signals panel and its peer-trust
 * section hid themselves over a failed read, as if this page did not ask those questions at all. Each now keeps its
 * heading and says the read failed (Try again); a registry without the route (404) still shows neither, as before.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), peerTrust: vi.fn(), checks: vi.fn() }))
vi.mock('@/services/api/client', () => {
  const c = { get: h.get, post: vi.fn() }
  return { default: c, apiClient: c }   // the view takes the default export
})
vi.mock('@/services/api/consulApi', () => {
  const no = () => Promise.reject(Object.assign(new Error('x'), { response: { status: 502 } }))
  return { consulApi: {
    getPeerTrust: h.peerTrust, getChecks: h.checks, setCheckMode: no, getMode: no, getOverview: no, getEvents: no, getDrifts: no, getTrustBundleMatrix: no,
    getPeerDetailByOperator: no, acceptBaseline: no, blacklist: no, liftQuarantine: no, manualQuarantine: no,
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

const stubs = { Icon: true, CMEnforcementToggle: true, CMBlacklistModal: true, CMLiftDialog: true, CMPeerDrawer: true,
  ConfirmActionModal: true, teleport: true }
const failure = (status: number) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status } })

describe('the Compliance Monitor says when a panel read failed', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.get.mockReset(); h.peerTrust.mockReset(); h.checks.mockReset() })

  it('a 502: both panels keep their heading and say the read failed', async () => {
    h.get.mockRejectedValue(failure(502))
    h.peerTrust.mockRejectedValue(failure(502))
    h.checks.mockRejectedValue(failure(502))
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="cm-degradation-unread"] [data-read-failed]').exists()).toBe(true)
    expect(w.find('[data-testid="cm-peer-trust-unread"] [data-read-failed]').exists()).toBe(true)
    expect(w.find('[data-testid="cm-checks-unread"] [data-read-failed]').exists(), 'V0679 79-CD0: the checks panel').toBe(true)
    w.unmount()
  })

  it('a registry without the routes (404): neither panel shows, as before', async () => {
    h.get.mockRejectedValue(failure(404))
    h.peerTrust.mockRejectedValue(failure(404))
    h.checks.mockRejectedValue(failure(404))
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="cm-degradation-unread"]').exists(), 'degradation').toBe(false)
    expect(w.find('[data-testid="cm-peer-trust-unread"]').exists()).toBe(false)
    expect(w.find('[data-testid="cm-checks-unread"]').exists(), 'checks').toBe(false)
    expect(w.find('[data-testid="cm-checks"]').exists(), 'checks').toBe(false)
    w.unmount()
  })
})

describe('V0679 79-CD0: the Checks panel', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.get.mockReset(); h.peerTrust.mockReset(); h.checks.mockReset() })

  it('lists policy_hash first, then each check with its mode, where it runs, its counts and what its readings say', async () => {
    h.get.mockRejectedValue(failure(404))
    h.peerTrust.mockRejectedValue(failure(404))
    h.checks.mockResolvedValue({
      master_mode: 'dry_run', enforcement_env_flag: false, is_central_registry_env_flag: true,
      checks: [
        { name: 'policy_hash', built_in: true, mode: 'dry_run', runs_here: true, why_not_here: null, last_cycle: null,
          counts: { ok: 4, drift: 0, soon: 0, unreadable: 1, not_applicable: 0 },
          subjects: [], readings_route: '/api/v1/admin/federation/compliance/overview' },
        { name: 'licence', built_in: false, mode: 'dry_run', runs_here: true, why_not_here: null,
          last_cycle: { at: '2026-11-28T09:00:00+00:00', mode: 'dry_run' },
          counts: { ok: 3, drift: 1, soon: 0, unreadable: 0, not_applicable: 2 },
          subjects: [{ check: 'licence', subject: { kind: 'peer', id: '7', name: 'asia' }, state: 'drift', saw: { verdict: 'revoked' },
                       could_not_read: null, since: null, at: null, previous: null,
                       sentence: 'asia: read verdict "revoked"; this is the first reading.' }],
          readings_route: null },
        { name: 'regulator_withdrawals', built_in: false, mode: 'off', runs_here: false,
          why_not_here: 'REGULATORY_CERTIFICATES_MODE is off', last_cycle: null,
          counts: { ok: 0, drift: 0, soon: 0, unreadable: 0, not_applicable: 0 }, subjects: [], readings_route: null },
      ],
    })
    const w = mount(ComplianceMonitor, { global: { stubs } })
    await flushPromises()
    const rows = w.findAll('[data-testid="cm-check-policy_hash"], [data-testid="cm-check-licence"], [data-testid="cm-check-regulator_withdrawals"]')
    expect(rows.map(r => r.attributes('data-testid'))).toEqual(['cm-check-policy_hash', 'cm-check-licence', 'cm-check-regulator_withdrawals'])
    expect(w.find('[data-testid="cm-check-policy_hash"]').text()).toContain('follows the master')
    expect(w.find('[data-testid="cm-check-counts-policy_hash"]').text(), 'V0679 79-CDQ: policy_hash counts its readings').toContain('1 unreadable')
    expect(w.find('[data-testid="cm-check-mode-licence"]').text()).toBe('dry_run')
    expect(w.find('[data-testid="cm-check-counts-licence"]').text()).toContain('1 drift')
    expect(w.find('[data-testid="cm-check-reading-licence"]').text()).toContain('asia: read verdict')
    expect(w.find('[data-testid="cm-check-not-here-regulator_withdrawals"]').text()).toBe('REGULATORY_CERTIFICATES_MODE is off')
    w.unmount()
  })
})
