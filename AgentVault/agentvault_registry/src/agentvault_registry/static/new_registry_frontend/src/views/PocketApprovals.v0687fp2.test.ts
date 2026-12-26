import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * V0687 87-FP2, points 2 and 3 on Pocket's Approvals.
 *
 * Point 2: after a device is enrolled the page said "Confirmations now require your fingerprint". On a registry that asks for the
 * fingerprint at a card in the chat only where its room setting says so, that is not true for the chat. It now says that
 * confirmations in Approvals ask from now on, and cards in the chat where this registry asks for it.
 * Point 3: the page's queue said "Nothing is waiting on you." while the tab bar showed a number at Needs you. The page now says what
 * it covers (confirmations and permits) and, when the badge counts more than the queue holds, says so and leads to Needs you.
 * BASE (cbf2f5eb0): the old sentence; the queue's own "Nothing is waiting on you."; no door.
 */
const h = vi.hoisted(() => ({
  localCred: null as string | null,
  devices: [] as any[],
  pending: vi.fn(),
  enroll: vi.fn(),
  serverEnrol: null as any,
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: false, user: { developer_id: 1 }, token: 'tok' }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/services/api/agentDelegation', () => ({
  agentDelegationApi: { listGrants: vi.fn().mockResolvedValue({ grants: [] }), listCapabilities: vi.fn().mockResolvedValue({ tokens: [], mode: 'off' }) },
}))
vi.mock('@/services/api/phoneFabric', () => ({ phoneFabricApi: { sessions: vi.fn(), mySessions: vi.fn().mockResolvedValue({ sessions: [] }) } }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ ensureAgentFor: vi.fn() }) }))
vi.mock('@/composables/usePocketLock', async () => {
  const { ref: r } = await import('vue')
  const serverEnrol = r({ state: 'idle', note: '' })
  h.serverEnrol = serverEnrol
  return {
    usePocketLock: () => ({ enabled: r(true), enroll: h.enroll, disable: vi.fn(() => ({ ok: true })), verify: vi.fn(), serverEnrol }),
    pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? h.pending : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices, total: h.devices.length })) },
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: true, platformAvailable: vi.fn(async () => true), sign: vi.fn() }),
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
import PocketApprovals from './PocketApprovals.vue'

const DecisionQueueStub = { name: 'DecisionQueue', props: ['variant', 'signWith', 'signReady', 'signBlocked', 'ownDeviceRef',
  'ownDeviceCode', 'approvers', 'removals', 'emptyText'], emits: ['count'], template: '<div data-testid="dq-stub" />' }
function opts(attn: number | null | 'none') {
  return { global: {
    stubs: { Icon: true, DecisionQueue: DecisionQueueStub, ConfirmActionModal: true, Teleport: true, teleport: true, RouterLink: true, PocketChatApprovals: true },
    provide: attn === 'none' ? {} : { pocketAttnCount: ref(attn) },
  } }
}
async function open(attn: number | null | 'none' = 'none') {
  const w = mount(PocketApprovals, opts(attn))
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
  return w
}
const queue = (w: ReturnType<typeof mount>) => w.findComponent(DecisionQueueStub)

beforeEach(() => {
  h.localCred = null
  h.devices = []
  h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
  h.enroll.mockReset().mockResolvedValue(true)
  if (h.serverEnrol) h.serverEnrol.value = { state: 'idle', note: '' }
})

describe('point 2: what the page says after a device is enrolled', () => {
  it("says what is true: Approvals ask for the fingerprint from now on, and the chat's cards where the registry asks for it", async () => {
    const w = await open()
    h.enroll.mockImplementation(async () => { h.serverEnrol.value = { state: 'registered', note: '' }; return true })
    await w.find('[data-testid="pa-enrol"]').trigger('click')
    await flushPromises()
    const said = w.find('.pa-confirm-msg').text()
    expect(said).toContain('Confirmations in Approvals ask for your fingerprint from now on')
    expect(said).toContain('cards in the chat where this registry asks for it')
    expect(said).not.toContain('Confirmations now require your fingerprint')
    w.unmount()
  })

  it('control: a device that already held one of the account\'s keys keeps its own sentence', async () => {
    const w = await open()
    h.enroll.mockImplementation(async () => { h.serverEnrol.value = { state: 'found', note: '' }; return true })
    await w.find('[data-testid="pa-enrol"]').trigger('click')
    await flushPromises()
    expect(w.find('.pa-confirm-msg').text()).toContain('no second key was made')
    w.unmount()
  })
})

describe('point 3: what the page covers, and the door to Needs you', () => {
  it('the queue is given the page\'s own sentence for "nothing waits": it names what the page covers', async () => {
    const w = await open(0)
    const said = String(queue(w).props('emptyText'))
    expect(said).toContain('confirmations and permits')
    expect(said).not.toContain('Nothing is waiting on you')
    w.unmount()
  })

  it('when the tab bar counts more than the queue holds, the page says so and leads to Needs you', async () => {
    const w = await open(6)
    queue(w).vm.$emit('count', 0)
    await flushPromises()
    const door = w.find('[data-testid="pa-needs-door"]')
    expect(door.exists()).toBe(true)
    expect(door.text()).toContain('6')
    expect(w.find('[data-testid="pa-needs-door-link"]').attributes('href')).toBe('#/pocket/needs-you')
    w.unmount()
  })

  it('V0688 87-FU: the line stands under the Emergency control, never above it, so it cannot push the button under the tab bar', async () => {
    const w = await open(6)
    queue(w).vm.$emit('count', 0)
    await flushPromises()
    const html = w.html()
    const button = html.indexOf('pa-btn-panic')
    const door = html.indexOf('data-testid="pa-needs-door"')
    expect(button, 'the Emergency control is on the page').toBeGreaterThan(-1)
    expect(door, 'the line is on the page').toBeGreaterThan(-1)
    expect(door, 'the line comes after the button in the page').toBeGreaterThan(button)
    // nothing that can wrap stands between the top of the page and the button except the key note and the queue, as before
    expect(html.slice(0, button)).not.toContain('pa-needs-door')
    w.unmount()
  })

  it('control: no door where the badge counts nothing, only what the queue holds, or is not provided', async () => {
    for (const [attn, held] of [[0, 0], [2, 2], [null, 0], ['none', 0]] as Array<[number | null | 'none', number]>) {
      const w = await open(attn)
      queue(w).vm.$emit('count', held)
      await flushPromises()
      expect(w.find('[data-testid="pa-needs-door"]').exists(), `badge ${attn}, queue ${held}`).toBe(false)
      w.unmount()
    }
  })
})
