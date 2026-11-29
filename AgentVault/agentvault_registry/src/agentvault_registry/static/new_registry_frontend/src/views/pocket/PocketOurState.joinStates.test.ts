import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0670 70-C7 (order gwo_3a94e549): a room under Requests says which request it is. The reader's own request to join waits for
 * the room's moderators (Withdraw, never Accept); a room the reader moderates where someone waits says how many and opens the
 * room, where each request is answered on its line; an invitation and a direct message's request keep Accept and Decline.
 * BASE (the cut 5a91e9e66): Accept and Decline on every row. The harness is PocketOurState.mtls.test.ts's.
 */
const h = vi.hoisted(() => ({ listConversations: vi.fn(), orgRooms: vi.fn(), awayDigest: vi.fn(), discover: vi.fn(), fetch: vi.fn(),
  decline: vi.fn(), accept: vi.fn(), push: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: h.listConversations, orgRooms: h.orgRooms,
  awayDigest: h.awayDigest, decline: h.decline, accept: h.accept } }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: h.discover } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok' }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: () => {} }))
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourstate') }) }
})
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, path: '/pocket/ourstate' }),
  useRouter: () => ({ push: h.push, replace: vi.fn().mockResolvedValue(undefined) }),
}))

import PocketOurState from './PocketOurState.vue'

const opts = { global: { stubs: { Icon: true, UserAvatar: true, PocketProfile: true, TrustLinesRow: true, OurStateFind: true, OurStateIdentity: true, Teleport: true, teleport: true } } }
const row = (id: string, over: Record<string, any> = {}) => ({ id, kind: 'room', title: `Room ${id}`, topic: null, last_seq: 5, unread: 0,
  last_preview: null, last_message_at: new Date().toISOString(), muted: false, counterparty: null, waiting_joins: 0, invitation: false,
  my_state: 'pending', ...over })

beforeEach(() => {
  for (const f of Object.values(h)) f.mockReset()
  h.orgRooms.mockResolvedValue({ rooms: [], enableable: [] })
  h.awayDigest.mockResolvedValue({ threads: [] })
  h.discover.mockResolvedValue({ results: [] })
  h.fetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ count: 0 }) })
  h.push.mockResolvedValue(undefined)
  vi.stubGlobal('fetch', h.fetch)
})
afterEach(() => { vi.unstubAllGlobals() })

async function requestsLane(rows: any[]) {
  h.listConversations.mockImplementation(async (_t: string, lane: string) =>
    ({ conversations: lane === 'requests' ? rows : [], next_cursor: null }))
  const w = mount(PocketOurState, opts)
  await flushPromises()
  await w.find('[data-testid="os-lane-requests"]').trigger('click')
  await flushPromises()
  return w
}

describe('V0670 70-C7: a room under Requests says which request it is', () => {
  it('the reader\'s own request waits for the moderators: Withdraw, never Accept', async () => {
    const w = await requestsLane([row('mine')])
    const r = w.find('[data-testid="os-join-waits-mine"]')
    expect(r.exists()).toBe(true)
    expect(r.text()).toContain('waits for the room\'s moderators')
    expect(w.find('[data-testid="os-accept-mine"]').exists()).toBe(false)
    h.decline.mockResolvedValue({ my_state: 'left' })
    await w.find('[data-testid="os-withdraw-mine"]').trigger('click')
    await flushPromises()
    expect(h.decline).toHaveBeenCalledWith('tok', 'mine')
    expect(h.accept).not.toHaveBeenCalled()
    w.unmount()
  })

  it('a room the reader moderates where two wait: how many, and the room opens to answer them', async () => {
    const w = await requestsLane([row('ops', { my_state: 'active', waiting_joins: 2 })])
    const r = w.find('[data-testid="os-joins-waiting-ops"]')
    expect(r.exists()).toBe(true)
    expect(r.text()).toContain('2 waiting to join')
    expect(w.find('[data-testid="os-accept-ops"]').exists()).toBe(false)
    await w.find('[data-testid="os-open-joins-ops"]').trigger('click')
    expect(h.push).toHaveBeenCalledWith('/pocket/ourstate/ops')
    w.unmount()
  })

  it('an invitation and a direct message\'s request keep Accept and Decline (the controls)', async () => {
    const w = await requestsLane([row('inv', { invitation: true }), row('dm', { kind: 'dm', counterparty: { ptype: 'developer', name: 'x' } })])
    expect(w.find('[data-testid="os-accept-inv"]').exists()).toBe(true)
    expect(w.find('[data-testid="os-accept-dm"]').exists()).toBe(true)
    expect(w.find('[data-testid="os-join-waits-inv"]').exists()).toBe(false)
    w.unmount()
  })
})
