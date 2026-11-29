import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0670 70-C7 (order gwo_3a94e549): joining a room reads right in the thread. His report: on Shenzhen's copy of the work
 * room his own request to join showed the stranger's banner of a direct message ("This is a request from a stranger. Cards
 * are defused until you accept.", Accept and Decline) above "You are not in this room".
 * Now a room seat that waits reads its own state: its request waits for the room's moderators on the host (Withdraw, never
 * Accept), or it is invited (Accept and Decline); a direct message's request keeps the stranger's banner; and a room's
 * operators answer a request on its line while it still waits. BASE (the cut 5a91e9e66): the stranger's banner for all three,
 * and no answer on the line. The harness is PocketOurStateThread.guest.test.ts's.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any },
  push: null as unknown as ReturnType<typeof vi.fn>,
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const no = () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
  const c = { get: no(), post: no(), put: no(), delete: no() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn().mockResolvedValue(undefined),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev.tok' }))
vi.mock('@/composables/useChatStream', async () => {
  const { ref } = await import('vue')
  return { useChatStream: () => ({ isConnected: ref(true), disconnect: () => {} }) }
})
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourchat') }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([]), ensureAgentFor: vi.fn().mockResolvedValue(true),
    noAgentReason: ref(''), sealedLocked: ref(false) }) }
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
  h.route = reactive({ params: { id: 'room-a' }, query: {}, path: '/pocket/ourchat/room-a' })
  h.push = vi.fn().mockResolvedValue(undefined)
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: h.push, replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'

const opts = {
  global: { stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
    ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, RouterLink: true, 'router-link': true, ChatYouSettings: true,
    RoomPanel: true } },
}
const roomBlock = (over: Record<string, any> = {}) => ({ title: 'TheProtocol Sessions: the work room', mode: 'open', xframe: true,
  my_is_operator: false, my_org_role: null, member_count: 8, wake_modes: {}, can_set_wake: false, my_can_post: false,
  my_role: 'member', host_name: 'EU', i_moderate: false, waiting: [], ...over })
const sys = (seq: number, body: string, card: Record<string, any>) => ({ id: `m${seq}`, seq, host_seq: seq, kind: 'system', body, card,
  sender_ptype: 'developer', sender_id: '1', sender_name: 'the room', created_at: '2026-11-21T14:00:00+00:00', deleted: false })
const page = (kind: string, myState: string, room: any, messages: any[] = []) => ({ messages, last_seq: messages.length, page_bound: 40,
  kind, my_state: myState, my_last_read_seq: 0, counterparty: kind === 'dm' ? { ptype: 'developer', name: 'stranger' } : null,
  room, hosting: { registry: 'EU', copies: [] }, retention_hours: null, muted: false, muted_until: null })

async function open(p: any) {
  window.matchMedia = vi.fn().mockReturnValue({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }) as any
  h.chat.getMessages = vi.fn().mockResolvedValue(p)
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const w = mount(PocketOurStateThread, { ...opts, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}

describe('V0670 70-C7: a room seat that waits reads its own state', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.chat = {} })
  afterEach(() => { document.body.innerHTML = '' })

  it('its own request waits for the moderators on the host: Withdraw, never Accept or the stranger banner', async () => {
    const w = await open(page('room', 'pending', roomBlock()))
    const b = w.find('[data-testid="ost-join-waits"]')
    expect(b.exists()).toBe(true)
    expect(b.text()).toContain('waits for the room\'s moderators on EU')
    expect(w.find('[data-testid="ost-request-banner"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-accept"]').exists()).toBe(false)
    expect(w.text()).not.toContain('You are not in this room')
    expect(w.text()).toContain('Your request to join waits for the room\'s moderators.')     // the composer's note
    h.chat.leave = vi.fn().mockResolvedValue({ my_state: 'left' })
    await w.find('[data-testid="ost-join-withdraw"]').trigger('click')
    await flushPromises()
    expect(h.chat.leave).toHaveBeenCalledWith('dev.tok', 'room-a')
    expect(h.chat.accept).toBeUndefined()
    w.unmount()
  })

  it('an invitation is taken or declined by the invitee', async () => {
    const w = await open(page('room', 'pending', roomBlock({ my_role: 'invited' })))
    expect(w.find('[data-testid="ost-room-invited"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-accept"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-join-waits"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-request-banner"]').exists()).toBe(false)
    w.unmount()
  })

  it('a direct message\'s request keeps the stranger banner (the control)', async () => {
    const w = await open(page('dm', 'pending', null))
    expect(w.find('[data-testid="ost-request-banner"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-join-waits"]').exists()).toBe(false)
    w.unmount()
  })
})

describe('V0670 70-C7: the room\'s operators answer a request on its line', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.chat = {} })
  afterEach(() => { document.body.innerHTML = '' })

  const lines = [sys(1, 'room.ask', { by_name: 'the room', action: 'ask', target: 'dev:1@https://shenzhen.op.theprotocol.cloud',
                                      target_name: 'cloud-op-shenzhen-admin', value: 'Shenzhen' }),
                 sys(2, 'room.ask', { by_name: 'the room', action: 'ask', target: 'dev:9', target_name: 'old asker' })]

  it('Accept and Decline on a request that still waits, nothing on one already answered', async () => {
    const w = await open(page('room', 'active', roomBlock({ my_can_post: true, my_role: 'moderator', i_moderate: true,
                                                            waiting: ['dev:1@https://shenzhen.op.theprotocol.cloud'] }), lines))
    expect(w.find('[data-testid="ost-sysrow-1"]').text()).toContain('cloud-op-shenzhen-admin from Shenzhen asks to join the room')
    expect(w.find('[data-testid="ost-join-answer-1"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-join-answer-2"]').exists()).toBe(false)
    h.chat.roomAct = vi.fn().mockResolvedValue({ ok: true })
    await w.find('[data-testid="ost-join-accept-1"]').trigger('click')
    await flushPromises()
    expect(h.chat.roomAct).toHaveBeenCalledWith('dev.tok', 'room-a',
                                                { action: 'accept', member: 'dev:1@https://shenzhen.op.theprotocol.cloud' })
    w.unmount()
  })

  it('a member who moderates nothing reads the line without the buttons', async () => {
    const w = await open(page('room', 'active', roomBlock({ my_can_post: true, i_moderate: false, waiting: [] }), lines))
    expect(w.find('[data-testid="ost-sysrow-1"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-join-answer-1"]').exists()).toBe(false)
    w.unmount()
  })
})
