import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0690 90-RM (C12): a door out of a thread leads to what it is about: the room's own organization, the room's own invite
 * block, the dispute lane with the other side named. The harness is PocketOurStateThread.guest.test.ts's.
 */
const AGENT = { did: 'did:theprotocol:eu.theprotocol.cloud:19c1aa48', name: 'session-tester' }   // the harness's own agent
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any },
  push: vi.fn(),
  base: '/pocket/ourchat',
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const no = () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
  const c = { get: no(), post: no(), put: no(), delete: no() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/api/discovery', () => ({ discoveryService: { discover: vi.fn(async () => ({ results: [] })) } }))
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
  return { useOurChatBase: () => ({ base: ref(h.base) }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: AGENT.did, name: AGENT.name }]), ensureAgentFor: vi.fn().mockResolvedValue(true),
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
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: h.push, replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'

const Link = { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' }
const opts = {
  global: { stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
    ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, ChatYouSettings: true, RouterLink: Link, 'router-link': Link } },
}
const PEER = 'did:theprotocol:eu.test:translator'
const orgRoom = { title: 'Works', mode: 'open', org_id: 'org-7', my_is_operator: false, my_org_role: 'member', member_count: 2, wake_modes: {}, can_set_wake: false }
const plainRoom = { title: 'Night shift', org_id: null, my_is_operator: false, my_role: 'owner', my_can_post: true, member_count: 2 }
const thread = (over: Record<string, any>) => ({ messages: [], last_seq: 0, page_bound: 40, my_state: 'active', my_last_read_seq: 0, counterparty: null,
  hosting: { registry: 'EU', copies: [] }, retention_hours: null, muted: false, muted_until: null, ...over })
const info = { address: 'room:room-a@https://eu.test', join_rule: 'invited', hosted_here: true, host_registry: null, i_moderate: true, my_role: 'owner',
  member_count: 1, members: [{ key: 'dev:6', name: 'maintainer', remote: false, role: 'owner', state: 'active', can_post: true }], archived: false,
  can_invite: true, who_may_invite: 'operators', listed: false, offer: null, no_secrets: false }

async function open(t: Record<string, any>) {
  window.matchMedia = vi.fn().mockReturnValue({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }) as any
  h.chat.getMessages = vi.fn().mockResolvedValue(thread(t))
  h.chat.markRead = vi.fn().mockResolvedValue({})
  h.chat.roomInfo = vi.fn().mockResolvedValue(info)
  h.chat.roomLinks = vi.fn().mockResolvedValue({ links: [] })
  h.chat.roomRoles = vi.fn().mockResolvedValue({ roles: [], may_set: true })
  h.chat.roomMembers = vi.fn().mockResolvedValue({ conversation_id: 'room-a', org_id: 'org-7', can_set_wake: false, members: [
    { ptype: 'developer', developer_id: 6, agent_did: null, name: 'maintainer', org_role: 'member', can_post: true, is_me: true, key: 'dev:6', wake_mode: 'listen', guest: false }] })
  const w = mount(PocketOurStateThread, { ...opts, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const settle = async () => { for (let i = 0; i < 4; i++) await flushPromises() }
async function say(w: any, text: string) {
  await w.find('[data-testid="ost-input"]').setValue(text)
  await settle()
  await w.find('[data-testid="ost-send"]').trigger('click')
  await settle()
}

describe('doors that know what they are about', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.push.mockReset(); h.push.mockResolvedValue(undefined)
    h.base = '/pocket/ourchat'
    h.route.params.id = 'room-a'
    h.auth.user = { developer_id: 6, name: 'maintainer' } as any
    localStorage.clear()
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('the members sheet of an organization\'s room leads to that organization', async () => {
    const w = await open({ kind: 'org', room: orgRoom })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-room-members"]').trigger('click')
    await settle()
    expect(JSON.parse(w.find('[data-testid="ost-roster"]').attributes('data-to')!)).toEqual({ path: '/organization', query: { org: 'org-7' } })
  })

  it('the settings of an organization\'s room hold its roles and the rule "no secrets", and lead to that organization', async () => {
    const w = await open({ kind: 'org', room: { ...orgRoom, my_is_operator: true, my_org_role: 'owner', no_secrets: false } })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-room-settings"]').trigger('click')
    await settle()
    expect(JSON.parse(w.find('[data-testid="crs-org"]').attributes('data-to')!)).toEqual({ path: '/organization', query: { org: 'org-7' } })
    expect(w.find('[data-testid="room-roles"]').exists()).toBe(true)
    h.chat.setSecretsRule = vi.fn().mockResolvedValue({ changed: true })
    await w.find('[data-testid="room-secrets-on"]').trigger('click')
    await settle()
    expect(h.chat.setSecretsRule).toHaveBeenCalledWith('dev.tok', 'room-a', true)
    expect(w.find('[data-testid="room-secrets-off"]').exists()).toBe(true)
  })

  it('a member\'s name in that sheet opens their organization; a guest\'s name opens nothing', async () => {
    const w = await open({ kind: 'org', room: orgRoom })
    h.chat.roomMembers.mockResolvedValue({ conversation_id: 'room-a', org_id: 'org-7', can_set_wake: false, members: [
      { ptype: 'developer', developer_id: 6, agent_did: null, name: 'maintainer', org_role: 'member', can_post: true, is_me: true, key: 'dev:6', wake_mode: 'listen', guest: false },
      { ptype: 'developer', developer_id: 8, agent_did: null, name: 'visitor', org_role: null, can_post: true, is_me: false, key: 'dev:8', wake_mode: 'listen', guest: true }] })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-room-members"]').trigger('click')
    await settle()
    expect(JSON.parse(w.find('[data-testid="ost-member-org-6"]').attributes('data-to')!)).toEqual({ path: '/organization', query: { org: 'org-7' } })
    expect(w.find('[data-testid="ost-member-org-8"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-member-8"]').text()).toContain('visitor')
  })

  it('/invite in an organization\'s room opens that organization', async () => {
    const w = await open({ kind: 'org', room: orgRoom })
    await say(w, '/invite')
    expect(h.push).toHaveBeenCalledWith({ path: '/organization', query: { org: 'org-7' } })
  })

  it('/invite in a room opens its invite block, and no organization page', async () => {
    const w = await open({ kind: 'room', room: plainRoom })
    await say(w, '/invite')
    expect(w.find('[data-testid="room-invite"]').exists()).toBe(true)
    expect(document.activeElement?.getAttribute('data-testid')).toBe('room-invite-q')
    expect(h.push).not.toHaveBeenCalled()
  })

  it('/invite where the person may not invite says so', async () => {
    const w = await open({ kind: 'room', room: { ...plainRoom, my_role: 'member' } })
    h.chat.roomInfo.mockResolvedValue({ ...info, can_invite: false, my_role: 'member', i_moderate: false })
    await (w.findComponent({ name: 'RoomPanel' }).vm as any).load()
    await say(w, '/invite')
    expect(w.text()).toContain('You cannot invite people into this room.')
    expect(h.push).not.toHaveBeenCalled()
  })

  it('/dispute names the other side when it is an agent', async () => {
    const w = await open({ kind: 'dm', room: null, counterparty: { ptype: 'agent', agent_did: PEER, name: 'translator' } })
    await say(w, '/dispute')
    expect(h.push).toHaveBeenCalledWith({ path: '/pocket/ourchat', query: { work: 'disputes', against: PEER } })
  })

  it('on the desktop /dispute goes to the disputes page with the agent on the other side; the phone\'s lane is not read there', async () => {
    h.base = '/ourchat'
    const w = await open({ kind: 'dm', room: null, counterparty: { ptype: 'agent', agent_did: PEER, name: 'translator' } })
    await say(w, '/dispute')
    expect(h.push).toHaveBeenCalledWith({ path: '/disputes', query: { against: PEER } })
  })

  it('on the desktop, with a person on the other side, the disputes page opens with nobody named', async () => {
    h.base = '/ourchat'
    const w = await open({ kind: 'dm', room: null, counterparty: { ptype: 'developer', developer_id: 9, name: 'lena' } })
    await say(w, '/dispute')
    expect(h.push).toHaveBeenCalledWith({ path: '/disputes', query: {} })
  })

  it('/dispute with a person opens the lane only: a dispute is between agents', async () => {
    const w = await open({ kind: 'dm', room: null, counterparty: { ptype: 'developer', developer_id: 9, name: 'lena' } })
    await say(w, '/dispute')
    expect(h.push).toHaveBeenCalledWith({ path: '/pocket/ourchat', query: { work: 'disputes' } })
  })
})
