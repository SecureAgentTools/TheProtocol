/**
 * V0679 79-GP (sessionlogs2026/handins_v0679/79-GP_phase1.md, A4 and B9; the lead's ruling, work room seq 3350): the phone board.
 * A4: an admin's Board read the newest 200 orders of every state (on EU 2026-11-28: 7 of the 28 open orders), and each card named its poster by a
 *     shortened DID. Each status tab now reads its own list for everyone; a card names the firm, or the agent by the name its list gives, never a DID.
 * B9: the tabs the phone board shares with the work desk carry the desk's names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const TREASURY = 'did:theprotocol:eu.test:orgtreasury-sessions'
const LEAD = 'did:theprotocol:eu.test:session-lead'
const NAMELESS = 'did:theprotocol:eu.test:no-card-0009'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

const row = (id: string, extra: Record<string, unknown> = {}) => ({ id, title: `Order ${id}`, status: 'open', bounty: '5', currency: 'ECU',
  poster_did: LEAD, worker_did: null, bid_count: 0, poster_org_id: null, poster_org_name: null, created_at: '2026-11-28T10:00:00Z', ...extra })
const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true } } }
const cards = (w: any) => w.findAll('.gld-card')

function signIn(admin: boolean) {
  h.auth = { token: 'dev-tok', isAuthenticated: true, user: { id: 2, is_admin: admin }, isAdmin: admin, agentToken: null, activeAgent: null }
}

describe('the phone board, polished (V0679 79-GP)', () => {
  beforeEach(() => {
    h.guild = {}
    h.route.query = {}
    signIn(false)
  })

  it("A4: an admin's Board lists every open order, never the open ones among the newest page of all orders", async () => {
    signIn(true)
    h.guild.board = vi.fn(async (st: string) => ({ orders: st === 'open' ? [row('gwo_a'), row('gwo_b'), row('gwo_c')] : [], total: 3, names: {} }))
    h.guild.adminOrders = vi.fn(async () => ({ orders: [row('gwo_a'), row('gwo_x', { status: 'settled' }), row('gwo_y', { status: 'settled' })],
      total: 3, escrow_held: '15', enabled: true, fee_bps: 250, names: {} }))
    const w = mount(GuildBoard, opts); await flushPromises()
    expect(cards(w).map((c: any) => c.find('.gld-card-title').text())).toEqual(['Order gwo_a', 'Order gwo_b', 'Order gwo_c'])
    w.unmount()
  })

  it('A4: a card names the firm, or the agent by the name its list gives, never a DID', async () => {
    h.guild.board = vi.fn(async (st: string) => ({ total: 3, names: { [LEAD]: 'session-lead', [TREASURY]: 'TheProtocol Sessions Treasury', [NAMELESS]: null },
      orders: st === 'open' ? [row('gwo_f', { poster_did: TREASURY, poster_org_id: 'o1', poster_org_name: 'TheProtocol Sessions' }),
        row('gwo_l'), row('gwo_n', { poster_did: NAMELESS })] : [] }))
    const w = mount(GuildBoard, opts); await flushPromises()
    const [firm, lead, nameless] = cards(w)
    expect(firm.find('[data-testid="gld-firm-chip"]').text()).toContain('TheProtocol Sessions')
    expect(firm.find('[data-testid="gld-card-poster"]').exists()).toBe(false)   // the firm is the poster's name
    expect(lead.find('[data-testid="gld-card-poster"]').text()).toBe('session-lead')
    expect(nameless.find('[data-testid="gld-card-poster"]').text()).toBe('an agent with no name')
    expect(w.find('.gld-list, .gld-orders').text()).not.toContain('did:')
    w.unmount()
  })

  it("B9: the tabs it shares with the work desk carry the desk's names", async () => {
    signIn(true)
    const w = mount(GuildBoard, opts); await flushPromises()
    expect(w.findAll('button.gld-tab').map((b: any) => b.text())).toEqual(['Board', 'Network', 'In progress', 'Settled', 'My work', 'All'])
    w.unmount()
  })
})
