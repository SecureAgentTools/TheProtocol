import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0684 83-PF: after a confirmed panic froze the agent, Pocket reloaded the agent and read its phone sessions on the
 * owner rail with the frozen agent's own credentials; the 403 stood as the generic "Access Denied" notice beside
 * "The agent is frozen". Now an agent this page froze (or found suspended or revoked) is not read with its own
 * credentials again: "The agent is frozen" stands alone and the phone section says why. On a later visit a typed
 * refusal from that rail is an answer (the rail expects 403) and is said in place. The stores and APIs are doubles.
 * BASE (fe0bba062): the owner rail is asked again after the freeze, and a refusal leaves the section silent.
 */
const DID = 'did:theprotocol:pa-agent'
const h = vi.hoisted(() => ({
  isAdmin: false, sessions: vi.fn(), mySessions: vi.fn(), getMyAgents: vi.fn(), ensureAgentFor: vi.fn(), cfg: {} as Record<string, unknown>,
  ownerFreeze: vi.fn(), revokeGrant: vi.fn(), listGrants: vi.fn(),
  dark: () => new Proxy({}, { get: () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })) }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ get isAdmin() { return h.isAdmin }, user: { developer_id: 1 }, token: 'tok' }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: h.getMyAgents } }))
vi.mock('@/services/api/agentDelegation', () => ({
  agentDelegationApi: {
    listGrants: h.listGrants, listCapabilities: vi.fn().mockResolvedValue({ tokens: [], mode: 'enforce' }),
    revokeGrant: h.revokeGrant, revokeCapability: vi.fn().mockResolvedValue({ revoked_count: 1 }), ownerFreeze: h.ownerFreeze,
  },
}))
vi.mock('@/services/api/phoneFabric', () => ({ phoneFabricApi: { sessions: h.sessions, mySessions: h.mySessions } }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ ensureAgentFor: h.ensureAgentFor }) }))
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), enroll: vi.fn(), disable: vi.fn(), verify: vi.fn() }), pocketCredentialId: () => null, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn() }
})
vi.mock('@/services/api/liability', () => ({ liabilityApi: h.dark() }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: h.dark() }))
vi.mock('@/composables/useDeviceSigner', async () => {
  const { ref } = await import('vue')
  return { useDeviceSigner: () => ({ supported: ref(false), platformAvailable: ref(false), sign: vi.fn() }) }
})
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => h.cfg) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
import PocketApprovals from './PocketApprovals.vue'

const ConfirmStub = { name: 'ConfirmActionModal', props: ['show', 'title'], emits: ['confirm', 'close'], template: '<div />' }
const opts = { global: { stubs: { Icon: true, DecisionQueue: true, ConfirmActionModal: ConfirmStub, Teleport: true, teleport: true,
  RouterLink: true, PocketChatApprovals: true } } }
const refusal = (type: string | null, detail = 'Agent account is suspended') =>
  Object.assign(new Error('Request failed with status code 403'), { isAxiosError: true,
    response: { status: 403, data: { ...(type ? { type: `https://docs.theprotocol.cloud/errors/${type}` } : {}), detail } } })

async function pickTheAgent() {
  const w = mount(PocketApprovals, opts)
  await flushPromises()
  await w.find('[data-testid="pa-picker-search"]').trigger('focus')
  await flushPromises()
  await w.find('.pa-pick-row').trigger('click')
  await flushPromises()
  return w
}
async function confirm(w: ReturnType<typeof mount>, title: string) {
  const modal = w.findAllComponents({ name: 'ConfirmActionModal' }).find((c) => c.props('title') === title)
  expect(modal, title).toBeTruthy()
  modal!.vm.$emit('confirm')
  await flushPromises()
}
const PANIC = 'PANIC — revoke ALL authority?'
const FREEZE_ALL = 'EMERGENCY — freeze ALL agents?'
const phoneNote = (w: ReturnType<typeof mount>) => w.find('[data-testid="pa-phone-note"]')
const noteText = (w: ReturnType<typeof mount>) => (phoneNote(w).exists() ? phoneNote(w).text() : '(no note)')

describe('after a confirmed panic froze the agent, its own credentials are not used to read it again', () => {
  beforeEach(() => {
    h.isAdmin = false
    h.cfg = { phone_fabric_enabled: true }
    h.sessions.mockReset(); h.mySessions.mockReset().mockResolvedValue({ sessions: [] })
    h.ensureAgentFor.mockReset().mockResolvedValue(true)
    h.getMyAgents.mockReset().mockResolvedValue([{ did: DID, name: 'Pocket Agent' }])
    h.listGrants.mockReset().mockResolvedValue({ grants: [{ id: 'g1', principal: 'did:theprotocol:delegate', permissions: ['read.profile'], revoked: false }] })
    h.revokeGrant.mockReset().mockResolvedValue({})
    h.ownerFreeze.mockReset().mockResolvedValue({})
  })

  it('this agent\'s panic: "The agent is frozen" alone, no second read of its phone sessions, the section says why', async () => {
    const w = await pickTheAgent()
    expect(h.mySessions).toHaveBeenCalledTimes(1)
    expect(h.ensureAgentFor).toHaveBeenCalledTimes(1)
    await confirm(w, PANIC)
    expect(h.ownerFreeze).toHaveBeenCalledWith(DID, expect.any(String))
    expect(w.find('.pa-msg').text()).toContain('The agent is frozen.')
    expect(h.mySessions, 'no read with the frozen agent\'s own credentials').toHaveBeenCalledTimes(1)
    expect(h.ensureAgentFor, 'nor a sign-in as the frozen agent').toHaveBeenCalledTimes(1)
    expect(noteText(w)).toBe('This agent is frozen, so its phone sessions are not read with its own credentials.')
    expect(h.listGrants, 'its grants and permits are read again (the member\'s own session)').toHaveBeenCalledTimes(2)
    w.unmount()
  })

  it('the freeze-all sweep: the same for the agent on the page', async () => {
    const w = await pickTheAgent()
    await confirm(w, FREEZE_ALL)
    expect(h.ownerFreeze).toHaveBeenCalledWith(DID, expect.any(String))
    expect(w.find('.pa-msg').text()).toContain('1 agent(s) frozen.')
    expect(h.mySessions).toHaveBeenCalledTimes(1)
    expect(noteText(w)).toBe('This agent is frozen, so its phone sessions are not read with its own credentials.')
    w.unmount()
  })

  it('a panic that found the agent suspended or revoked by the registry: not read with its credentials either', async () => {
    h.ownerFreeze.mockRejectedValue(Object.assign(new Error('409'), { response: { status: 409, data: { code: 'suspended_by_registry' } } }))
    const w = await pickTheAgent()
    await confirm(w, PANIC)
    expect(h.mySessions).toHaveBeenCalledTimes(1)
    expect(noteText(w)).toBe('This agent is suspended or revoked, so its phone sessions are not read with its own credentials.')
    w.unmount()
  })

  it('control: where the registry runs no owner freeze, the agent is not frozen and its sessions are read again, as before', async () => {
    h.ownerFreeze.mockRejectedValue(Object.assign(new Error('409'), { response: { status: 409, data: { code: 'owner_freeze_off' } } }))
    const w = await pickTheAgent()
    await confirm(w, PANIC)
    expect(w.find('.pa-msg').text()).not.toContain('frozen')
    expect(h.mySessions).toHaveBeenCalledTimes(2)
    expect(phoneNote(w).exists()).toBe(false)
    w.unmount()
  })
})

describe('a later visit: the owner rail\'s refusal is said in place', () => {
  beforeEach(() => {
    h.isAdmin = false
    h.cfg = { phone_fabric_enabled: true }
    h.mySessions.mockReset()
    h.ensureAgentFor.mockReset().mockResolvedValue(true)
    h.getMyAgents.mockReset().mockResolvedValue([{ did: DID, name: 'Pocket Agent' }])
    h.listGrants.mockReset().mockResolvedValue({ grants: [] })
  })

  it('a suspended agent: the section says so', async () => {
    h.mySessions.mockRejectedValue(refusal('agent_suspended'))
    const w = await pickTheAgent()
    expect(noteText(w)).toBe('This agent is suspended, so its phone sessions cannot be read with its own credentials.')
    w.unmount()
  })

  it('a revoked agent: the section says so', async () => {
    h.mySessions.mockRejectedValue(refusal('agent_revoked', 'Agent account is revoked'))
    const w = await pickTheAgent()
    expect(noteText(w)).toBe('This agent is revoked, so its phone sessions cannot be read with its own credentials.')
    w.unmount()
  })

  it('another refusal: the registry\'s own reason', async () => {
    h.mySessions.mockRejectedValue(refusal(null, 'Phone sessions are not open to this agent'))
    const w = await pickTheAgent()
    expect(noteText(w)).toBe('Phone sessions are not open to this agent')
    w.unmount()
  })
})
