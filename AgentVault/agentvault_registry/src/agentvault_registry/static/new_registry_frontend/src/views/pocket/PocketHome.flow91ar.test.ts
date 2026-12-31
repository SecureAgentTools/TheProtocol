/**
 * 91-AR: today's money in and out on the phone's home. A payment from another registry stands in the ledger with the receiver as
 * its sender too: it is money in, once. A `lock` row from an account to itself moves nothing.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h as vh, reactive, ref } from 'vue'

const h = vi.hoisted(() => ({
  route: null as any, replace: vi.fn(async () => {}), open: vi.fn(), restore: vi.fn(async () => {}), reload: vi.fn(),
  summary: vi.fn(), mine: vi.fn(), staking: { on: true }, sendProps: {} as Record<string, unknown>, activityProps: {} as Record<string, unknown>,
  qaProps: {} as Record<string, unknown>, rows: [] as Record<string, unknown>[],
}))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ replace: h.replace, push: vi.fn() }) }))
vi.mock('@/services/api/developers', () => ({ developerApi: { getTegSummary: (...a: unknown[]) => h.summary(...a) } }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: (...a: unknown[]) => h.mine(...a) } }))
vi.mock('@/services/api/teg', () => ({ tegApi: { getTransactions: vi.fn(async () => ({ transactions: h.rows })) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:me' }, agentToken: 'jwt', agentTokenVia: '' }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => reactive({ agentCreatedTick: 0, openQuickAgentModal: vi.fn() }) }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({ restoreActing: () => h.restore(), sealedLocked: ref(false), credAgents: ref([]) }),
}))
vi.mock('@/composables/usePocketLock', () => ({ usePocketLock: () => ({ vaultInfo: () => ({ state: 'sealed' }) }) }))
vi.mock('@/composables/usePullToRefresh', () => ({
  usePullToRefresh: () => ({ ptrH: ref(0), ptrArmed: ref(false), onTouchStart() {}, onTouchMove() {}, onTouchEnd() {} }),
}))
vi.mock('@/composables/useLedgerStream', () => ({
  useLedgerStream: () => ({ anyConnected: ref(false), totalEvents: ref(0), droppedForRender: ref(0), onVerbs: () => () => {} }),
}))
vi.mock('@/composables/useRegistryConfig', () => ({
  useRegistryConfig: () => ({ config: computed(() => ({ staking_enabled: h.staking.on })) }),
}))
vi.mock('@/composables/useActingContext', () => ({ useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v ?? '0') }) }))
vi.mock('@/composables/useFrameManifest', () => ({ currentOwnCurrency: () => 'ECU' }))
vi.mock('@/composables/usePocketPrivacy', () => ({ usePocketPrivacy: () => ({ hidden: ref(false), toggle() {}, mask: (s: string) => s }) }))
vi.mock('@/composables/usePocketNfc', () => ({ payRef: (v: unknown) => (v ? String(v) : undefined) }))

import PocketHome from './PocketHome.vue'

const link = { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>' }
const SendStub = defineComponent({
  name: 'PocketSend',
  props: { open: Boolean, mode: String, ccy: String, askRegistry: Boolean, initialTo: String, initialAmount: String, initialMemo: String, initialPermit: String, initialPlan: String },
  emits: ['close', 'sent', 'request'],
  setup(props) { return () => { h.sendProps = { ...props }; return vh('div', { 'data-testid': 'send-stub' }) } },
})
const ActivityStub = defineComponent({
  name: 'PocketActivity',
  props: { compact: Boolean, limit: Number },
  setup(props, { expose }) { expose({ reload: h.reload }); return () => { h.activityProps = { ...props }; return vh('div', { 'data-testid': 'activity-stub' }) } },
})
const QaStub = defineComponent({
  name: 'BridgeQuickActions',
  props: { padless: Boolean, sendMode: String, targetDid: String, ownedDids: Array, currency: String, actingHint: String },
  setup(props, { expose }) { expose({ open: h.open }); return () => { h.qaProps = { ...props }; return vh('div', { 'data-testid': 'qa-stub' }) } },
})
const stubs = { Icon: true, RouterLink: link, 'router-link': link, PocketSend: SendStub, PocketStake: true, PocketActivity: ActivityStub, BridgeQuickActions: QaStub }

async function home(query: Record<string, string> = {}) {
  h.route = reactive({ name: 'pocket-home', path: '/pocket/home', fullPath: '/pocket/home', query })
  const w = mount(PocketHome, { global: { stubs } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}

const ME = 'did:theprotocol:me'
const row = (type: string, from: string, to: string, amount: string) =>
  ({ transaction_id: type + from + to + amount, transaction_type: type, sender_agent_id: from, receiver_agent_id: to, amount, fee_amount: '0',
    status: 'completed', timestamp: new Date().toISOString() })

beforeEach(() => {
  h.summary.mockReset().mockResolvedValue({ agent_count: 1, total_liquid_balance: 100, total_staked_balance: 0, currency: 'ECU' })
  h.mine.mockReset().mockResolvedValue([{ did: ME }])
})

describe("today's flow on the phone", () => {
  it('counts an arrival from another registry as money in only, and a lock row not at all', async () => {
    h.rows = [
      row('cross_teg_receive', ME, ME, '30'), row('transfer', 'did:theprotocol:a', ME, '5'),
      row('transfer', ME, 'did:theprotocol:b', '20'), row('cross_teg_send', ME, 'did:theprotocol:c', '10'), row('lock', ME, ME, '10'),
    ]
    const w = await home()
    const flow = w.find('[data-testid="ph-today-flow"]').text()
    expect(flow).toContain('+35 in')
    expect(flow).toContain('−30 out')
  })
})
