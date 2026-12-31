/**
 * V0691, third cut, point 7: a button that moves units keeps its request's key until the registry has answered. These made a new key
 * inside the press, so the press after a lost answer asked for a second payment. Each handler is driven twice: an answer that never
 * comes (it may have been the payment), then the same press again, which must ask with the SAME key and meanwhile say that the outcome
 * is not known. Control: after an answer, the next press is a new request.
 */
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'

const PAYEE = 'did:theprotocol:6f1c2a9e-0b3d-4c55-9a7e-2f4d8c1b7e30'
const MINE = 'did:theprotocol:11111111-1111-4111-8111-111111111111'

const h = vi.hoisted(() => {
  const anything = (over: Record<string, any> = {}) => {
    const kept: Record<string, any> = {}
    return new Proxy(over, {
      get: (o, k: string) => (k === 'then' ? undefined : k in o ? o[k] : (kept[k] ??= vi.fn(async () => ({ items: [], agents: [] })))),
    })
  }
  return {
    anything, keys: 0,
    ui: { showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() },
    fundOrgAgent: vi.fn(), sweepOrgTreasury: vi.fn(), transfer: vi.fn(), transferCrossRegistry: vi.fn(),
    fundAgentLocal: vi.fn(), fundAgentRemote: vi.fn(), transferAgentRemote: vi.fn(), guildPost: vi.fn(), apiPost: vi.fn(),
  }
})

vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), tp: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }),
}))
vi.mock('@/services/api/idempotencyKey', () => ({ newIdempotencyKey: () => `key-${++h.keys}` }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => reactive({
    user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true, isAdmin: true, activeAgent: { did: MINE, name: 'Mine' }, agentToken: 'agt.jwt',
    availableAgents: [{ did: MINE, name: 'Mine', hasCredentials: true, liquidBalance: '100' }, { did: 'did:theprotocol:mine-too', name: 'Mine too' }],
    fetchAvailableAgents: async () => {}, loadAvailableAgents: async () => {}, switchAgent: async () => true,
  }),
}))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/organizations', () => ({
  useOrganizationStore: () => {
    const org = { id: 'o1', name: 'Halden', slug: 'halden', description: '', website: '' }
    return reactive(h.anything({
      currentOrganization: org, organizations: [org], teams: [], members: [], isLoading: false, isLoadingTeams: false, isLoadingMembers: false,
      currentUserRole: 'owner', currentUserId: 7, canManageOrganization: true, canManageTeams: true, canInviteMembers: true,
      listRead: true, listFailed: false,
    }))
  },
}))
vi.mock('@/stores/staking', () => ({ useStakingStore: () => ({ fetchMyStakingStats: async () => {}, availableRewards: 0 }) }))
vi.mock('@/stores/commandSessions', () => ({
  useCommandSessions: () => h.anything({
    adminTokenFor: () => 'adm.jwt', activeAgentFor: () => ({ did: MINE, token: 'agt.jwt' }), sessionFor: () => ({}), sessions: {},
  }),
}))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: h.anything({
    fundOrgAgent: (...a: unknown[]) => h.fundOrgAgent(...a), sweepOrgTreasury: (...a: unknown[]) => h.sweepOrgTreasury(...a),
    getOrgTreasuryAccount: async () => ({ treasury_agent_did: 'did:theprotocol:org', balance: '40', exists: true }),
  }),
}))
vi.mock('@/services/api/teg', () => ({
  tegApi: h.anything({ transfer: (...a: unknown[]) => h.transfer(...a), transferCrossRegistry: (...a: unknown[]) => h.transferCrossRegistry(...a) }),
}))
vi.mock('@/services/api/command', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>()
  const quiet = Object.fromEntries(Object.entries(real).map(([k, v]) => [k, typeof v === 'function' ? vi.fn(async () => null) : v]))
  return {
    ...quiet,
    fundAgentLocal: (...a: unknown[]) => h.fundAgentLocal(...a), fundAgentRemote: (...a: unknown[]) => h.fundAgentRemote(...a),
    transferAgentRemote: (...a: unknown[]) => h.transferAgentRemote(...a),
  }
})
vi.mock('@/services/api/exchangeService', () => ({ exchangeService: h.anything() }))
vi.mock('@/services/api/fx', () => ({ fxService: h.anything() }))
vi.mock('@/services/api/consulApi', () => ({ consulApi: h.anything() }))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/services/api/client', () => {
  const api = h.anything({ get: async () => ({ data: {} }), post: (...a: unknown[]) => h.apiPost(...a) })
  return { default: api, apiClient: api }
})
vi.mock('@/services/api/guild', () => ({ guildApi: h.anything({ post: (...a: unknown[]) => h.guildPost(...a) }) }))
vi.mock('@/services/api/discovery', () => ({ discoveryService: h.anything() }))
vi.mock('@/services/api/chat', () => ({ chatApi: h.anything() }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({
    credAgents: ref([]), noAgentReason: ref(''), chooseReason: ref(''), ensureAgentFor: async () => true,
    restoreActing: async () => true,
  }),
}))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: ref({}) }),
  loadRegistryConfig: async () => ({}),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
  useRoute: () => reactive({ query: {}, params: {}, path: '/' }),
  RouterLink: { name: 'RouterLink', template: '<a><slot /></a>' },
}))

// the command centre's map is not part of this, and its template does not compile outside the build
vi.mock('./GalacticMap.vue', () => ({ default: { name: 'GalacticMap', render: () => null } }))

import PocketTrade from './pocket/PocketTrade.vue'
import OrganizationDashboard from './OrganizationDashboard.vue'
import ForexDesk from './ForexDesk.vue'
import GalacticCommand from './GalacticCommand.vue'
import CrossRegistryTransfer from '../components/staking/CrossRegistryTransfer.vue'
import BridgeQuickActions from '../components/bridge/BridgeQuickActions.vue'
import BridgeTerminal from '../components/bridge/BridgeTerminal.vue'
import BuyServicePanel from '../components/BuyServicePanel.vue'

/** no response at all: not an answer, so the value may have moved */
const lost = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
const COMPLETED = { status: 'completed', transaction_id: 'tx-1', transfer_id: 'tx-1', amount: '5' }

async function mounted(c: any, props: Record<string, unknown> = {}) {
  const w = shallowMount(c, { props, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w
}
const toasts = () => [...h.ui.showError.mock.calls, ...h.ui.showWarning.mock.calls].map(a => a.join(' ')).join(' | ')

/** One handler: how to set it up, press it, which key the press asked with, and what it then says. */
interface Door {
  name: string
  spy: () => ReturnType<typeof vi.fn>
  keyOf: (call: any[]) => unknown
  open: () => Promise<{ press: (amount: string) => Promise<void>; said: () => string }>
}

const doors: Door[] = [
  {
    name: "Pocket: fund an agent from the organization's account",
    spy: () => h.fundOrgAgent,
    keyOf: c => c[3],
    open: async () => {
      const w = await mounted(PocketTrade)
      const vm = w.vm as any
      return {
        press: async (amount) => { Object.assign(vm, { orgId: 'o1', fundDid: PAYEE, fundAmt: amount }); await vm.fundAgent(); await flushPromises() },
        said: () => String(vm.fundMsg?.txt ?? ''),
      }
    },
  },
  {
    name: 'organization page: sweep the treasury',
    spy: () => h.sweepOrgTreasury,
    keyOf: c => c[2],
    open: async () => {
      const w = await mounted(OrganizationDashboard)
      const vm = w.vm as any
      return {
        press: async (dest) => { vm.sweepDest = `${PAYEE}-${dest}`; await vm.doSweepTreasury(); await flushPromises() },
        said: toasts,
      }
    },
  },
  ...(['local', 'cross-registry'] as const).map((kind): Door => ({
    name: `Forex desk: send (${kind})`,
    spy: () => (kind === 'local' ? h.transfer : h.transferCrossRegistry),
    keyOf: c => c[1]?.idempotencyKey,
    open: async () => {
      const w = await mounted(ForexDesk)
      const vm = w.vm as any
      return {
        press: async (amount) => {
          // a recipient of one's own is a local send, anybody else's a send to another registry
          const to = kind === 'local' ? 'did:theprotocol:mine-too' : PAYEE
          Object.assign(vm, { fromDid: MINE, recipient: to, amount })
          await flushPromises()
          await vm.doSend()
          await flushPromises()
        },
        said: toasts,
      }
    },
  })),
  {
    name: 'cross-registry transfer dialog',
    spy: () => h.transferCrossRegistry,
    keyOf: c => c[1]?.idempotencyKey,
    open: async () => {
      const w = await mounted(CrossRegistryTransfer, { show: true, maxAmount: '' })
      const vm = w.vm as any
      return {
        press: async (amount) => { Object.assign(vm, { receiverDid: PAYEE, amount }); await vm.confirmTransfer(); await flushPromises() },
        said: toasts,
      }
    },
  },
  {
    name: 'bridge quick actions: fund',
    spy: () => h.fundAgentLocal,
    keyOf: c => c[1],
    open: async () => {
      const w = await mounted(BridgeQuickActions, { targetDid: PAYEE, targetName: 'Payee', currency: 'SBXA' })
      const vm = w.vm as any
      return {
        press: async (amount) => {
          await w.find('[data-testid="qa-fund"]').trigger('click')
          await vm.onConfirm({ amount, reason: '' })
          await flushPromises()
        },
        said: () => String(vm.outcome?.text ?? ''),
      }
    },
  },
  ...(['local', 'another registry'] as const).map((where): Door => ({
    name: `command centre: fund an agent (${where})`,
    spy: () => (where === 'local' ? h.fundAgentLocal : h.fundAgentRemote),
    keyOf: c => (where === 'local' ? c[1] : c[3]),
    open: async () => {
      const w = await mounted(GalacticCommand)
      const vm = w.vm as any
      return {
        press: async (amount) => {
          if (where === 'local') vm.openFundAgent(PAYEE, 'Payee')
          else vm.openFundAgentRemote('nila', PAYEE, 'Payee')
          vm.onAmountConfirm({ amount, reason: '' })
          await flushPromises()
        },
        said: toasts,
      }
    },
  })),
  {
    name: 'command centre: my agent sends to an agent',
    spy: () => h.transferAgentRemote,
    keyOf: c => c[3],
    open: async () => {
      const w = await mounted(GalacticCommand)
      const vm = w.vm as any
      vm.dir = { local_key: 'eu', registries: [{ key: 'eu', name: 'eu', is_local: true, currency: 'ECU', capabilities: [] }] }
      vm.selAgent = { registryId: '__local__', did: PAYEE, name: 'Payee' }
      await flushPromises()
      return {
        press: async (amount) => {
          vm.onAct({ id: 'transfer_from_my_agent', payload: { toDid: PAYEE, toName: 'Payee' } })
          vm.onAmountConfirm({ amount, reason: '' })
          await flushPromises()
        },
        said: toasts,
      }
    },
  },
  {
    name: 'bridge terminal: post a Guild order',
    spy: () => h.guildPost,
    keyOf: c => c[1],
    open: async () => {
      const w = await mounted(BridgeTerminal, { lane: 'guild' })
      const vm = w.vm as any
      return {
        press: async (amount) => { Object.assign(vm, { postTitle: 'Review', postBounty: amount }); await vm.doPostWork(); await flushPromises() },
        said: () => String(vm.errorText ?? ''),
      }
    },
  },
  {
    name: 'buy a service',
    spy: () => h.apiPost,
    keyOf: c => c[2]?.headers?.['Idempotency-Key'],
    open: async () => {
      const w = await mounted(BuyServicePanel, { did: PAYEE })
      const vm = w.vm as any
      return {
        press: async (words) => { vm.prompt = `translate ${words}`; await vm.doBuy(); await flushPromises() },
        said: () => String(vm.buyError ?? ''),
      }
    },
  },
]

describe('a button that moves units keeps its key until the registry has answered', () => {
  beforeEach(() => {
    h.keys = 0
    window.sessionStorage.clear()
    for (const f of [h.fundOrgAgent, h.sweepOrgTreasury, h.transfer, h.transferCrossRegistry, h.fundAgentLocal, h.fundAgentRemote, h.transferAgentRemote, h.guildPost, h.apiPost]) f.mockReset()
    for (const f of Object.values(h.ui)) f.mockReset()
  })

  for (const door of doors) {
    it(door.name, async () => {
      const spy = door.spy()
      // the buy reads its answer under `data`, as the API client gives it
      spy.mockRejectedValueOnce(lost()).mockResolvedValue(spy === h.apiPost ? { data: { ok: true, result: 'done' } } : COMPLETED)
      const { press, said } = await door.open()
      await press('5')
      expect(spy, 'the first press asked').toHaveBeenCalledTimes(1)
      expect(said(), 'a lost answer is not a failure').toContain('Not known yet')
      await press('5')
      expect(spy).toHaveBeenCalledTimes(2)
      const [first, second] = spy.mock.calls.map(c => door.keyOf(c))
      expect(first, 'the press carries a key').toBeTruthy()
      expect(second, 'the press after a lost answer is the same request').toBe(first)
      await press('5')
      expect(door.keyOf(spy.mock.calls[2]), 'after an answer the next press is a new request').not.toBe(first)
    })
  }
})

// The command centre nudges its map with a `resize` 60, 320 and 900 ms after it mounts, and unmounting does not cancel that. One
// that fires after this file's window is gone fails the whole run, so the file waits them out.
afterAll(async () => { await new Promise(r => setTimeout(r, 1000)) })
