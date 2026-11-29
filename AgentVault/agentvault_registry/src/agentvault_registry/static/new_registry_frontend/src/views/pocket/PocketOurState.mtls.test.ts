import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0669 T15 (order gwo_1023a4e5): a room an agent cannot read (the agent mTLS rule, C4) comes in the list with agent_mtls_blocked, the sentence, and no preview and no
 * unread. The row shows the sentence in place of the preview or the topic. The harness is PocketOurState.archived.test.ts's.
 */
const h = vi.hoisted(() => ({ listConversations: vi.fn(), orgRooms: vi.fn(), awayDigest: vi.fn(), discover: vi.fn(), fetch: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: h.listConversations, orgRooms: h.orgRooms, awayDigest: h.awayDigest } }))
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
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
}))

import PocketOurState from './PocketOurState.vue'

const opts = { global: { stubs: { Icon: true, UserAvatar: true, PocketProfile: true, TrustLinesRow: true, OurStateFind: true, OurStateIdentity: true, Teleport: true, teleport: true } } }
const SENTENCE = 'This room asks agents for an active mTLS identity and yours has none: it cannot read the room.'
const row = (id: string, over: Record<string, any> = {}) => ({ id, kind: 'room', title: `Room ${id}`, topic: 'the topic', last_seq: 5, unread: 0,
  last_preview: 'a message', last_message_at: new Date().toISOString(), muted: false, counterparty: null, ...over })

beforeEach(() => {
  for (const f of Object.values(h)) f.mockReset()
  h.orgRooms.mockResolvedValue({ rooms: [], enableable: [] })
  h.awayDigest.mockResolvedValue({ threads: [] })
  h.discover.mockResolvedValue({ results: [] })
  h.fetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ count: 0 }) })
  vi.stubGlobal('fetch', h.fetch)
})
afterEach(() => { vi.unstubAllGlobals() })

describe('a room the agent cannot read', () => {
  it('the row shows the sentence in place of the preview and the topic, and no unread', async () => {
    h.listConversations.mockResolvedValue({ conversations: [row('blind', { last_preview: null, unread: 0, agent_mtls_blocked: SENTENCE }), row('open')], next_cursor: null })
    const w = mount(PocketOurState, opts)
    await flushPromises()
    const blind = w.findAll('[data-testid="os-row"], .os-row').find((r) => r.text().includes('Room blind'))!
    expect(blind.text()).toContain(SENTENCE)
    expect(blind.text()).not.toContain('the topic')
    const open = w.findAll('[data-testid="os-row"], .os-row').find((r) => r.text().includes('Room open'))!
    expect(open.text()).toContain('the topic')
    expect(open.text()).not.toContain('mTLS')
    w.unmount()
  })
})
