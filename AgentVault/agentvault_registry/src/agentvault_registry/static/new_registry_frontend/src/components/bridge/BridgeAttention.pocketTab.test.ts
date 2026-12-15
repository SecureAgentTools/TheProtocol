/**
 * V0685 85-PM (design 84-PM section 5): Needs you is a tab with three views, and its badge counts what waits on a DECISION. A host that
 * counts decisions only (Pocket's shell) gets a number that notices never raise: an unread notice is a dot on the tab, not a count.
 * The queue also runs in the page's own flow (`inline`), without the sheet's scrim, header or close. BASE (V0684 cut): neither prop; the
 * count added the unread notifications and the queue was a sheet only.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ unread: { n: 0 },
  getProposals: vi.fn(), getMyVotes: vi.fn(), mine: vi.fn(), guildMine: vi.fn(), getMyStakingStats: vi.fn(),
  getAttestationsByDid: vi.fn(), getAgentDisputes: vi.fn(), listPending: vi.fn(),
}))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: h.getProposals, getMyVotes: h.getMyVotes } }))
vi.mock('@/services/api/workflows', () => ({ workflowsApi: { mine: async () => ({ workflows: [] }), get: async () => ({ steps: [] }) } }))   // V0685 85-PM2: no run, no network
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: h.mine } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { mine: h.guildMine } }))
vi.mock('@/services/api/staking', () => ({ stakingApi: { getMyStakingStats: h.getMyStakingStats } }))
vi.mock('@/services/api/attestations', () => ({ attestationsApi: { getAttestationsByDid: h.getAttestationsByDid } }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: { getAgentDisputes: h.getAgentDisputes } }))
vi.mock('@/services/api/fundingAdmin', () => ({ fundingAdminService: { listPending: h.listPending } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:test:agent-1', name: 'Agent One' }, isAdmin: false }) }))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ get unreadCount() { return h.unread.n }, items: [] }) }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({ ensureAgentToken: async () => 'far.jwt', lastAgentError: {} }) }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (x: unknown) => String(x) }) }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, f?: unknown) => (typeof f === 'string' ? f : k), tp: (k: string, f?: unknown) => (typeof f === 'string' ? f : k) }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/services/agentCredentialsStore', () => ({
  agentCredentialsStore: {
    isSealedLocked: () => false,
    // one agent homed on another registry: the panel asks that registry what waits there
    getAllCredentials: () => ({}),   // no agent elsewhere: only this registry's reads count
  },
}))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))

import BridgeAttention from './BridgeAttention.vue'

// the queue loads when it is shown (the shell's hidden copy loads on a 1.2 s timer; the count is the same)
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
function answeredEmpty() {
  for (const f of Object.values(h)) if (typeof (f as any).mockReset === 'function') { (f as any).mockReset(); (f as any).mockResolvedValue([]) }
  h.getMyStakingStats.mockResolvedValue({})
}
async function shown(props: Record<string, unknown>) {
  const w = mount(BridgeAttention, { props: { ...props, show: false }, global: { stubs: { Icon: true } } })
  await w.setProps({ show: true })
  await settle()
  return w
}
const lastCount = (w: ReturnType<typeof mount>) => { const c = (w.emitted('count') || []).map((e) => e[0]); return c[c.length - 1] }

beforeEach(() => { h.unread.n = 0; answeredEmpty() })

describe('decisions only', () => {
  it('unread notices are not in the count (a notice is a dot on the tab, never a number)', async () => {
    h.unread.n = 5
    const w = await shown({ decisionsOnly: true })
    expect(lastCount(w)).toBe(0)
  })

  it('the control: without it the count still adds the notices (the bridge keeps its own count)', async () => {
    h.unread.n = 5
    const w = await shown({})
    expect(lastCount(w)).toBe(5)
  })

  it('the queue draws no "unread notifications" row: the Notices view is the door to them', async () => {
    h.unread.n = 5
    const w = await shown({ decisionsOnly: true, unreadDoor: true })
    expect(w.find('[data-testid="bat-unread"]').exists()).toBe(false)
    const plain = await shown({ unreadDoor: true })
    expect(plain.find('[data-testid="bat-unread"]').exists()).toBe(true)
  })

  it('a decision still counts (an open vote)', async () => {
    h.getProposals.mockResolvedValue([{ id: 'p1', title: 'Raise the cap', status: 'active', votingEnd: new Date(Date.now() + 3600_000).toISOString() }])
    h.getMyVotes.mockResolvedValue([])
    h.unread.n = 5
    const w = await shown({ decisionsOnly: true })
    expect(lastCount(w)).toBe(1)
  })
})

describe('inline: the queue in the page\'s own flow', () => {
  it('has no scrim, no header and no close, and is a region, not a dialog', async () => {
    const w = await shown({ inline: true })
    expect(w.find('.bat-scrim').exists()).toBe(false)
    expect(w.find('.bat-hdr').exists()).toBe(false)
    const sec = w.find('section.bat')
    expect(sec.attributes('role')).toBe('region')
    expect(sec.attributes('aria-modal')).toBeUndefined()
    expect(w.find('[data-testid="bridge-attention"]').classes()).toContain('bat-inline')
  })

  it('the control: as a sheet it is a modal dialog with a scrim and a header', async () => {
    const w = await shown({})
    expect(w.find('.bat-scrim').exists()).toBe(true)
    expect(w.find('.bat-hdr').exists()).toBe(true)
    expect(w.find('section.bat').attributes('role')).toBe('dialog')
  })
})
