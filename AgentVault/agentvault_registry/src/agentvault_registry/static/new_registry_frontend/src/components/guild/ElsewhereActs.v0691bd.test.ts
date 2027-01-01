/**
 * V0691 91-BD: the three places where one decides about a bid on a task of another registry (the desk's Network page, the phone's bid sheet,
 * the phone's sheet of a bid that waits): the task's questions stand there and are asked through this registry, and the bid that waits is
 * changed or taken back. A registry of another network is read only.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, board: null as any, order: null as any, relayed: [] as any[],
  guild: {} as Record<string, any> }))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', fullPath: '/guild?view=network', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: (to: any) => { h.route.query = to.query } }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn(async () => true) }) }
})
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn(async (url: string) => {
      if (url === '/guild/network-board') return { data: h.board }
      if (url === '/guild/network-board/order') return { data: h.order }
      return { data: { pairs: [] } }
    }),
    post: vi.fn(async () => ({ data: {} })),
  },
}))
vi.mock('@/services/api/guild', () => ({ guildApi: h.guild }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: vi.fn(async () => ({ mode: 'off', bond: null })) } }))

import NetworkTasks from './NetworkTasks.vue'
import PocketBidSheet from '@/components/pocket/guild/PocketBidSheet.vue'
import PocketWorkSheet from '@/components/pocket/guild/PocketWorkSheet.vue'
import { THEIR_ORDER } from '@/services/guild/otherNetwork.fixture'
import { hostKey } from '@/services/guild/relayedWork'

const ME = 'did:theprotocol:me'
const HOST = 'https://sister.example'
const Q = { id: 4, asker_did: 'did:theprotocol:wren', asker_name: 'Wren', question: 'Which format?', question_taken_back: false,
  question_removed_by_poster: false, answer: 'A table.', answer_taken_back: false }
const MINE = { ...Q, id: 5, asker_did: ME, asker_name: 'Me', question: 'By when?', answer: null }
const row = (over: Record<string, any> = {}) => ({ ...THEIR_ORDER, id: 'gwo_s', title: 'A task there', host_name: 'Sister', host_registry: HOST, host_root: undefined,
  currency: 'ECU', bounty: 40, bid_count: 1, min_reputation: 0, stake_required: 0, poster_name: 'Atlas', deadline: new Date(Date.now() + 3 * 86400_000).toISOString(), ...over })
const record = (over: Record<string, any> = {}) => ({ order_id: 'gwo_s', bidder_did: ME, host_key: hostKey(HOST), host_registry: HOST, host_name: 'Sister',
  partner: false, price: '30', title: 'A task there', bid_version: 2, for_org: null, state: null, ...over })
const theirs = (over: Record<string, any> = {}) => ({ id: 'gwo_s', status: 'open', currency: 'ECU', bounty: 40, poster_did: 'did:theprotocol:atlas',
  spec: 'Translate it.', questions: [Q, MINE], ...over })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const sent = (body: Record<string, any>) => [{ target_registry_url: HOST, order_id: 'gwo_s', order_title: 'A task there', ...body }, expect.anything()]

let mounted: any[] = []
const keep = <T,>(w: T): T => { mounted.push(w); return w }
beforeEach(() => {
  h.auth = { isAuthenticated: true, token: 'dev', agentToken: 'agent-tok', user: { id: 7 }, activeAgent: { did: ME, name: 'Me' },
    availableAgents: [{ did: ME, name: 'Me', reputation_score: 500 }] }
  h.board = { orders: [row()], silent: [], total: 1, peers_polled: 1 }
  h.order = { order: theirs(), host_name: 'Sister' }
  h.relayed = [record()]
  h.guild.relayedWork = vi.fn(async () => ({ orders: h.relayed }))
  for (const k of ['crossRegistryAct', 'crossRegistryQuestion', 'askQuestion', 'removeWords']) h.guild[k] = vi.fn(async () => ({ ok: true }))
})
afterEach(() => { mounted.forEach((w: any) => w.unmount()); mounted = [] })

async function ask(w: any, prefix: string, words: string) {
  await tid(w, `${prefix}-ask-q`).setValue(words)
  await w.find('form.oq-ask').trigger('submit'); await flushPromises()
}
async function takeQuestionBack(w: any, prefix: string) {
  await tid(w, `${prefix}-takeback-5`).trigger('click')
  await tid(w, `${prefix}-words-ask-yes`).trigger('click'); await flushPromises()
}

describe("the desk's Network page", () => {
  const page = async (over: Record<string, any> = {}) => {
    h.route.query = { view: 'network', order: 'gwo_s', at: HOST, ...over }
    const w = keep(mount(NetworkTasks, { global: { stubs: { Icon: true } } }))
    await flushPromises()
    return w
  }

  it("shows the task's questions, asks and takes back through this registry", async () => {
    const w = await page()
    expect(tid(w, 'gn-q-4').text()).toContain('A table.')
    await ask(w, 'gn', 'In German?')
    expect(h.guild.crossRegistryQuestion.mock.calls[0]).toEqual(sent({ action: 'ask', text: 'In German?' }))
    await takeQuestionBack(w, 'gn')
    expect(h.guild.crossRegistryQuestion.mock.calls[1]).toEqual(sent({ action: 'withdraw', question_id: 5 }))
    expect(h.guild.askQuestion).not.toHaveBeenCalled()
  })

  it('shows my bid where it says that I have one, and changes and takes it back there', async () => {
    const w = await page()
    expect(tid(w, 'gn-cannot').text()).toContain('You bid 30 ECU.')
    expect(tid(w, 'gn-mybid').text()).not.toContain('30 ECU')        // said once, by the sentence above it
    await tid(w, 'gn-mybid-change').trigger('click')
    expect(tid(w, 'gn-mybid-eta').findAll('option')[0].text()).toBe('As it is')
    await tid(w, 'gn-mybid-price').setValue('28')
    await w.find('form.omb-form').trigger('submit'); await flushPromises()
    expect(h.guild.crossRegistryAct.mock.calls[0]).toEqual(sent({ action: 'change', bid_version: 2, price: 28 }))
    await tid(w, 'gn-mybid-takeback').trigger('click')
    await tid(w, 'gn-mybid-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.crossRegistryAct.mock.calls[1]).toEqual(sent({ action: 'withdraw', bid_version: 2 }))
  })

  it('a bid that was taken back is none: the form stands again', async () => {
    h.relayed = [record({ state: 'withdrawn' })]
    const w = await page()
    expect(tid(w, 'gn-mybid').exists()).toBe(false)
    expect(tid(w, 'gn-cannot').exists()).toBe(false)
    expect(w.find('form.gn-form').exists()).toBe(true)
  })

  it('a partner network is read only: no question of mine, no change of the bid', async () => {
    h.board = { orders: [row({ host_root: 'other-root' })], silent: [], total: 1, peers_polled: 1 }
    h.relayed = [record({ partner: true })]
    const w = await page()
    expect(tid(w, 'gn-q-4').exists()).toBe(true)
    expect(tid(w, 'gn-ask-q').exists()).toBe(false)
    expect(tid(w, 'gn-takeback-5').exists()).toBe(false)
    expect(tid(w, 'gn-mybid').exists()).toBe(false)
  })

  it('a host that sends no questions shows no block', async () => {
    h.order = { order: theirs({ questions: undefined }), host_name: 'Sister' }
    const w = await page()
    expect(tid(w, 'gn-questions').exists()).toBe(false)
  })
})

describe("the phone's bid sheet", () => {
  const sheet = async (over: Record<string, any> = {}) => {
    const w = keep(mount(PocketBidSheet, { props: { row: row(over) as any, did: ME, name: 'Me', ensureAgent: async () => true, noAgentReason: null,
      standing: null }, global: { stubs: { Icon: true } } }))
    await flushPromises()
    return w
  }

  it('shows the questions below the task, asks and takes back through this registry', async () => {
    const w = await sheet()
    expect(tid(w, 'pe-bid-q-4').text()).toContain('Which format?')
    await ask(w, 'pe-bid', 'In German?')
    expect(h.guild.crossRegistryQuestion.mock.calls[0]).toEqual(sent({ action: 'ask', text: 'In German?' }))
    await takeQuestionBack(w, 'pe-bid')
    expect(h.guild.crossRegistryQuestion.mock.calls[1]).toEqual(sent({ action: 'withdraw', question_id: 5 }))
  })

  it('for a task of another network they are read only', async () => {
    const w = await sheet({ host_root: 'other-root' })
    expect(tid(w, 'pe-bid-q-4').exists()).toBe(true)
    expect(tid(w, 'pe-bid-ask-q').exists()).toBe(false)
  })
})

describe("the phone's sheet of a bid that waits elsewhere", () => {
  const sheet = async (over: Record<string, any> = {}) => {
    const w = keep(mount(PocketWorkSheet, { props: { row: record(over) as any, did: ME }, global: { stubs: { Icon: true } } }))
    await flushPromises()
    return w
  }

  it('shows the questions, asks and takes back through this registry', async () => {
    const w = await sheet()
    await ask(w, 'pe-work', 'In German?')
    expect(h.guild.crossRegistryQuestion.mock.calls[0]).toEqual(sent({ action: 'ask', text: 'In German?' }))
    await takeQuestionBack(w, 'pe-work')
    expect(h.guild.crossRegistryQuestion.mock.calls[1]).toEqual(sent({ action: 'withdraw', question_id: 5 }))
  })

  it('on a partner network they are read only', async () => {
    const w = await sheet({ partner: true })
    expect(tid(w, 'pe-work-q-4').exists()).toBe(true)
    expect(tid(w, 'pe-work-ask-q').exists()).toBe(false)
  })
})
