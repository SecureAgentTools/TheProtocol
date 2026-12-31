import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * 91-CO (C10): a new line in OurChat reads its one row and moves it to the top. Before, every line read the threads, the
 * requests, the organizations' rooms and the digest again, and what "Load more" had brought was gone.
 */
const h = vi.hoisted(() => ({
  listConversations: vi.fn(), orgRooms: vi.fn(), awayDigest: vi.fn(), discover: vi.fn(), unreadCount: vi.fn(),
  fold: vi.fn(), stream: {} as Record<string, any>,
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: { listConversations: h.listConversations, orgRooms: h.orgRooms, awayDigest: h.awayDigest, unreadCount: h.unreadCount },
}))
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: h.discover } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok' }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: (handlers: any) => { h.stream = handlers } }))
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
import { OURCHAT_LIST_FOLD } from '@/services/chat/listFold'
import { ref } from 'vue'

const opts = () => ({
  global: {
    provide: { [OURCHAT_LIST_FOLD as symbol]: { twoPane: ref(true), folded: ref(false), canFold: ref(true), toggle: () => {}, setUnread: h.fold } },
    stubs: { Icon: true, UserAvatar: true, PocketProfile: true, TrustLinesRow: true, OurStateFind: true, OurStateIdentity: true,
      Teleport: true, teleport: true },
  },
})
const row = (id: string, minute: number, extra: Record<string, any> = {}) => ({
  id, kind: 'dm', title: id, unread: 0, last_message_at: `2026-12-28T10:${String(minute).padStart(2, '0')}:00+00:00`,
  last_preview: `words of ${id}`, counterparty: { ptype: 'developer', name: id }, ...extra,
})
const lanes = () => h.listConversations.mock.calls.map((c) => [c[1], c[2], c[4]])
const titles = (w: any) => w.findAll('[data-testid^="os-row-"]').map((e: any) => e.attributes('data-testid')!.slice(7))

async function start(first: any[], more?: any[]) {
  h.listConversations.mockImplementation(async (_t: string, _lane: string, cursor?: string) =>
    cursor ? { conversations: more || [], next_cursor: null } : { conversations: first, next_cursor: more ? 'c1' : null })
  const w = mount(PocketOurState, opts())
  await flushPromises()
  return w
}
const line = async (id: string) => { h.stream.onMessage({ conversation_id: id }) }
const wait = async () => { await vi.advanceTimersByTimeAsync(600); await flushPromises() }

describe('the OurChat list changes one row', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    for (const f of Object.values(h)) if (typeof f === 'function') (f as any).mockReset()
    h.orgRooms.mockResolvedValue({ rooms: [], enableable: [] })
    h.awayDigest.mockResolvedValue({ threads: [] })
    h.discover.mockResolvedValue({ results: [] })
    h.unreadCount.mockResolvedValue({ messages: 7, threads: 2, requests: 3 })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) }))
  })
  afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })

  it('takes both numbers from the unread count, and asks no second list for the requests', async () => {
    const w = await start([row('a', 9)])
    expect(lanes()).toEqual([['active', undefined, undefined]])
    expect(h.fold).toHaveBeenLastCalledWith(7)
    expect(w.text()).toContain('3')
    w.unmount()
  })

  it('reads the one row of a new line and puts it on top; lines within half a second go in one read', async () => {
    const w = await start([row('a', 9), row('b', 8), row('c', 7)])
    h.listConversations.mockClear(); h.orgRooms.mockClear(); h.awayDigest.mockClear()
    h.listConversations.mockResolvedValue({ conversations: [row('c', 30), row('b', 31)], next_cursor: null, by_ids: true })
    await line('c'); await line('b'); await line('c')
    expect(h.listConversations).not.toHaveBeenCalled()
    await wait()
    expect(lanes()).toEqual([['active', undefined, ['c', 'b']]])
    expect(titles(w)).toEqual(['b', 'c', 'a'])
    expect(h.orgRooms).not.toHaveBeenCalled()
    expect(h.awayDigest).not.toHaveBeenCalled()
    w.unmount()
  })

  it('keeps what "Load more" brought in', async () => {
    const w = await start([row('a', 9), row('b', 8)], [row('old', 1)])
    await w.find('.os-more').trigger('click'); await flushPromises()
    h.listConversations.mockResolvedValue({ conversations: [row('b', 30)], next_cursor: null, by_ids: true })
    await line('b'); await wait()
    expect(titles(w)).toEqual(['b', 'a', 'old'])
    w.unmount()
  })

  it('takes a row away that the registry no longer answers', async () => {
    const w = await start([row('a', 9), row('b', 8)])
    h.listConversations.mockResolvedValue({ conversations: [], next_cursor: null, by_ids: true })
    await line('a'); await wait()
    expect(titles(w)).toEqual(['b'])
    w.unmount()
  })

  it('reads the list anew on a registry that knows no ids', async () => {
    const w = await start([row('a', 9), row('b', 8)])
    h.listConversations.mockClear()
    h.listConversations.mockResolvedValue({ conversations: [row('b', 30), row('a', 9)], next_cursor: null })
    await line('b'); await wait()
    expect(lanes()).toEqual([['active', undefined, ['b']], ['active', undefined, undefined]])
    expect(titles(w)).toEqual(['b', 'a'])
    w.unmount()
  })

  it('after a gap reads the first page again and keeps what was loaded below it', async () => {
    const first = Array.from({ length: 30 }, (_, i) => row(`r${i}`, 59 - i))
    const w = await start(first, [row('old', 1)])
    await w.find('.os-more').trigger('click'); await flushPromises()
    h.listConversations.mockResolvedValue({ conversations: [row('new', 59), ...first.slice(0, 29)], next_cursor: 'c2' })
    h.stream.onResync(); await flushPromises()
    const got = titles(w)
    expect(got[0]).toBe('new')
    expect(got.slice(-2)).toEqual(['r29', 'old'])
    expect(got.length).toBe(32)
    w.unmount()
  })

  it('asks an older registry for the requests list, as before', async () => {
    h.unreadCount.mockResolvedValue({ messages: 2, threads: 1 })
    const w = await start([row('a', 9)])
    expect(lanes().map((c) => c[0])).toEqual(['active', 'requests'])
    expect(h.fold).toHaveBeenLastCalledWith(2)
    w.unmount()
  })
})
