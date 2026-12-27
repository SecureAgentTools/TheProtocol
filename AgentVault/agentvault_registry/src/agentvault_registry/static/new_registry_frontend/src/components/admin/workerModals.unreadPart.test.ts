import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * Order 89-AM: a status route that could not read a place answers 200 with that part's numbers and lists null and the
 * place named under "unread". The screens showed such an answer as zeros ("all healthy", "0 pending", "fleet healthy"),
 * and a null would have thrown in the ones that call `.length` on a list. Each screen is mounted here with such an answer:
 * it names what could not be read, draws a dash, claims nothing, and every tab still renders.
 */
const api = vi.hoisted(() => ({
  get: vi.fn(),
  getPullsyncStatus: vi.fn(), getCanaryJudgeStatus: vi.fn(), getCanaryJudgeEvents: vi.fn(),
  getRebalancerStatus: vi.fn(), getRebalancerEvents: vi.fn(), getCollusionStatus: vi.fn(), getCollusionRings: vi.fn(),
  getSweeperStatus: vi.fn(), getSweeperEvents: vi.fn(), getSagaStatus: vi.fn(), getSagaEvents: vi.fn(),
  getSupplyAuditorStatus: vi.fn(), getFederationSyncStatus: vi.fn(), getAgentHealthStatus: vi.fn(),
  getCanaryIronhandStatus: vi.fn(), getCanaryIronhandEvents: vi.fn(), getSupplyAuditorEvents: vi.fn(),
  getAgentHealthTransitions: vi.fn(), fetchRegistryStats: vi.fn(), fetchOperatorLifecycle: vi.fn(),
  fetchLocalFederationEvents: vi.fn(),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: api.get } }))
vi.mock('@/services/api/agentCardPullsync', () => ({ getPullsyncStatus: api.getPullsyncStatus }))
vi.mock('@/services/api/canaryJudge', () => ({
  getCanaryJudgeStatus: api.getCanaryJudgeStatus, getCanaryJudgeEvents: api.getCanaryJudgeEvents }))
vi.mock('@/services/api/canaryRebalancer', () => ({
  getRebalancerStatus: api.getRebalancerStatus, getRebalancerEvents: api.getRebalancerEvents }))
vi.mock('@/services/api/collusionWorker', () => ({
  getCollusionStatus: api.getCollusionStatus, getCollusionRings: api.getCollusionRings }))
vi.mock('@/services/api/crossTegSweeper', () => ({
  getSweeperStatus: api.getSweeperStatus, getSweeperEvents: api.getSweeperEvents }))
vi.mock('@/services/api/sagaTimeout', () => ({ getSagaStatus: api.getSagaStatus, getSagaEvents: api.getSagaEvents }))
vi.mock('@/services/api/supplyAuditor', () => ({
  getSupplyAuditorStatus: api.getSupplyAuditorStatus, getSupplyAuditorEvents: api.getSupplyAuditorEvents }))
vi.mock('@/services/api/federationSync', () => ({ getFederationSyncStatus: api.getFederationSyncStatus }))
vi.mock('@/services/api/agentHealth', () => ({
  getAgentHealthStatus: api.getAgentHealthStatus, getAgentHealthTransitions: api.getAgentHealthTransitions }))
vi.mock('@/services/api/canaryIronhand', () => ({
  getCanaryIronhandStatus: api.getCanaryIronhandStatus, getCanaryIronhandEvents: api.getCanaryIronhandEvents }))
vi.mock('@/services/api/federationLocal', () => ({
  fetchRegistryStats: api.fetchRegistryStats, fetchOperatorLifecycle: api.fetchOperatorLifecycle,
  fetchLocalFederationEvents: api.fetchLocalFederationEvents }))
vi.mock('@/components/common/csvExport', () => ({ downloadCsv: vi.fn() }))

import AgentCardPullSyncModal from './AgentCardPullSyncModal.vue'
import CanaryJudgeModal from './CanaryJudgeModal.vue'
import CanaryRebalancerModal from './CanaryRebalancerModal.vue'
import CollusionWorkerModal from './CollusionWorkerModal.vue'
import CrossTegSweeperModal from './CrossTegSweeperModal.vue'
import AgentHealthModal from './AgentHealthModal.vue'
import CanaryIronhandModal from './CanaryIronhandModal.vue'
import FederationSyncModal from './FederationSyncModal.vue'
import SupplyAuditorModal from './SupplyAuditorModal.vue'
import PeerDetailDrawer from '@/components/federation/PeerDetailDrawer.vue'
import { statsAsOf } from '@/services/landing/liveCounts'
import SagaTimeoutCheckerModal from './SagaTimeoutCheckerModal.vue'
import WorkerTasksPanel from './WorkerTasksPanel.vue'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

const at = '2026-12-25T12:00:00Z'
const noEvents = { events: null, total_returned: null, filters_applied: {}, unread: ['event_store'] }

const unreadStatus = {
  saga: () => ({ unread: ['database', 'prometheus'], snapshot_iso: at, per_registry: null, frame_pair_matrix: null,
    pending_settlements: null, summary: { settlements_timed_out_24h: null, cross_frame_refunded_24h: null,
      pending_now: null, errors_24h: null, settlement_cycles_24h: null, cross_frame_cycles_24h: null } }),
  sweeper: () => ({ unread: ['prometheus'], snapshot_iso: at, per_op: null, summary: { cycles_24h: null,
    aborted_24h: null, resumed_24h: null, errors_24h: null, pending_total: null, teg_count: null } }),
  rebalancer: () => ({ unread: ['prometheus'], snapshot_iso: at, per_agent: [], by_home_kind: { funded: null, errors: null },
    config: { enabled: true, interval_sec: 300, floor_avt: '1', topup_avt: '2', min_interval_sec: 60, op_creds_count: 1 },
    summary: { cycles_24h: null, funded_24h: null, errors_24h: null, avt_disbursed_24h: null, agents_active: 2,
      agents_under_floor: 0 } }),
  collusion: () => ({ unread: ['prometheus'], snapshot_iso: at, per_registry: null, errors_by_stage: null,
    by_severity: {}, top_flagged_dids: [], local_last_cycle: { last_cycle_iso: null, last_duration_ms: 0,
      decay_pass_status: 'never_run', collusion_scan_status: 'never_run', rings_detected_last_cycle: 0 },
    summary: { lifetime_rings: 3, rings_24h: 0, cycles_24h: null, errors_24h: null, registries_reporting: null,
      interval_sec: 86400, next_cycle_iso: null } }),
  judge: () => ({ unread: ['prometheus'], snapshot_iso: at, per_path: [], by_failure_type: {},
    summary: { cycles_24h: 4, passes_24h: 4, failures_24h: 0, pass_rate_24h: 100, errors_24h: 0, active_paths: 1,
      in_flight_count: null } }),
  pullsync: () => ({ unread: ['prometheus'], worker_snapshot: null, banner: null, drift_24h_by_field: null,
    cycles_24h_by_registry: null, db_buckets: { total_native_active: 4, never_pulled: 0, stale: 0, fresh: 4 },
    summary: { cycles_24h: null, pulls_200_24h: null, pulls_304_24h: null, pulls_4xx_24h: null, pulls_5xx_24h: null,
      pulls_timeout_24h: null, pulls_skipped_24h: null, drift_events_24h: null } }),
  health: () => ({ unread: ['database', 'prometheus'], snapshot_iso: at, probes_by_outcome: null, transitions_grid: null,
    per_registry: null, db_summary: null, flapping_or_down: null, local_last_cycle: { last_cycle_iso: null },
    summary: { cycles_24h: null, probes_24h: null, state_changes_24h: null, registries_reporting: null,
      agents_active: null, agents_unhealthy: null, agents_unreachable: null, agents_never_observed: null,
      interval_sec: 300 } }),
  ironhand: () => ({ unread: ['prometheus'], snapshot_iso: at, per_path: [], by_failure_type: {},
    summary: { active_paths: 1, cycles_24h: 4, passes_24h: 4, failures_24h: 0, pass_rate_24h: 100,
      revocation_p95_propagation_ms: null, interval_sec: 60 } }),
  supply: () => ({ unread: ['event_store', 'prometheus'], snapshot_iso: at, errors_by_reason: null, per_registry: null,
    live_audit: null, local_last_cycle: { status: null, delta: null, net_supply: null, total_circulating: null,
      tokens_issued: null, tokens_destroyed: null, tokens_fees: null, last_audit_iso: null, consecutive_failures: 0 },
    summary: { cycles_24h: null, breaches_24h: null, errors_24h: null, registries_reporting: null, live_status: null,
      live_delta: null, live_net_supply: null, live_total_circulating: null } }),
  fed: () => ({ unread: ['database', 'prometheus'], snapshot_iso: at, errors_by_reason: null, per_registry: null,
    local_last_cycle: { last_cycle_iso: null },
    per_peer: [{ id: 1, name: 'oslo', base_url: 'https://oslo.test', status: 'ACTIVE', peer_type: 'registry',
      parent_registry_id: null, parent_name: null, is_chain_child: false, last_synced_iso: null, seconds_since_sync: null,
      last_card_received_iso: null, seconds_since_card: null, card_count: null, freshness: null,
      health_check_failure_count: 0, last_health_check_attempt_iso: null, attempts_24h: null }],
    summary: { cycles_24h: null, errors_24h: null, registries_reporting: null, active_peers: 1, total_peers: 1,
      stale_active_peers: null, interval_sec: 300 } }),
}

function answerUnread() {
  api.getSagaStatus.mockResolvedValue(unreadStatus.saga())
  api.getSweeperStatus.mockResolvedValue(unreadStatus.sweeper())
  api.getRebalancerStatus.mockResolvedValue(unreadStatus.rebalancer())
  api.getCollusionStatus.mockResolvedValue(unreadStatus.collusion())
  api.getCanaryJudgeStatus.mockResolvedValue(unreadStatus.judge())
  api.getPullsyncStatus.mockResolvedValue(unreadStatus.pullsync())
  api.getSagaEvents.mockResolvedValue(noEvents)
  api.getSweeperEvents.mockResolvedValue(noEvents)
  api.getRebalancerEvents.mockResolvedValue(noEvents)
  api.getCanaryJudgeEvents.mockResolvedValue({ events: [], total_returned: 0, filters_applied: {} })
  api.getCollusionRings.mockResolvedValue({ rings: [], total_returned: 0, filters_applied: {} })
  api.getAgentHealthStatus.mockResolvedValue(unreadStatus.health())
  api.getAgentHealthTransitions.mockResolvedValue({ transitions: [], total_returned: 0, filters_applied: {} })
  api.getCanaryIronhandStatus.mockResolvedValue(unreadStatus.ironhand())
  api.getCanaryIronhandEvents.mockResolvedValue({ events: [], limit: 100, offset: 0, count: 0 })
  api.getSupplyAuditorStatus.mockResolvedValue(unreadStatus.supply())
  api.getSupplyAuditorEvents.mockResolvedValue(noEvents)
  api.getFederationSyncStatus.mockResolvedValue(unreadStatus.fed())
}

const opts = { global: { stubs: { teleport: true, Icon: true } } }

interface Case {
  name: string
  comp: any
  tab?: string
  /** the stat tiles that draw from what was not read, by their position */
  dashes: [string, number[]]
  /** tabs that must say "could not be read" */
  noticeTabs: string[]
  claims: (string | RegExp)[]
}

const CASES: Case[] = [
  { name: 'SagaTimeoutCheckerModal', comp: SagaTimeoutCheckerModal, tab: '.stm-tab', dashes: ['.stm-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Recent Activity', 'Pending Sagas', 'Frame Flow'],
    claims: ['all healthy', 'All healthy', 'fleet healthy', 'No pending settlements past deadline',
      'No cross-frame refunds in last 24h', /\b0 registries reporting\b/] },
  { name: 'CrossTegSweeperModal', comp: CrossTegSweeperModal, tab: '.cts-tab', dashes: ['.cts-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Recent Activity'], claims: ['all healthy', 'fleet healthy', /\b0 TEGs\b/, 'pending 0'] },
  { name: 'CanaryRebalancerModal', comp: CanaryRebalancerModal, tab: '.crm-tab', dashes: ['.crm-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Recent Activity', 'Funding Paths'],
    claims: ['all healthy', 'canary fleet healthy', 'No rebalancer fundings in last 24h'] },
  { name: 'CollusionWorkerModal', comp: CollusionWorkerModal, dashes: ['.cwm-stat-value', [2, 3]], noticeTabs: [],
    claims: ['all clean', 'No registries reporting yet'] },
  { name: 'CanaryJudgeModal', comp: CanaryJudgeModal, dashes: ['.cjm-stat-value', [3]], noticeTabs: [], claims: [] },
  { name: 'AgentCardPullSyncModal', comp: AgentCardPullSyncModal, tab: '.acps-tab', dashes: ['.acps-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Drift fields (24h)'], claims: [/\b0 field\(s\)/, 'No drift detected in the last 24h'] },
  { name: 'AgentHealthModal', comp: AgentHealthModal, tab: '.ahm-tab', dashes: ['.ahm-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Transition Matrix', 'Currently Down'],
    claims: ['All agents healthy', 'No transitions in last 24h', 'No agents currently in non-healthy state'] },
  { name: 'CanaryIronhandModal', comp: CanaryIronhandModal, dashes: ['.cim-stat-value', [3]], noticeTabs: [], claims: [] },
  { name: 'SupplyAuditorModal', comp: SupplyAuditorModal, tab: '.sam-tab', dashes: ['.sam-stat-value', [0, 1, 2, 3]],
    noticeTabs: ['Breach History'],
    claims: ['invariant holds', 'Invariant holds', 'No registries reporting yet', 'No SupplyInvariantBreach events',
      /across 0 registries/] },
  { name: 'FederationSyncModal', comp: FederationSyncModal, dashes: ['.fsm-stat-value', [0, 2, 3]], noticeTabs: [],
    claims: ['all clean', 'All peers fresh', 'No registries reporting yet', /\b0 stale\b/, /\bnever\b/] },
]

function claimsShown(text: string, claims: (string | RegExp)[]): string[] {
  return claims.filter((c) => (typeof c === 'string' ? text.includes(c) : c.test(text))).map(String)
}

describe('a partly unread status is said, not drawn as zero', () => {
  beforeEach(() => {
    for (const f of Object.values(api)) f.mockReset()
    answerUnread()
  })

  for (const c of CASES) {
    it(c.name, async () => {
      const w = mount(c.comp, opts)
      await flushPromises()
      const notice = w.find('[data-testid="unread-notice"]')
      expect(notice.exists(), 'the notice').toBe(true)
      expect(notice.text()).toContain('Could not be read:')
      expect(notice.text()).not.toContain('common.')
      const values = w.findAll(c.dashes[0])
      expect(c.dashes[1].map((i) => values[i].text()), 'the tiles of what was not read').toEqual(c.dashes[1].map(() => '—'))
      const seen = claimsShown(w.text(), c.claims)
      const silent: string[] = []
      for (const t of c.tab ? w.findAll(c.tab) : []) {
        await t.trigger('click')
        await flushPromises()
        seen.push(...claimsShown(w.text(), c.claims))
        // the page's own notice does not count: the tab has to say it in its own place
        const inTab = w.findAll('[data-read-failed]').filter((n) => n.attributes('data-testid') !== 'unread-notice')
        if (c.noticeTabs.includes(t.text().trim()) && !inTab.length) silent.push(t.text().trim())
      }
      expect({ drawn: [...new Set(seen)], silent }).toEqual({ drawn: [], silent: [] })
      w.unmount()
    })
  }

  it('the Workers panel: the notice, and no card is green or HEALTHY over an unread part', async () => {
    api.get.mockResolvedValue({ data: { summary: { total: 0, with_leader: 0, no_leader: 0 }, workers: [], snapshot_at: at } })
    const stubs = {
      Icon: true, CrossTegSweeperModal: true, CanaryJudgeModal: true, CanaryRebalancerModal: true,
      SagaTimeoutCheckerModal: true, SupplyAuditorModal: true, CollusionWorkerModal: true, FederationSyncModal: true,
      AgentHealthModal: true, CanaryIronhandModal: true, AgentCardPullSyncModal: true,
    }
    const w = mount(WorkerTasksPanel, { global: { stubs } })
    await flushPromises()
    const notice = w.find('[data-testid="unread-notice"]')
    expect(notice.text()).toContain('Prometheus')
    expect(notice.text()).toContain('the database')
    const pills = w.findAll('.wt-card--cts .wt-pill').map((p) => p.text())
    // the judge's and the IRONHAND canary's verdicts are their pass rates, which were read
    expect(pills.filter((p) => /^healthy$/i.test(p))).toEqual(['HEALTHY', 'HEALTHY'])
    expect(pills.filter((p) => /^unread$/i.test(p)).length).toBe(8)
    expect(w.findAll('.wt-card--cts.wt-card--ok').length).toBe(2)
    // a dash is never painted as a good figure
    expect(w.findAll('.wt-text-ok').filter((e) => e.text() === '—').map((e) => e.element.parentElement?.textContent)).toEqual([])
    w.unmount()
  })
})

describe('the local registry drawer does not say there are no events when the store did not answer', () => {
  async function drawer(answer: unknown) {
    for (const f of Object.values(api)) f.mockReset().mockRejectedValue(new Error('not asked here'))
    api.fetchLocalFederationEvents.mockResolvedValue(answer)
    const peer = { id: 0, name: 'here', peer_type: 'local', status: 'ACTIVE' }
    const w = mount(PeerDetailDrawer, { props: { open: false, peer: peer as any },
      global: { stubs: { teleport: true, Icon: true, PeerOrb: true, RegistryCardView: true } } })
    await w.setProps({ open: true })
    await w.findAll('.pdd-tab').find((t) => t.text().includes('Events'))!.trigger('click')
    await flushPromises()
    return w
  }

  it('nothing read: the read failed, no "No federation events"', async () => {
    const w = await drawer({ registry: 'here', aggregate_ids: [], events: null, count: null, unread: ['event_store'] })
    expect(w.find('[data-testid="pdd-events-unread"]').exists()).toBe(true)
    expect(w.text()).not.toContain('No federation events')
    w.unmount()
  })

  it('a part read: what was read is listed and the rest is named', async () => {
    const w = await drawer({ registry: 'here', aggregate_ids: [], count: 0, events: [], unread: ['event_store'] })
    expect(w.find('[data-testid="unread-notice"]').text()).toContain('Could not be read:')
    expect(w.text()).not.toContain('No federation events')
    w.unmount()
  })

  it('read and empty says so (control)', async () => {
    const w = await drawer({ registry: 'here', aggregate_ids: [], count: 0, events: [] })
    expect(w.text()).toContain('No federation events')
    expect(w.find('[data-testid="unread-notice"]').exists()).toBe(false)
    w.unmount()
  })
})

describe('the public counter says from when an older value is', () => {
  it('only a reading that is named as older has a time', () => {
    const counts = { total_events: 7, unique_agents: 2, event_counts: { A: 7 } }
    expect(statsAsOf({ ...counts, unread: ['event_store'], as_of: at })).toBe(at)
    expect(statsAsOf(counts)).toBeNull()
    expect(statsAsOf({ total_events: null, unique_agents: null, event_counts: null, unread: ['event_store'] })).toBeNull()
    expect(statsAsOf(null)).toBeNull()
  })
})

describe('an answer that read everything has no notice (control)', () => {
  it('the collusion screen with a fleet read and clean', async () => {
    for (const f of Object.values(api)) f.mockReset()
    const status = unreadStatus.collusion() as any
    delete status.unread
    status.per_registry = []
    status.errors_by_stage = {}
    Object.assign(status.summary, { cycles_24h: 0, errors_24h: 0, registries_reporting: 0 })
    api.getCollusionStatus.mockResolvedValue(status)
    api.getCollusionRings.mockResolvedValue({ rings: [], total_returned: 0, filters_applied: {} })
    const w = mount(CollusionWorkerModal, opts)
    await flushPromises()
    expect(w.find('[data-testid="unread-notice"]').exists()).toBe(false)
    expect(w.text()).toContain('all clean')
    w.unmount()
  })
})

describe('the words are there in every language', () => {
  const bundles: Record<string, any> = { en, de, es, fr, ja, ko, pt, ru, zh }
  for (const [lang, bundle] of Object.entries(bundles)) {
    it(lang, () => {
      const words = bundle.common.readFailed
      expect(words.sources).toContain('{places}')
      expect(words.label.trim()).not.toBe('')
      expect(Object.keys(words.place).sort()).toEqual(['database', 'event_store', 'prometheus', 'redis', 'teg'])   // teg: order 89-AN
      if (lang !== 'en') expect(words.sources).not.toBe(en.common.readFailed.sources)
    })
  }
})
