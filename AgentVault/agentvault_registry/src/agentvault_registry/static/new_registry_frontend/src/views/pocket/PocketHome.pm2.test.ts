/**
 * V0685 85-PM2 (design 84-PM section 5, Home): Home is the balance, the three moves (Send, Receive, Lock), Recent activity and nothing
 * that does a second job. Asking the registry for units is the second option inside Receive, the quick actions' request flow runs
 * padless (no pad, no "acting as" sentence), the Advanced tile and the accounts list are gone. BASE (85-PM tip): a pad of quick
 * actions, an Advanced tile, an Accounts list and no way to ask the registry from Receive.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h as vh, reactive, ref } from 'vue'

const h = vi.hoisted(() => ({
  route: null as any, replace: vi.fn(async () => {}), open: vi.fn(), restore: vi.fn(async () => {}), reload: vi.fn(),
  summary: vi.fn(), mine: vi.fn(), staking: { on: true }, sendProps: {} as Record<string, unknown>, activityProps: {} as Record<string, unknown>,
  qaProps: {} as Record<string, unknown>,
}))
vi.mock('vue-router', () => ({ useRoute: () => h.route, useRouter: () => ({ replace: h.replace, push: vi.fn() }) }))
vi.mock('@/services/api/developers', () => ({ developerApi: { getTegSummary: (...a: unknown[]) => h.summary(...a) } }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: (...a: unknown[]) => h.mine(...a) } }))
vi.mock('@/services/api/teg', () => ({ tegApi: { getTransactions: vi.fn(async () => ({ transactions: [] })) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, agentToken: null, agentTokenVia: '' }) }))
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

beforeEach(() => {
  h.replace.mockClear(); h.open.mockClear(); h.restore.mockClear(); h.reload.mockClear()
  h.summary.mockReset().mockResolvedValue({ agent_count: 2, total_liquid_balance: 100, total_staked_balance: 0, currency: 'ECU' })
  h.mine.mockReset().mockResolvedValue([{ did: 'did:theprotocol:a1' }])
  h.staking.on = true
})

describe('the three moves and what left Home', () => {
  it('Send, Receive and Lock are the only actions: no Advanced tile, the desktop console is the Menu\'s', async () => {
    const w = await home()
    const bar = w.find('.ph-actions')
    expect(bar.findAll('button, a').map((e) => e.attributes('data-testid'))).toEqual(['ph-send', 'ph-receive', 'ph-lock'])
    expect(bar.find('a[href="#/mission-control"]').exists()).toBe(false)
    expect(bar.text()).not.toContain('Advanced')
  })

  it('Lock shows only where the registry opens locks', async () => {
    h.staking.on = false
    const w = await home()
    expect(w.find('.ph-actions').findAll('button').map((e) => e.attributes('data-testid'))).toEqual(['ph-send', 'ph-receive'])
  })

  it('there is no accounts list and no second pad: the quick actions run padless and the page has no Accounts heading', async () => {
    const w = await home()
    expect(w.text()).not.toContain('Accounts')
    expect(w.find('.ph-qa').exists()).toBe(false)
    expect(h.qaProps.padless).toBe(true)
    expect(h.qaProps.sendMode).toBe('emit')
  })

  it('the agent count opens Agents', async () => {
    const w = await home()
    const chip = w.find('[data-testid="ph-agents-chip"]')
    expect(chip.attributes('href')).toBe('/pocket/agents')
    expect(chip.text()).toContain('2 agents')
  })
})

describe('Recent activity', () => {
  it('shows the newest five with an All activity link', async () => {
    const w = await home()
    const sec = w.find('[data-testid="ph-recent"]')
    expect(sec.exists()).toBe(true)
    expect(sec.find('h2').text()).toBe('Recent activity')
    expect(sec.find('[data-testid="ph-all-activity"]').attributes('href')).toBe('/pocket/activity')
    expect(h.activityProps).toMatchObject({ compact: true, limit: 5 })
  })

  it('the balance refresh reads the activity again', async () => {
    const w = await home()
    h.reload.mockClear()
    await w.findAll('.ph-eye')[1].trigger('click')
    await flushPromises()
    expect(h.reload).toHaveBeenCalledTimes(1)
  })
})

describe('Receive carries the request door', () => {
  it('the sheet is asked to offer it, and its request closes the sheet and opens the request dialog on the acting agent', async () => {
    const w = await home()
    expect(h.sendProps.askRegistry).toBe(true)
    await w.find('[data-testid="ph-receive"]').trigger('click')
    expect(h.sendProps).toMatchObject({ open: true, mode: 'receive' })
    w.findComponent({ name: 'PocketSend' }).vm.$emit('request')
    for (let i = 0; i < 3; i++) await flushPromises()
    expect(h.sendProps.open).toBe(false)
    expect(h.restore).toHaveBeenCalled()
    expect(h.open).toHaveBeenCalledWith('request')
  })

  it('the funding door (?fund=1) still opens the request dialog', async () => {
    await home({ fund: '1' })
    expect(h.open).toHaveBeenCalledWith('request')
  })
})

describe('the first-run guard keeps its reading', () => {
  it('a summary that says no agents and an owned list that agrees shows the create door', async () => {
    h.summary.mockResolvedValue({ agent_count: 0, total_liquid_balance: 0, total_staked_balance: 0 })
    h.mine.mockResolvedValue([])
    const w = await home()
    expect(w.find('[data-testid="ph-first-run"]').exists()).toBe(true)
  })

  it('an owned agent hides it even when the summary says none', async () => {
    h.summary.mockResolvedValue({ agent_count: 0, total_liquid_balance: 0, total_staked_balance: 0 })
    h.mine.mockResolvedValue([{ did: 'did:theprotocol:a1' }])
    const w = await home()
    expect(w.find('[data-testid="ph-first-run"]').exists()).toBe(false)
  })

  it('the owned list is one row: only its existence matters here', async () => {
    await home()
    expect(h.mine).toHaveBeenCalledWith({ limit: 1, sort: 'balance' })
  })
})
