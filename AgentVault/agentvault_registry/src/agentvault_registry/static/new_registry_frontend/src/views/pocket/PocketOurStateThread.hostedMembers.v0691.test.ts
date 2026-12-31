import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691: a room that takes members from other registries (kind "room") has no organization member sheet: GET
 * /chat/conversations/{id}/members answers 409 there. The thread's "Members" row and the role picker in "Room settings"
 * asked that sheet. In such a room they now use the room's own member list, the one its panel reads.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  putThread: vi.fn(),
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const c = { get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: h.putThread, dropThread: vi.fn(),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', user: { developer_id: 1 }, agentToken: null }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: () => {} }))
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourchat') }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([]), ensureAgentFor: vi.fn().mockResolvedValue(null), noAgentReason: ref(''), sealedLocked: ref(false) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ params: { id: 'cA' }, query: {}, path: '/pocket/ourchat/cA' })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
}
const member = (key: string, name: string, state = 'active') => ({ key, name, state, ptype: key.startsWith('dev:') ? 'developer'
  : key.startsWith('agt:') ? 'agent' : 'remote', role: state === 'active' ? 'member' : 'invited', can_post: true })
const FAR = 'rem:agt:did:x:far@https://other.test'
const info = { id: 'room1', hosted_here: true, address: 'room1@here.test', join_rule: 'invite', my_role: 'owner', i_moderate: true,
  member_count: 4, members: [member('dev:1', 'Me'), member('dev:2', 'Mira'), member('agt:did:x:lead', 'lead'), member(FAR, 'far'),
    member('dev:9', 'Asked', 'pending')] }
const thread = (kind: string) => ({ messages: [], last_seq: 0, page_bound: 40, kind, my_state: 'active', my_last_read_seq: 0,
  room: { title: 'The room', mode: 'open', my_role: 'owner', my_is_operator: false, my_can_post: true, member_count: 4, org_id: 'org1' } })
const mounted: { unmount: () => void }[] = []
async function openThread(id: string) {
  h.route!.params.id = id
  const w = mount(PocketOurStateThread, opts)
  mounted.push(w)
  await flushPromises()
  return w
}
async function pick(w: any, row: string) {
  await w.find('[data-testid="ost-menu"]').trigger('click')
  await flushPromises()
  await w.find(`[data-testid="${row}"]`).trigger('click')
  await flushPromises()
}
const holders = (w: any) => w.findAll('[data-testid^="room-role-holder-"]').map((e: any) => e.attributes('data-testid').slice('room-role-holder-'.length))

describe('a room with members from elsewhere: its members come from the room, not from the organization sheet', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.putThread.mockReset().mockResolvedValue(false)
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
    h.chat.getMessages = vi.fn((_t: string, id: string) => Promise.resolve(thread(id === 'orgroom' ? 'org' : 'room')))
    h.chat.roomInfo = vi.fn().mockResolvedValue(info)
    h.chat.roomRoles = vi.fn().mockResolvedValue({ roles: [], may_set: true })
    h.chat.roomMembers = vi.fn((_t: string, id: string) => (id === 'orgroom'
      ? Promise.resolve({ members: [{ key: 'dev:7', name: 'Org person', ptype: 'developer', developer_id: 7, can_post: true }] })
      : Promise.reject(Object.assign(new Error('409'), { status: 409, detail: 'member sheets exist only for org rooms' }))))
  })
  afterEach(() => { for (const w of mounted.splice(0)) w.unmount(); vi.unstubAllGlobals() })

  it('"Members" opens the list of the room\'s own panel: no organization sheet, no refusal', async () => {
    const w = await openThread('room1')
    expect(w.find('[data-testid="room-members"]').exists()).toBe(false)          // the panel starts closed
    await pick(w, 'ost-room-members')
    expect(w.find('[data-testid="room-members"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-members"]').exists()).toBe(false)
    expect(h.chat.roomMembers).not.toHaveBeenCalled()
    expect(w.text()).not.toContain('member sheets exist only for org rooms')
  })

  it('"Room settings" offers the seated members as a role\'s holders, remote ones too, a waiting seat not', async () => {
    const w = await openThread('room1')
    await pick(w, 'ost-room-settings')
    expect(holders(w)).toEqual(['dev:1', 'dev:2', 'agt:did:x:lead', FAR])
    expect(h.chat.roomMembers).not.toHaveBeenCalled()
  })

  it("an organization's room keeps its sheet, and its people do not follow into the next room", async () => {
    const w = await openThread('orgroom')
    await pick(w, 'ost-room-settings')
    expect(holders(w)).toEqual(['dev:7'])
    h.chat.roomInfo = vi.fn().mockRejectedValue(new Error('no'))
    h.route!.params.id = 'room1'
    await flushPromises()
    await pick(w, 'ost-room-settings')
    expect(holders(w)).toEqual([])
  })
})
