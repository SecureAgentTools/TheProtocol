/**
 * 84-PS, B5 (the Pocket discovery, 83-PD): the senate sheet opened from a link (`#/pocket/home?sheet=senate`, a fresh tab) showed
 * "Voting as" empty and no proposal. PocketShell sets the sheet open while it is being set up, so PocketSenate is created ALREADY
 * open; its watcher on `open` fired only on a change, so nothing was ever read. The sheet loads its proposals however it is opened.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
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

import PocketSenate from './PocketSenate.vue'

const stubs = { Icon: true, MembershipPanel: true, VotePermissionNotice: true, StepUpConfirm: true }
const OPEN = [{ id: 'p1', title: 'Raise the cap', status: 'active' }, { id: 'p2', title: 'Name a steward', status: 'voting' }]

beforeEach(() => {
  h.proposals.mockReset(); h.votes.mockReset()
  h.proposals.mockResolvedValue(OPEN); h.votes.mockResolvedValue([])
})

describe('the senate sheet reads its proposals however it is opened', () => {
  it('created already open (a link): the proposals are read and listed (RED before: nothing was read)', async () => {
    const w = mount(PocketSenate, { props: { open: true }, global: { stubs } })
    await flushPromises()
    expect(h.proposals).toHaveBeenCalledTimes(1)
    expect(w.findAll('[data-testid="pn-proposal"]').map((r) => r.text())).toEqual([expect.stringContaining('Raise the cap'), expect.stringContaining('Name a steward')])
    expect(w.find('select').element && (w.find('select').element as HTMLSelectElement).value).toBe('did:theprotocol:a:1')
  })

  it('the control: created closed it reads nothing; opened, it reads once', async () => {
    const w = mount(PocketSenate, { props: { open: false }, global: { stubs } })
    await flushPromises()
    expect(h.proposals).not.toHaveBeenCalled()
    await w.setProps({ open: true })
    await flushPromises()
    expect(h.proposals).toHaveBeenCalledTimes(1)
    expect(w.findAll('[data-testid="pn-proposal"]')).toHaveLength(2)
  })
})
