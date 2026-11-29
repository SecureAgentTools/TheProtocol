/**
 * V0669 T2 (order gwo_d9e0ead8, design DESIGN_2026-11-20_B_P6_SMALL_FIXES.md item 1; gwo_b81574c8): in member mode a vote is STORED in points (100 per unit of
 * weight), so his vote on EU proposal 5 read 119 in the Code changes tally while the presence side said 1.19. The Code changes list and a change's own page now
 * show a ballot's votes in the unit of the proposal (services/governanceQuorum.ballotFigure); the Senate's lists call the same function. One proposal is fed
 * to the Code changes list here and to the Senate's function in the source pin below; both expect 1.19. Stored numbers do not change.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ list: null as any, ballot: null as any, cfg: null as any, ppw: 100 }))
vi.mock('@/services/api/codeChanges', () => ({ listChanges: (...a: any[]) => h.list(...a), getBallot: (...a: any[]) => h.ballot(...a) }))
vi.mock('@/services/api/repoAccount', () => ({ getRepoAccount: () => Promise.resolve({ enabled: false }), linkRepoAccount: vi.fn() }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: false }) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({ replace: vi.fn(), push: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => {
  const real: any = await orig()
  return { ...real, useRegistryConfig: () => ({ ...real.useRegistryConfig(), config: ref(h.cfg), loaded: ref(true) }) }
})
vi.mock('@/composables/useMembership', () => ({ useMembership: () => ({ me: ref(null), stats: ref({ points_per_weight: h.ppw }), state: ref('ready'), load: vi.fn().mockResolvedValue(undefined), reload: vi.fn() }) }))

import CodeChanges from './CodeChanges.vue'
import { CONSOLE_PREFIX } from '@/services/codeChanges/pathRules'

const change = { id: 'cc_5', repository: 'theprotocol/AgentVault', paths: [CONSOLE_PREFIX + 'views/GuildBoard.vue'], title: 'A change', problem: 'p', mode: 'branch', branch: 'fix/x',
  commit: 'a'.repeat(40), order_id: null, order_status: null, proposer_did: 'did:theprotocol:eu.theprotocol.cloud:0fc15206-ca13-4257-884f-656866dd1bb1', proposer_name: 'Ada', proposer_gone: false,
  sensitive: false, state: 'balloting', proposal_id: 5, reviews: [], review_verdict: { approvals: 1, needed: 1, blockers: [], ok: true }, created_at: '2026-11-14T10:00:00Z', acceptance: { ok: true } }
const proposal = { id: 5, status: 'ACTIVE', votes_for: 119, votes_against: 0, total_voters: 1, quorum_percent: 10, pass_percent: 50 }
const mountIt = () => mount(CodeChanges, { global: { stubs: { Icon: true, CodeChangesTabs: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })

describe('the Code changes list shows a ballot in the unit of the proposal', () => {
  beforeEach(() => { h.cfg = { governance_weight_mode: 'member' }; h.ppw = 100; h.list = vi.fn().mockResolvedValue([change]); h.ballot = vi.fn().mockResolvedValue(proposal) })

  it('RED before: member mode, votes_for 119 reads 1.19 for, never 119', async () => {
    const w = mountIt(); await flushPromises()
    const t = w.find('.ccl-tally-t').text()
    expect(t).toContain('1.19 for'); expect(t).not.toContain('119')
  })
  it('the registry\'s own factor is used (points_per_weight 50: 2.38)', async () => {
    h.ppw = 50
    const w = mountIt(); await flushPromises()
    expect(w.find('.ccl-tally-t').text()).toContain('2.38 for')
  })
  it('a proposal decided in lock units keeps them, even on a registry now in member mode', async () => {
    h.ballot = vi.fn().mockResolvedValue({ ...proposal, tally_weight_mode: 'lock' })
    const w = mountIt(); await flushPromises()
    expect(w.find('.ccl-tally-t').text()).toContain('119 for')
  })
  it('control: a registry in lock mode shows the votes as they are', async () => {
    h.cfg = { governance_weight_mode: 'lock' }
    const w = mountIt(); await flushPromises()
    expect(w.find('.ccl-tally-t').text()).toContain('119 for')
  })
})

describe('every place a ballot\'s votes show calls the one function', () => {
  const read = (f: string) => fs.readFileSync(path.resolve(__dirname, f), 'utf8')
  it('the Senate\'s voteAmount calls ballotFigure; the Code changes list and a change\'s own page call it through useBallotUnit', () => {
    expect(read('SenateFloor.vue')).toMatch(/ballotFigure\(/)
    for (const f of ['CodeChanges.vue', 'CodeChangeView.vue']) { expect(read(f)).toMatch(/useBallotUnit\(\)/); expect(read(f)).toMatch(/figure\(/) }
    expect(read('../composables/useBallotUnit.ts')).toMatch(/ballotFigure\(/)
    for (const f of ['MissionControl.vue', 'AgentDetails.vue']) { expect(read(f)).toMatch(/useBallotUnit\(\)/); expect(read(f)).not.toMatch(/\{\{ p\.votes_(for|against) \|\| 0 \}\}/) }   // the raw points are gone from every list
  })
  it('the one proposal (119 points) reads 1.19 through the function all three call', async () => {
    const { ballotFigure } = await import('@/services/governanceQuorum')
    expect(ballotFigure(proposal.votes_for, {}, { memberModeNow: true, pointsPerWeight: 100, locale: 'en' })).toBe('1.19')
  })
})
