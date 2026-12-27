import { describe, it, expect, vi, beforeEach } from 'vitest'
import { agentDelegationApi } from '@/services/api/agentDelegation'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * 89-LH: a freeze also ends the mandates this account signed for the agent, in the single panic and in the sweep, and a
 * mandate that could not be ended or read makes the result say the freeze is incomplete. The stores and APIs are doubles.
 */
const DID = 'did:theprotocol:pa-agent'
const h = vi.hoisted(() => ({
  myMandates: vi.fn(), revokeMandate: vi.fn(), getMyAgents: vi.fn(),
  dark: () => new Proxy({}, { get: () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })) }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: false, user: { developer_id: 1 }, token: 'tok' }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: h.getMyAgents } }))
vi.mock('@/services/api/agentDelegation', () => ({
  agentDelegationApi: {
    listGrants: vi.fn().mockResolvedValue({ grants: [] }), listCapabilities: vi.fn().mockResolvedValue({ tokens: [], mode: 'enforce' }),
    revokeGrant: vi.fn(), revokeCapability: vi.fn(), ownerFreeze: vi.fn().mockResolvedValue({}),
  },
}))
vi.mock('@/services/api/phoneFabric', () => ({ phoneFabricApi: { sessions: vi.fn(), mySessions: vi.fn().mockResolvedValue({ sessions: [] }) } }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ ensureAgentFor: vi.fn().mockResolvedValue(true) }) }))
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), enroll: vi.fn(), disable: vi.fn(), verify: vi.fn() }), pocketCredentialId: () => null, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn() }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, name) => name === 'myMandates' ? h.myMandates : name === 'revokeMandate' ? h.revokeMandate
    : vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })) }),
}))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: h.dark() }))
vi.mock('@/composables/useDeviceSigner', async () => {
  const { ref } = await import('vue')
  return { useDeviceSigner: () => ({ supported: ref(false), platformAvailable: ref(false), sign: vi.fn() }) }
})
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
import PocketApprovals from './PocketApprovals.vue'

const ConfirmStub = { name: 'ConfirmActionModal', props: ['show', 'title'], emits: ['confirm', 'close'], template: '<div />' }
const opts = { global: { stubs: { Icon: true, DecisionQueue: true, ConfirmActionModal: ConfirmStub, Teleport: true, teleport: true,
  RouterLink: true, PocketChatApprovals: true } } }
const PANIC = 'PANIC — revoke ALL authority?'
const FREEZE_ALL = 'EMERGENCY — freeze ALL agents?'
const mandate = (id: string, over: Record<string, unknown> = {}) => ({ id, agent_did: DID, status: 'signed', ...over })

async function run(title: string) {
  const w = mount(PocketApprovals, opts)
  await flushPromises()
  await w.find('[data-testid="pa-picker-search"]').trigger('focus')
  await flushPromises()
  await w.find('.pa-pick-row').trigger('click')
  await flushPromises()
  const modal = w.findAllComponents({ name: 'ConfirmActionModal' }).find((c) => c.props('title') === title)
  expect(modal, title).toBeTruthy()
  modal!.vm.$emit('confirm')
  await flushPromises()
  return w
}

describe.each([[PANIC, 'Panic'], [FREEZE_ALL, 'freeze']])('%s ends the mandates', (title) => {
  beforeEach(() => {
    h.getMyAgents.mockReset().mockResolvedValue([{ did: DID, name: 'Pocket Agent' }])
    h.revokeMandate.mockReset().mockResolvedValue({})
    h.myMandates.mockReset().mockResolvedValue({ mandates: [mandate('lm_1'), mandate('lm_2')], count: 2 })
  })

  it('asks for this agent\'s signed mandates and ends each', async () => {
    const w = await run(title)
    expect(h.myMandates).toHaveBeenCalledWith({ status: 'signed', agent_did: DID })
    expect(h.revokeMandate.mock.calls.map((c) => c[0])).toEqual(['lm_1', 'lm_2'])
    expect(w.text()).toContain('2 mandate(s) ended.')
    expect(w.text()).not.toContain('INCOMPLETE')
    w.unmount()
  })

  it('ends nothing that is another agent\'s or no longer signed', async () => {
    h.myMandates.mockResolvedValue({ mandates: [mandate('lm_other', { agent_did: 'did:theprotocol:other' }), mandate('lm_old', { status: 'revoked' })] })
    const w = await run(title)
    expect(h.revokeMandate).not.toHaveBeenCalled()
    w.unmount()
  })

  it('says incomplete where one could not be ended', async () => {
    h.revokeMandate.mockRejectedValue(Object.assign(new Error('500'), { response: { status: 500 } }))
    const w = await run(title)
    expect(w.text()).toContain('INCOMPLETE')
    w.unmount()
  })

  it('says incomplete where the mandates could not be read, and complete where the registry runs none', async () => {
    h.myMandates.mockRejectedValue(Object.assign(new Error('500'), { response: { status: 500 } }))
    const w = await run(title)
    expect(w.text()).toContain('INCOMPLETE')
    w.unmount()
    h.myMandates.mockRejectedValue(Object.assign(new Error('off'), { notAsked: true, response: { status: 404 } }))
    const w2 = await run(title)
    expect(w2.text()).not.toContain('INCOMPLETE')
    w2.unmount()
  })
})

// a permit that is used up is still revocable (an offer or a payment made under it stays open), and it goes last
describe.each([[PANIC], [FREEZE_ALL]])('%s revokes what can still be used first', (title) => {
  it('takes the used-up permits after the live ones', async () => {
    h.getMyAgents.mockReset().mockResolvedValue([{ did: DID, name: 'Pocket Agent' }])
    h.myMandates.mockReset().mockResolvedValue({ mandates: [], count: 0 })
    const permit = (id: number, status: string) => ({ id, status, permissions: [], caveats: {}, holder_agent_did: DID, issuer_agent_did: DID })
    vi.mocked(agentDelegationApi.listCapabilities).mockResolvedValue({ tokens: [permit(1, 'exhausted'), permit(2, 'active'), permit(3, 'revoked'), permit(4, 'issued')], mode: 'enforce' } as never)
    vi.mocked(agentDelegationApi.revokeCapability).mockReset().mockResolvedValue({ revoked_count: 1 } as never)
    const w = await run(title)
    expect(vi.mocked(agentDelegationApi.revokeCapability).mock.calls.map((c) => c[1])).toEqual([2, 4, 1])
    w.unmount()
    vi.mocked(agentDelegationApi.listCapabilities).mockResolvedValue({ tokens: [], mode: 'enforce' } as never)
  })
})
