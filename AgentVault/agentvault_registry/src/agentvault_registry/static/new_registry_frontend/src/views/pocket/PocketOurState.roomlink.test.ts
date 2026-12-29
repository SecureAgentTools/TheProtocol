import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0690 90-RM (C1): a room's link opens the chat list with the card of what it opens; joining opens the room and takes the
 * link out of the address, and so does closing the card. The harness is PocketOurState.joinStates.test.ts's.
 */
const h = vi.hoisted(() => ({ listConversations: vi.fn(), orgRooms: vi.fn(), awayDigest: vi.fn(), discover: vi.fn(), fetch: vi.fn(),
  look: vi.fn(), join: vi.fn() }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: h.listConversations, orgRooms: h.orgRooms,
  awayDigest: h.awayDigest, lookRoomLink: h.look, joinByRoomLink: h.join } }))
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

import { createMemoryHistory, createRouter, type Router } from 'vue-router'
import PocketOurState from './PocketOurState.vue'

const opts = { global: { stubs: { Icon: true, UserAvatar: true, PocketProfile: true, TrustLinesRow: true, OurStateFind: true, OurStateIdentity: true, Teleport: true, teleport: true } } }
const SECRET = 'S'.repeat(32)
beforeEach(() => {
  for (const f of Object.values(h)) if (typeof f === 'function') (f as any).mockReset()
  h.listConversations.mockResolvedValue({ conversations: [], next_cursor: null })
  h.orgRooms.mockResolvedValue({ rooms: [], enableable: [] })
  h.awayDigest.mockResolvedValue({ threads: [] })
  h.discover.mockResolvedValue({ results: [] })
  h.fetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ count: 0 }) })
  h.look.mockResolvedValue({ title: 'Night shift', topic: null, owner: 'ana', members: 2, in_room: false })
  vi.stubGlobal('fetch', h.fetch)
})
afterEach(() => { vi.unstubAllGlobals() })

const Empty = { render: () => null }
let router: Router
const settle = async () => { await new Promise((f) => setTimeout(f, 20)); await flushPromises() }
/** Somebody comes from the front page and opens the chat list, with or without a link: a real router, so Back means Back. */
async function list(query: Record<string, string> = { roomlink: SECRET, host: 'https://b.example', find: '' }) {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Empty },
    { path: '/pocket/ourstate', component: Empty }, { path: '/pocket/ourstate/:id', component: Empty }] })
  await router.push('/')
  await router.push({ path: '/pocket/ourstate', query })
  const w = mount(PocketOurState, { global: { ...opts.global, plugins: [router] } })
  await flushPromises()
  return w
}

describe('a room link on the chat list', () => {
  it('shows the card, joins on the press and opens the room; Back does not lead to the used link', async () => {
    h.join.mockResolvedValue({ conversation_id: 'copy3' })
    const w = await list()
    expect(w.text()).toContain('Night shift')
    expect(h.look).toHaveBeenCalledWith('tok', SECRET, 'https://b.example')
    await w.find('[data-testid="room-link-join"]').trigger('click')
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/pocket/ourstate/copy3')
    router.back()
    await settle()
    expect(router.currentRoute.value.fullPath).toBe('/')
    w.unmount()
  })

  it('closing the card drops the link too, and a list without a link has no card', async () => {
    const w = await list()
    await w.find('[data-testid="room-link-close"]').trigger('click')
    await settle()
    expect(router.currentRoute.value.query).toEqual({ find: '' })
    expect(w.find('[data-testid="room-link-card"]').exists()).toBe(false)
    w.unmount()
    const o = await list({})
    expect(o.find('[data-testid="room-link-card"]').exists()).toBe(false)
    o.unmount()
  })
})
