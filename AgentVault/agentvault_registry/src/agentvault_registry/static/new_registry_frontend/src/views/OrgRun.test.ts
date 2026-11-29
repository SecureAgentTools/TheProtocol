/**
 * V0677 77-WF4 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): an organization's run, its own page. Steps by state, needs attention
 * first with the registry's sentence; what each waits on; held and paid; each step's agreed test. Post again and skip are the commissioner's: anyone
 * else is told who takes them. Skip asks first; each act is read back; a refusal is the registry's sentence.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ get: null as any, again: null as any, skip: null as any, acting: null as any }))
vi.mock('vue-router', async (orig) => ({ ...(await orig() as any), useRoute: () => ({ params: { wid: 'wf_1' } }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: h.acting }) }))
vi.mock('@/services/api/workflows', async (orig) => ({ ...(await orig() as any), workflowsApi: {
  get: (...a: any[]) => h.get(...a), postAgain: (...a: any[]) => h.again(...a), skip: (...a: any[]) => h.skip(...a) } }))

import OrgRun from './OrgRun.vue'

const COMM = 'did:theprotocol:eu.test:commissioner'
const step = (key: string, over: Record<string, any> = {}) => ({ key, position: 0, role: `worker ${key}`, budget: '10', ruleset: {}, order_id: null,
  order_status: null, receipt: null, needs_attention: false, waits_on: [], acts: [], skipped: null, parked: null, no_pass: null, test: null, ...over })
const view = (over: Record<string, any> = {}) => ({ id: 'wf_1', owner_did: COMM, title: 'The wave', status: 'running', ruleset: {}, ruleset_hash: 'h',
  total_budget: '100', currency: 'ECU', escrow_note: '', chain: [], chain_ok: true,
  organization: { id: 'org_1', commissioner_did: COMM, started_at: null, room_id: 'room-1' },
  steps: [step('s1', { order_id: 'gwo_1', order_status: 'settled', receipt: 'r', test: { agreement: { kind: 'schema' }, agreed: true, state: 'passed', note: null } }),
          step('s2', { order_id: 'gwo_2', order_status: 'submitted', budget: '20' }),
          step('s3', { waits_on: ['s2'], test: { agreement: { kind: 'ci' }, agreed: null, state: null, note: null } }),
          step('s4', { parked: { sentence: "the organization's budget is 12 a day" }, needs_attention: true, acts: ['post_again', 'skip'] }),
          step('s5', { order_id: 'gwo_5', order_status: 'cancelled', needs_attention: true, acts: ['post_again', 'skip'],
                       test: { agreement: { kind: 'schema' }, agreed: false, state: null, note: 'not agreed: agreed tests are off' } })],
  ...over })
const mountIt = () => mount(OrgRun, { global: { stubs: { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe("an organization's run", () => {
  beforeEach(() => { h.acting = { did: COMM }; h.get = vi.fn(async () => view()); h.again = vi.fn(); h.skip = vi.fn() })

  it('shows its steps by state, needs attention first with the registry\'s sentence, and what each waits on', async () => {
    const w = mountIt(); await flushPromises()
    expect(h.get).toHaveBeenCalledWith('wf_1')
    expect(w.findAll('[data-testid^="orun-group-"]').map((g) => g.attributes('data-state'))).toEqual(['attention', 'open', 'waiting', 'done'])
    expect(tid(w, 'orun-parked-s4').text()).toBe("the organization's budget is 12 a day")
    expect(tid(w, 'orun-step-s5').text()).toContain('Its order is cancelled')
    expect(tid(w, 'orun-waits-s3').text()).toBe('waits on s2')
    expect(tid(w, 'orun-order-s2').attributes('data-to')).toContain('"name":"guild-order"')
    expect(tid(w, 'orun-back').attributes('data-to')).toContain('"tab":"runs"')
  })

  it('says what it holds and has paid, and each step\'s agreed test', async () => {
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'orun-money').text()).toContain('Budget 100 ECU · held 20 · paid 10')
    expect(tid(w, 'orun-test-s1').text()).toBe('agreed test: schema')
    expect(tid(w, 'orun-test-s3').text()).toContain('on its order when it posts')
    expect(tid(w, 'orun-test-s5').text()).toBe('not agreed: agreed tests are off')
    expect(tid(w, 'orun-test-s5').attributes('data-agreed')).toBe('false')
  })

  it('the commissioner posts a step again, read back from the registry', async () => {
    const w = mountIt(); await flushPromises()
    h.again = vi.fn(async () => ({}))
    h.get = vi.fn(async () => view({ steps: [step('s4', { order_id: 'gwo_4', order_status: 'open' })] }))
    await tid(w, 'orun-again-s4').trigger('click'); await flushPromises()
    expect(h.again).toHaveBeenCalledWith('wf_1', 's4')
    expect(h.get).toHaveBeenCalledWith('wf_1')                                    // the read-back
    expect(tid(w, 'orun-group-open').text()).toContain('worker s4')
  })

  it('skip asks first, then skips; a refusal is the registry\'s sentence and nothing changes', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'orun-skip-s5').trigger('click')
    expect(h.skip).not.toHaveBeenCalled()
    expect(tid(w, 'orun-skip-ask-s5').text()).toContain('cannot be taken back')
    h.skip = vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status: 409, data: { detail: 'A parked step that keeps an order id is never skipped' } } }) })
    await tid(w, 'orun-skip-send-s5').trigger('click'); await flushPromises()
    expect(h.skip).toHaveBeenCalledWith('wf_1', 's5')
    expect(tid(w, 'orun-act-error-s5').text()).toContain('never skipped')
    expect(tid(w, 'orun-group-attention').text()).toContain('worker s5')
  })

  it('anyone but the commissioner is offered no act and told who takes it', async () => {
    h.acting = { did: 'did:theprotocol:eu.test:colleague' }
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'orun-again-s4').exists()).toBe(false)
    expect(tid(w, 'orun-skip-s4').exists()).toBe(false)
    expect(tid(w, 'orun-acts-by-s4').text()).toContain("The run's commissioner")
  })

  it("a read the registry refused is its sentence, never an empty run", async () => {
    h.get = vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status: 403, data: { detail: "only the organization's own agents commission for it" } } }) })
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'orun-error').text()).toContain("only the organization's own agents commission for it")
    expect(w.findAll('[data-testid^="orun-group-"]')).toHaveLength(0)
  })
})
