/**
 * V0685 85-PM: Governance is a place (a tab if the person put it on the bar, otherwise a row in the Menu's Go to). It hosts the senate's
 * proposals and votes in the page's own flow: the sheet's content, no scrim or grip. BASE: only a sheet opened from Home's VOTE door.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ proposals: vi.fn(), votes: vi.fn() }))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: h.proposals, getMyVotes: h.votes, vote: vi.fn() } }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => undefined }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({ credAgents: ref([{ did: 'did:theprotocol:a:1', name: 'Mine' }]), noAgentReason: ref(''), ensureAgentFor: vi.fn(async () => false) }),
}))
vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => ({ config: ref(null) }) }))
vi.mock('@/composables/useMembership', () => ({ useMembership: () => ({ reload: vi.fn() }) }))
vi.mock('@/composables/useThisDeviceApproval', () => ({ useThisDeviceApproval: () => ({ canSign: ref(false), check: vi.fn(), approve: vi.fn() }) }))

import PocketGovernance from './PocketGovernance.vue'

const stubs = { Icon: true, MembershipPanel: true, VotePermissionNotice: true, StepUpConfirm: true }

describe('the Governance page', () => {
  it('lists the open proposals in the page\'s own flow, with its own title and no sheet chrome', async () => {
    h.proposals.mockResolvedValue([{ id: 'p1', title: 'Raise the cap', status: 'active' }])
    h.votes.mockResolvedValue([])
    const w = mount(PocketGovernance, { global: { stubs } })
    await flushPromises()
    expect(w.find('h1').text()).toContain('Governance')
    expect(w.findAll('[data-testid="pn-proposal"]').map((r) => r.text())).toEqual([expect.stringContaining('Raise the cap')])
    expect(w.find('.pn-scrim').exists()).toBe(false)
    expect(w.find('.pn-grip').exists()).toBe(false)
    expect(w.find('.pn-sheet').exists()).toBe(false)
    expect(w.find('.pn-inline').attributes('role')).toBe('region')
  })

  it('says so when nothing is open for voting', async () => {
    h.proposals.mockResolvedValue([]); h.votes.mockResolvedValue([])
    const w = mount(PocketGovernance, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="pn-empty"]').exists()).toBe(true)
  })
})
