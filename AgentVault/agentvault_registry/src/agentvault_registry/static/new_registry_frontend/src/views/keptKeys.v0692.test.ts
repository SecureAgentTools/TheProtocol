/**
 * 92-UK: the rest of the buttons that move units. Each one is pressed and its answer is lost (it may have been done): the same press
 * again must ask with the SAME key, and meanwhile say that the outcome is not known. A changed act asks with its own key, and the
 * first one keeps its key. Control: after an answer, the next press is a new request.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const PAYEE = 'did:theprotocol:6f1c2a9e-0b3d-4c55-9a7e-2f4d8c1b7e30'
const MINE = 'did:theprotocol:11111111-1111-4111-8111-111111111111'

const h = vi.hoisted(() => {
  const anything = (over: Record<string, any> = {}) => {
    const kept: Record<string, any> = {}
    return new Proxy(over, {
      get: (o, k: string) => (k === 'then' ? undefined : k in o ? o[k] : (kept[k] ??= vi.fn(async () => ({ items: [], agents: [] })))),
    })
  }
  const spies: Record<string, ReturnType<typeof vi.fn<(...a: unknown[]) => unknown>>> = {}
  for (const name of ['placeOrder', 'passportOrder', 'treasuryBuyback', 'treasurySell', 'ipoBuy', 'createListing', 'declareDividend',
    'treasuryDividend', 'treasuryTransfer', 'treasurySweep', 'mintTokens', 'crossTegFund', 'mint', 'receive', 'recordOffense', 'stake', 'unstake',
    'slashStake', 'sweepRouter']) spies[name] = vi.fn()
  const pick = (names: string[]) => Object.fromEntries(names.map(n => [n, (...a: unknown[]) => spies[n](...a)]))
  return { anything, pick, spies, keys: 0, ui: { showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() } }
})

vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), tp: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }),
}))
vi.mock('@/services/api/idempotencyKey', () => ({ newIdempotencyKey: () => `key-${++h.keys}` }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => reactive({
    user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true, isAdmin: true, activeAgent: { did: MINE, name: 'Mine' }, agentToken: 'agt.jwt',
    availableAgents: [{ did: MINE, name: 'Mine', hasCredentials: true, liquidBalance: '100' }],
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
vi.mock('@/stores/commandSessions', () => ({
  useCommandSessions: () => h.anything({
    adminTokenFor: () => 'adm.jwt', activeAgentFor: () => ({ did: MINE, token: 'agt.jwt' }), sessionFor: () => ({}), sessions: {},
  }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.anything() }))
vi.mock('@/services/api/teg', () => ({ tegApi: h.anything() }))
vi.mock('@/services/api/command', async (importOriginal) => {
  const real = await importOriginal<Record<string, unknown>>()
  const quiet = Object.fromEntries(Object.entries(real).map(([k, v]) => [k, typeof v === 'function' ? vi.fn(async () => null) : v]))
  return { ...quiet, listCloudOperators: async () => [], ...h.pick(['mintTokens', 'crossTegFund']) }
})
vi.mock('@/services/api/exchangeService', () => ({
  exchangeService: h.anything(h.pick(['placeOrder', 'passportOrder', 'treasuryBuyback', 'treasurySell', 'ipoBuy', 'createListing',
    'declareDividend', 'treasuryDividend', 'treasuryTransfer', 'treasurySweep'])),
}))
vi.mock('@/services/api/feeCollectorAdmin', () => ({ feeCollectorAdminService: h.anything(h.pick(['mint', 'receive'])) }))
vi.mock('@/services/api/enforcementAdmin', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()), enforcementAdmin: h.anything(h.pick(['recordOffense', 'slashStake'])),
}))
vi.mock('@/services/api/staking', () => ({ stakingApi: h.anything(h.pick(['stake', 'unstake'])) }))
vi.mock('@/services/api/fx', () => ({ fxService: h.anything(h.pick(['sweepRouter'])), fetchFxConfig: async () => null }))
vi.mock('@/services/api/consulApi', () => ({ consulApi: h.anything() }))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/services/api/client', () => {
  const api = h.anything({ get: async () => ({ data: {} }) })
  return { default: api, apiClient: api }
})
vi.mock('@/services/api/guild', () => ({ guildApi: h.anything() }))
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
  useRegistryConfig: () => ({ config: ref({}), localCurrency: ref('ECU') }),
  loadRegistryConfig: async () => ({}),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
  useRoute: () => reactive({ query: {}, params: {}, path: '/' }),
  RouterLink: { name: 'RouterLink', template: '<a><slot /></a>' },
}))
// the command centre's map is not part of this, and its template does not compile outside the build
vi.mock('./GalacticMap.vue', () => ({ default: { name: 'GalacticMap', render: () => null } }))

import GalacticCommand from './GalacticCommand.vue'
import AdminTreasury from './AdminTreasury.vue'
import AdminEnforcement from './AdminEnforcement.vue'
import AdminFx from './AdminFx.vue'
import CommandPalette from '../components/common/CommandPalette.vue'
import PocketTrade from './pocket/PocketTrade.vue'
import PocketStake from './pocket/PocketStake.vue'
import ExchangeDesk from './ExchangeDesk.vue'
import OrganizationDashboard from './OrganizationDashboard.vue'
import BridgeTerminal from '../components/bridge/BridgeTerminal.vue'

/** no response at all: not an answer, so the value may have moved */
const lost = () => Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' })
const DONE = {
  status: 'completed', transaction_id: 'tx-1', transfer_id: 'tx-1', amount: '5', qty: 5, symbol: 'ACME', total_amount: '5',
  order_id: 'o-1', order_status: 'open', fills: [], sent_amount: '5', sent_currency: 'ECU', new_fee_collector_balance: '1',
}

/** the handlers and their state alone: nothing here reads a picture, and most mocked reads answer no real page */
async function mounted(c: any, props: Record<string, unknown> = {}) {
  const w = shallowMount({ ...c, render: () => null }, { props, global: { stubs: { Icon: true } } })
  await flushPromises()
  return w.vm as any
}
const toasts = () => [...h.ui.showError.mock.calls, ...h.ui.showWarning.mock.calls].map(a => a.join(' ')).join(' | ')

/** One handler: how to set it up, press it (`n` makes the act: two numbers are two acts), where its key is, what it then says. */
interface Door {
  name: string
  spy: string
  keyAt: number
  open: () => Promise<{ press: (n: string) => Promise<void>; said: () => string }>
}
type Press = (vm: any, n: string) => Promise<unknown> | unknown
const door = (name: string, spy: string, keyAt: number, comp: any, press: Press, said: (vm: any) => string = toasts): Door => ({
  name, spy, keyAt,
  open: async () => {
    const vm = await mounted(comp)
    return { press: async n => { await press(vm, n); await flushPromises() }, said: () => String(said(vm) ?? '') }
  },
})

const LOCAL = { key: 'eu', name: 'eu', is_local: true, currency: 'ECU', capabilities: ['mint'] }
const REMOTE = { key: 'asia', name: 'asia', is_local: false, currency: 'ACU', capabilities: [] }
const inCommandCentre = (entry: Record<string, unknown>, act: Record<string, unknown>): Press => async (vm, n) => {
  vm.dir = { local_key: 'eu', registries: [LOCAL, REMOTE] }
  vm.selEntry = entry
  await flushPromises()
  vm.onAct(act)
  vm.onAmountConfirm({ amount: n, reason: '' })
}
const LISTING = { id: 'l1', symbol: 'ACME', status: 'trading', currency: 'ECU', organization_id: 'o1', stats: { last: '2', ipo_remaining: 100 } }
const onDesk = (act: Press): Press => async (vm, n) => {
  vm.sel = LISTING
  await flushPromises()
  await act(vm, n)
}
const orgAct = (kind: string, fields: (n: string) => Record<string, unknown>): Press => async (vm, n) => {
  Object.assign(vm, { treasuryActionRow: 'ACME', treasuryActionKind: kind, ...fields(n) })
  await flushPromises()
  await vm.confirmTreasuryAction()
}

const doors: Door[] = [
  door('command centre: issue units', 'mintTokens', 1, GalacticCommand, inCommandCentre(LOCAL, { id: 'mint_tokens', payload: { did: PAYEE } })),
  door('command centre: fund another registry', 'crossTegFund', 1, GalacticCommand, inCommandCentre(REMOTE, { id: 'cross_teg_fund' })),
  door('treasury page: issue units', 'mint', 1, AdminTreasury,
    (vm, n) => { vm.mintForm = { targetDid: PAYEE, amount: n, reason: 'admin_grant' }; return vm.executeMint() }, vm => vm.mintError),
  door('treasury page: return units to the treasury', 'receive', 1, AdminTreasury,
    (vm, n) => { vm.receiveForm = { sourceDid: PAYEE, amount: n, reason: 'dispute_slash', referenceId: '' }; return vm.executeReceive() }, vm => vm.receiveError),
  door('command palette: issue units', 'mint', 1, CommandPalette,
    (vm, n) => { vm.requestMint(n, PAYEE, 'admin_grant'); return vm.executeSlash() }),
  door('enforcement: record an offense', 'recordOffense', 2, AdminEnforcement,
    (vm, n) => { Object.assign(vm, { did: PAYEE, offenseSeverity: Number(n), confirmKind: 'offense' }); return vm.onConfirm('why') }, vm => vm.banner?.text),
  door('enforcement: slash locked units', 'slashStake', 3, AdminEnforcement,
    (vm, n) => { Object.assign(vm, { did: PAYEE, slashAmount: Number(n), confirmKind: 'slash' }); return vm.onConfirm('why') }, vm => vm.banner?.text),
  door('FX desk: sweep the router', 'sweepRouter', 3, AdminFx,
    (vm, n) => { vm.sweep = { to: PAYEE, amount: n }; return vm.doSweep() }, vm => vm.sweepError),
  door('Pocket: an exchange order', 'placeOrder', 1, PocketTrade,
    (vm, n) => { Object.assign(vm, { sel: LISTING, sheet: 'buy', otype: 'limit', qty: Number(n), price: '2', actorDid: MINE }); return vm.place() }, vm => vm.orderMsg?.txt),
  door('Pocket: an order on another registry', 'passportOrder', 1, PocketTrade,
    (vm, n) => { Object.assign(vm, { pp: { listing: { symbol: 'ACME' }, venue: { venue: 'asia' } }, ppQty: Number(n), ppPrice: '2', actorDid: MINE }); return vm.placePassport() }, vm => vm.ppMsg?.txt),
  door("Pocket: the firm's buyback", 'treasuryBuyback', 4, PocketTrade,
    async (vm, n) => { vm.listings = [LISTING]; Object.assign(vm, { orgId: 'o1', fQty: Number(n), fPrice: '2' }); await flushPromises(); await vm.firmAct('buyback') }, vm => vm.firmMsg?.txt),
  door("Pocket: the firm's sale", 'treasurySell', 6, PocketTrade,
    async (vm, n) => { vm.listings = [LISTING]; Object.assign(vm, { orgId: 'o1', fQty: Number(n), fPrice: '2' }); await flushPromises(); await vm.firmAct('sell') }, vm => vm.firmMsg?.txt),
  door('exchange desk: an order', 'placeOrder', 1, ExchangeDesk,
    onDesk((vm, n) => { Object.assign(vm.form, { side: 'buy', type: 'limit', qty: Number(n), price: '2' }); return vm.doPlace() })),
  door('exchange desk: a launch purchase', 'ipoBuy', 2, ExchangeDesk, onDesk(async (vm, n) => { vm.ipoQty = Number(n); await flushPromises(); await vm.doIpoBuy() })),
  door('exchange desk: a new listing', 'createListing', 1, ExchangeDesk,
    (vm, n) => { Object.assign(vm.listModal, { org_id: 'o1', symbol: 'NEW', ipo_float: Number(n), funding_agent_did: MINE }); return vm.doCreateListing() }),
  door('exchange desk: a distribution', 'declareDividend', 2, ExchangeDesk, onDesk((vm, n) => { vm.divModal.per_share = n; return vm.doDeclareDividend() })),
  door('organization page: a distribution', 'treasuryDividend', 3, OrganizationDashboard, orgAct('dividend', n => ({ taPerShare: n }))),
  door('organization page: a buyback', 'treasuryBuyback', 4, OrganizationDashboard, orgAct('buyback', n => ({ taQty: Number(n), taLimitPrice: '2' }))),
  door('organization page: a transfer', 'treasuryTransfer', 5, OrganizationDashboard, orgAct('transfer', n => ({ taDestDid: PAYEE, taAmount: n }))),
  door('organization page: a sweep between listings', 'treasurySweep', 4, OrganizationDashboard, orgAct('sweep', n => ({ taDestDid: 'OTHER', taAmount: n }))),
  door('organization page: a market sale', 'treasurySell', 6, OrganizationDashboard, orgAct('sell', n => ({ taQty: Number(n), taOrderType: 'market' }))),
  door('Pocket: lock units', 'stake', 1, PocketStake, (vm, n) => { vm.amount = n; return vm.doStake() }, vm => vm.msg?.text),
  door('Pocket: unlock units', 'unstake', 2, PocketStake, (vm, n) => vm.doUnstake({ id: `p${n}`, amount: n }), vm => vm.msg?.text),
  door('bridge terminal: lock units', 'stake', 1, BridgeTerminal, (vm, n) => { vm.stakeAmount = n; return vm.doStake() }, vm => vm.errorText),
]

describe('92-UK: a button that moves units keeps its key until the registry has answered', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    window.sessionStorage.clear()
    for (const f of [...Object.values(h.spies), ...Object.values(h.ui)]) f.mockReset()
  })

  for (const d of doors) {
    it(d.name, async () => {
      const spy = h.spies[d.spy]!
      spy.mockRejectedValueOnce(lost()).mockRejectedValueOnce(lost()).mockRejectedValueOnce(lost()).mockResolvedValue(DONE)
      const { press, said } = await d.open()
      const keys = () => spy.mock.calls.map(c => c[d.keyAt] as string | undefined)

      await press('5')
      expect(spy, 'the first press asked').toHaveBeenCalledTimes(1)
      expect(said(), 'a lost answer is not a failure').toContain('Not known yet')
      await press('5')
      expect(keys()[0], 'the press carries a key').toBeTruthy()
      expect(keys()[1], 'the press after a lost answer is the same request').toBe(keys()[0])
      await press('6')
      expect(keys()[2], 'a changed act is its own request').toBeTruthy()
      expect(keys()[2]).not.toBe(keys()[0])
      await press('5')
      expect(keys()[3], 'the first request keeps its key while another was pressed').toBe(keys()[0])
      await press('5')
      expect(keys()[4], 'after an answer the next press is a new request').not.toBe(keys()[0])
    })
  }

  it("an order's own id is the same on the press after a lost answer", async () => {
    h.spies.placeOrder!.mockRejectedValueOnce(lost()).mockResolvedValue(DONE)
    const d = doors.find(x => x.name === 'exchange desk: an order')!
    const { press } = await d.open()
    await press('7')
    await press('7')
    const [first, second] = h.spies.placeOrder!.mock.calls.map(c => (c[0] as { client_order_id: string }).client_order_id)
    expect(first).toBeTruthy()
    expect(second).toBe(first)
  })

  it('a buyback with no typed price asks at the same price after a lost answer', async () => {
    h.spies.treasuryBuyback!.mockRejectedValueOnce(lost()).mockResolvedValue(DONE)
    const vm = await mounted(PocketTrade)
    vm.listings = [LISTING]
    Object.assign(vm, { orgId: 'o1', fQty: 3, fPrice: '' })
    vm.sel = { ...LISTING, stats: { last: '2' } }
    await flushPromises()
    await vm.firmAct('buyback')
    vm.sel = { ...LISTING, stats: { last: '9' } }
    await flushPromises()
    await vm.firmAct('buyback')
    const [first, second] = h.spies.treasuryBuyback!.mock.calls
    expect(second![3]).toBe(first![3])
    expect(second![4]).toBe(first![4])
  })
})

describe('92-UK: a slash that answers with a move not confirmed is not done with', () => {
  beforeEach(() => { setActivePinia(createPinia()); h.spies.slashStake!.mockReset() })

  it.each([{ slash_error: 'no answer from the ledger' }, { slash_unknown: true }])('%o: the same press asks again with the same key, and says so', async (unsure) => {
    const vm = await mounted(AdminEnforcement)
    const press = async () => { Object.assign(vm, { did: PAYEE, slashAmount: 7, confirmKind: 'slash' }); await vm.onConfirm('unconfirmed move'); await flushPromises() }
    h.spies.slashStake!.mockResolvedValueOnce({ slashed: 0, ...unsure }).mockResolvedValue({ slashed: 7 })
    await press()
    expect(vm.banner?.ok).toBe(false)
    expect(vm.banner?.text).toContain('not confirmed')
    await press()
    expect(vm.banner?.ok).toBe(true)
    await press()
    const keys = h.spies.slashStake!.mock.calls.map((c: unknown[]) => c[3])
    expect(keys[1], 'the press after an unconfirmed move is the same request').toBe(keys[0])
    expect(keys[2], 'after a confirmed answer the next press is a new one').not.toBe(keys[1])
  })
})

describe('Galactic Command: the layout nudges stop with the page', () => {
  beforeEach(() => { setActivePinia(createPinia()); vi.useFakeTimers() })
  afterEach(() => vi.useRealTimers())

  it('a page that closed nudges nothing any more, and an open one still does', async () => {
    const resizes = vi.fn()
    window.addEventListener('resize', resizes)
    try {
      const open = shallowMount({ ...(GalacticCommand as object), render: () => null }, { global: { stubs: { Icon: true } } })
      await flushPromises()
      vi.advanceTimersByTime(1000)
      expect(resizes.mock.calls.length, 'the probe sees the nudges').toBeGreaterThan(0)
      const closed = shallowMount({ ...(GalacticCommand as object), render: () => null }, { global: { stubs: { Icon: true } } })
      await flushPromises()
      closed.unmount()
      resizes.mockClear()
      vi.advanceTimersByTime(1000)
      expect(resizes).not.toHaveBeenCalled()
      open.unmount()
    } finally {
      window.removeEventListener('resize', resizes)
    }
  })
})
