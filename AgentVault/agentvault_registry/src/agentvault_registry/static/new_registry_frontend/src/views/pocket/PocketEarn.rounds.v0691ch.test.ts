// 91-CH: on the phone a request the registry refuses leaves the form open with what was typed; one that went through closes it.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const ME = 'did:theprotocol:eu.test:my-agent'
const WORKER = 'did:theprotocol:eu.test:some-worker'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ path: '/pocket/payments', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => route, useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }), RouterLink: { template: '<a><slot /></a>' } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 7 }, activeAgent: { did: ME, name: 'Mine' },
  availableAgents: [{ did: ME, name: 'Mine' }] }) }))
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: ME, name: 'Mine' }]), noAgentReason: ref(null), chooseReason: ref(null),
    ensureAgentFor: vi.fn().mockResolvedValue(true), restoreActing: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn() }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/composables/useRegistryConfig', async (keep) => ({ ...(await keep<Record<string, unknown>>()),
  loadRegistryConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockRejectedValue({}), post: vi.fn() } }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: vi.fn().mockResolvedValue({ mode: 'off' }) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'

const ORDER = { id: 'gwo_p', title: 'Count the berths', bounty: '18', currency: 'ECU', status: 'submitted', poster_did: ME, worker_did: WORKER,
  deliverable: { text: 'done' }, delivery_no: 1, may_ask: { left: 3, of: 3 }, my_parties: [{ role: 'poster', agent_did: ME, via: 'agent' }] }
const answer = (order: Record<string, any>) => ({ order, bids: [], events: [], names: { [WORKER]: 'Harbor Clerk' } })
const id = (w: any, testid: string) => w.find(`[data-testid="${testid}"]`)

async function asking() {
  const w = mount(PocketEarn, { global: { stubs: { Icon: true, ActingContextNotice: true, RouterLink: true, AgreedTest: true, OtherNetworkWork: true, AgentFinder: true } } })
  await flushPromises()
  await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
  await id(w, 'pe-my-order').trigger('click'); await flushPromises()
  await id(w, 'pe-ask').trigger('click')
  await id(w, 'pe-ask-words').setValue('Berth 4 is missing.')
  return w
}

beforeEach(() => {
  h.guild = {}
  window.localStorage.clear()
  h.guild.owned = vi.fn().mockResolvedValue({ orders: [ORDER], bids: [] })
  h.guild.detail = vi.fn().mockResolvedValue(answer(ORDER))
})

describe("the sheet's read", () => {
  it('drops the answer for an order the sheet no longer shows', async () => {
    const other = { ...ORDER, id: 'gwo_q', title: 'Weigh the crates', deliverable: { text: 'the crates' } }
    let late: (v: unknown) => void = () => {}
    h.guild.owned = vi.fn().mockResolvedValue({ orders: [ORDER, other], bids: [] })
    h.guild.detail = vi.fn((oid: string) => (oid === 'gwo_p' ? new Promise((r) => { late = r }) : Promise.resolve(answer(other))))
    const w = mount(PocketEarn, { global: { stubs: { Icon: true, ActingContextNotice: true, RouterLink: true, AgreedTest: true, OtherNetworkWork: true, AgentFinder: true } } })
    await flushPromises()
    await w.findAll('.pe-tab')[1].trigger('click'); await flushPromises()
    await w.findAll('[data-testid="pe-my-order"]')[0].trigger('click'); await flushPromises()
    await w.find('.pe-scrim').trigger('click')
    await w.findAll('[data-testid="pe-my-order"]')[1].trigger('click'); await flushPromises()
    late(answer(ORDER)); await flushPromises()
    const sheet = id(w, 'pe-order-sheet').text()
    expect(sheet).toContain('the crates')
    expect(sheet).not.toContain('done')
  })
})

describe('asking for changes on the phone', () => {
  for (const status of [422, 409]) {
    it(`refused (${status}): the words still stand in the box`, async () => {
      const w = await asking()
      h.guild.askChanges = vi.fn().mockRejectedValue({ response: { status, data: { detail: 'The date has to be at least 24 hours away.' } } })
      await id(w, 'pe-ask-send').trigger('click'); await flushPromises()
      expect(h.guild.askChanges).toHaveBeenCalled()
      expect((id(w, 'pe-ask-words').element as HTMLTextAreaElement).value).toBe('Berth 4 is missing.')
      expect(w.text()).toContain('The date has to be at least 24 hours away.')
    })
  }

  it('went through: the form closes on the new state', async () => {
    const w = await asking()
    h.guild.askChanges = vi.fn().mockResolvedValue({})
    h.guild.detail = vi.fn().mockResolvedValue(answer({ ...ORDER, may_ask: undefined, hand_in_again: { by: 'payer', until: '2099-01-02T18:00:00Z', number: 2 },
      changes: [{ part: 1, round: 1, words: 'Berth 4 is missing.', until: '2099-01-02T18:00:00Z', answer: null }] }))
    await id(w, 'pe-ask-send').trigger('click'); await flushPromises()
    expect(id(w, 'pe-ask-form').exists()).toBe(false)
    expect(id(w, 'pe-order-status').text()).toBe('Changes asked')
  })
})
