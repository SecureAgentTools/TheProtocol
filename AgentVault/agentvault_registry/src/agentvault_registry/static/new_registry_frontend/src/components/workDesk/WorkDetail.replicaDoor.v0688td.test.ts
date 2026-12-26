/**
 * V0688 88-TD part 2: with the work desk on, the drawer of a contract held on another network offers what Bridge > WORK > Contracts offers its provider:
 * Accept an offer, Deliver the next milestone, Cancel. The drawer showed parties and money only (the walk of the treaty on the sandbox, 23 December).
 * The door is the Bridge's own (components/contracts/ReplicaContractDoor); the drawer reads the contract again after each act.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const CLIENT = 'did:theprotocol:eu.test:client'
const WORKER = 'did:theprotocol:partner.test:worker'
const h = vi.hoisted(() => ({ get: null as any, accept: null as any, submit: null as any, acting: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { detail: vi.fn(), relayedWork: vi.fn(async () => ({ orders: [] })) } }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: (...a: any[]) => h.get(...a),
  accept: (...a: any[]) => h.accept(...a), submitMilestone: (...a: any[]) => h.submit(...a), cancel: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: h.acting }) }))

import WorkDetail from './WorkDetail.vue'

const replica = (status: string, over: Record<string, any> = {}) => ({ id: 'ctr_r1', replica: true, home_registry: 'https://eu.test', home_network: 'eu.test', status,
  client_did: CLIENT, provider_did: WORKER, currency: 'PTN', total_amount: '60', stale: false, released_milestones: [], ...over })
const item = (over: Record<string, any> = {}) => ({ key: 'ctr_r1', kind: 'contract', order_id: null, contract_id: 'ctr_r1', replica: true, origin: null, title: 'Work across', amount: '60',
  currency: 'PTN', state: { status: 'offered', phase: 'offered' }, deadline: null, created_at: null,
  parties: { payer: { did: CLIENT, name: 'Halden', firm: null, home: { here: false, name: 'EU' } }, provider: { did: WORKER, name: 'Worker', firm: null, home: { here: true, name: 'Partner' } } },
  my_role: 'provider', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' }, ...over })
const mountIt = (it = item()) => mount(WorkDetail, { props: { item: it as any }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the drawer of a contract held on another network', () => {
  beforeEach(() => { h.acting = { did: WORKER, name: 'Worker' }; h.get = vi.fn(async () => replica('offered')); h.accept = vi.fn(async () => ({ status: 'agreed' })); h.submit = vi.fn(async () => ({ status: 'submitted' })) })

  it('offers Accept on an offer, relays it as the acting provider and reads the contract again', async () => {
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'replica-door').exists(), 'the drawer drew no door for the provider').toBe(true)
    await tid(w, 'replica-accept').trigger('click'); await flushPromises()
    expect(h.accept).toHaveBeenCalledWith('ctr_r1', { expectedStatuses: [403] })
    expect(h.get).toHaveBeenCalledTimes(2)                                   // the read, and the read again after the act
    expect(tid(w, 'replica-result').exists()).toBe(true)
  })

  it('offers Deliver on accepted work, with the deliverable the provider names', async () => {
    h.get = vi.fn(async () => replica('agreed'))
    const w = mountIt(item({ state: { status: 'agreed', phase: 'agreed' } })); await flushPromises()
    await tid(w, 'replica-pr-url').setValue('https://example.test/work/1')
    await tid(w, 'replica-submit').trigger('click'); await flushPromises()
    expect(h.submit).toHaveBeenCalledWith('ctr_r1', 1, { pr_url: 'https://example.test/work/1' })
  })

  it('names the agent to act as when the signed-in agent is not the provider, and draws no buttons', async () => {
    h.acting = { did: 'did:theprotocol:partner.test:other', name: 'Other' }
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'replica-door').exists()).toBe(false)
    expect(tid(w, 'wdp-act-as-provider').text()).toContain('Worker')
  })

  it('draws no door for a contract this registry holds itself, nor for one the signed-in person is not the provider of', async () => {
    h.get = vi.fn(async () => ({ ...replica('offered'), replica: false, milestones: [], events: [] }))
    const home = mountIt(); await flushPromises()
    expect(tid(home, 'replica-door').exists()).toBe(false)
    h.get = vi.fn(async () => replica('offered'))
    const payer = mountIt(item({ my_role: 'payer' })); await flushPromises()
    expect(tid(payer, 'replica-door').exists()).toBe(false)
    expect(tid(payer, 'wdp-act-as-provider').exists()).toBe(false)
  })
})

describe('the parties of the drawer', () => {
  beforeEach(() => { h.acting = { did: WORKER, name: 'Worker' }; h.get = vi.fn(async () => replica('offered')) })
  it('word a provider of another network that this registry holds no name for as "an agent", beside its network, and a payer of this one as before', async () => {
    const it0 = item()
    ;(it0.parties.provider as any) = { did: WORKER, name: null, firm: null, home: { here: false, name: 'Partner', network: 'partner.example.net' } }
    ;(it0.parties.payer as any) = { did: CLIENT, name: null, firm: null, home: { here: true, name: 'EU' } }
    const w = mountIt(it0); await flushPromises()
    const dds = w.findAll('[data-testid="wdp-parties"] dd').map((d) => d.text())
    expect(dds[1]).toBe('an agentPartner (partner.example.net)')
    expect(dds[0]).toBe('an agent with no nameEU')
  })
})

