import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

/**
 * V0687 87-SM point 3: the agent page's three bond doors (unlock, bond from a wallet agent, the treasury's backstop) show
 * a refusal in its own sentence. The registry sends a refusal that carries an object (a funds hold's `funds_hold_waits`,
 * a bond that has not matured, ...) as JSON text in `detail`; the page read `detail.message || detail`, which on a text
 * is the whole text: the braces, the code and the hold ids on the screen. It reads the refusal with services/api/refusal
 * now, as the held-release form does. The unlock's refusal was set and drawn nowhere (the error line sat in the
 * no-bond block only); it has its own line in the unlock block.
 *
 * The answers are in the shape the registry really sends: the problem body of errors.py, `detail` the JSON text of the
 * object a route raised (services/funds_hold.py Wait.detail(), services/reputation_bond.py's 409 objects).
 */
const h = vi.hoisted(() => ({ agent: null as any, block: null as any, err: null as any }))
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn((url: string) => {
      if (url === '/developers/me/funds-holds') return Promise.resolve({ data: { mode: 'shadow', holds: [] } })
      return Promise.reject(Object.assign(new Error('404'), { response: { status: 404 } }))
    }),
    post: vi.fn().mockRejectedValue(new Error('no')), patch: vi.fn().mockRejectedValue(new Error('no')),
  },
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: { get: vi.fn().mockRejectedValue(new Error('no')) } }))
vi.mock('@/services/api/reputationBond', () => ({
  reputationBondApi: {
    getAgentReputation: vi.fn(() => Promise.resolve(h.block)),
    unlock: vi.fn(() => Promise.reject(h.err)),
    bondFromWallet: vi.fn(() => Promise.reject(h.err)),
    bondBackstop: vi.fn(() => Promise.reject(h.err)),
  },
  hiddenUntilBonded: () => false,
}))
vi.mock('@/stores/agents', () => ({
  useAgentStore: () => ({
    currentAgent: h.agent, fetchAgentById: vi.fn(), fetchMyAgents: vi.fn(),
    agents: [{ did: 'did:theprotocol:eu.test:wallet', name: 'Wallet', card_data: { tags: ['wallet'] } }],
  }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, token: 't', user: { id: 2, is_admin: false } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
const DID = 'did:theprotocol:eu.test:bonded-provider'
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn() }),
  useRoute: () => ({ params: { agentId: 'did:theprotocol:eu.test:bonded-provider' }, query: {}, path: '/agent/x' }),
}))

import AgentDetails from './AgentDetails.vue'

const stubs = { Icon: true, ZKPVerifiedBadge: true, AgentLineageTree: true, AgentAccessPanel: true, BondMaturityBar: true,
  TrackRecordPanel: true, ReadFailedNotice: true, UserAvatar: true, RouterLink: true, QuantumCard: true }
const agentOf = (owner: number) => ({ id: 'a1', did: DID, name: 'Provider', description: 'd', status: 'active',
  created_at: '2026-11-01T00:00:00Z', last_active_at: null, liquid_balance: 0, staked_balance: 0, reputation_score: 50,
  card_data: { name: 'Provider' }, creator_developer_id: owner })

/** what the registry sends for a refusal: errors.py's problem body, `detail` the JSON text of an object a route raised */
function refusedWith(status: number, title: string, detail: unknown, path: string) {
  const text = typeof detail === 'string' ? detail : JSON.stringify(detail)
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { error: { detail: text }, type: 'https://docs.theprotocol.cloud/errors/error', title, status, detail: text, instance: path } },
  })
}
const HELD = { error: 'funds_hold_waits', message: 'Nothing moved: this agent\'s funds are held, and a payout to anyone but the agent waits until the hold ends.', hold_ids: ['fh_1'] }
const NOT_MATURED = { message: 'The bond has not matured yet.', progress: { done: 2, of: 3 } }
const NO_BOND = { bond: { status: 'none', currency: 'ECU' }, mode: 'enforce', treasury_backstop: true }
const MATURED = { bond: { status: 'matured', amount: '250', currency: 'ECU', progress: { pct: 100 }, unlock: { available: true, amount: '50', keeps: '200' } }, mode: 'enforce', treasury_backstop: false }

enableAutoUnmount(afterEach)
beforeEach(() => {
  h.agent = agentOf(2)
  h.block = NO_BOND
  h.err = null
  ;(globalThis as any).fetch = vi.fn(() => Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) }))
})

async function press(testid: string, errorId: string) {
  const w = mount(AgentDetails, { global: { stubs } })
  await flushPromises()
  const b = w.find(`[data-testid="${testid}"]`)
  expect(b.exists(), `${testid} is drawn`).toBe(true)
  await b.trigger('click')
  await flushPromises()
  return w.find(`[data-testid="${errorId}"]`)
}

describe('the agent page says what the registry refused, in its sentence', () => {
  it('bond from a wallet agent: the message of an object refusal, not its text', async () => {
    h.err = refusedWith(423, 'Locked', HELD, `/api/v1/developers/me/agents/${DID}/reputation-bond`)
    const line = await press('agd-bond-wallet', 'agd-bond-error')
    expect(line.exists()).toBe(true)
    expect(line.text()).toBe(HELD.message)
    for (const raw of ['{', '}', 'funds_hold_waits', 'hold_ids', 'fh_1']) expect(line.text()).not.toContain(raw)
  })

  it('the treasury backstop: the same', async () => {
    h.err = refusedWith(423, 'Locked', HELD, `/api/v1/developers/me/agents/${DID}/reputation-bond/backstop`)
    const line = await press('agd-bond-backstop', 'agd-bond-error')
    expect(line.text()).toBe(HELD.message)
    expect(line.text()).not.toContain('{')
  })

  it('the unlock: its refusal is drawn, in its sentence', async () => {
    h.block = MATURED
    h.err = refusedWith(409, 'Conflict', NOT_MATURED, `/api/v1/developers/me/agents/${DID}/reputation-bond/unlock`)
    const line = await press('agd-bond-unlock', 'agd-bond-unlock-error')
    expect(line.exists(), 'an unlock refusal had no line to be drawn in').toBe(true)
    expect(line.text()).toBe('The bond has not matured yet.')
    expect(line.text()).not.toContain('progress')
  })

  it('a refusal that is a sentence stays as it came', async () => {
    h.err = refusedWith(403, 'Forbidden', 'This registry does not backstop bonds from its treasury. Fund the bond from the agent\'s balance or from a wallet agent you own.',
      `/api/v1/developers/me/agents/${DID}/reputation-bond/backstop`)
    const line = await press('agd-bond-backstop', 'agd-bond-error')
    expect(line.text()).toBe('This registry does not backstop bonds from its treasury. Fund the bond from the agent\'s balance or from a wallet agent you own.')
  })

  it('an object with no message says the fallback, never the braces; no answer at all says its own words', async () => {
    h.err = refusedWith(500, 'Internal Server Error', { error: 'boom' }, `/api/v1/developers/me/agents/${DID}/reputation-bond`)
    const line = await press('agd-bond-wallet', 'agd-bond-error')
    expect(line.text()).toBe('Bond failed')
    h.err = new Error('Network Error')
    const again = await press('agd-bond-wallet', 'agd-bond-error')
    expect(again.text()).toBe('Network Error')
  })

  it('a bond that goes through leaves no error line', async () => {
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    expect(w.find('[data-testid="agd-bond-error"]').exists()).toBe(false)
    expect(w.find('[data-testid="agd-bond-unlock-error"]').exists()).toBe(false)
  })
})
