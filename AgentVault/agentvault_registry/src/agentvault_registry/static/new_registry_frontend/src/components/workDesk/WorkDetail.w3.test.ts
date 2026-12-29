/**
 * V0677 77-W3 (design 6, part W3): release and reject a contract's milestone from the detail pane, as the acting client. Release asks first (it moves money);
 * reject asks why and says it opens a dispute. Each act is read back from the registry (the contract read again), and a refusal is the registry's sentence.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const CLIENT = 'did:theprotocol:eu.test:client'
const WORKER = 'did:theprotocol:asia.test:reach'
const h = vi.hoisted(() => ({ get: null as any, release: null as any, reject: null as any, acting: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { detail: vi.fn() } }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: (...a: any[]) => h.get(...a),
  releaseMilestone: (...a: any[]) => h.release(...a), rejectMilestone: (...a: any[]) => h.reject(...a) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: h.acting }) }))

import WorkDetail from './WorkDetail.vue'

const contract = (status = 'submitted', over: Record<string, any> = {}) => ({ id: 'ctr_1', status: 'in_progress', currency: 'ECU', total_amount: '60', client_did: CLIENT,
  provider_did: WORKER, origin_surface: 'direct', replica: false, events: [], milestones: [{ seq: 1, title: 'Final', amount: '60', status, due_at: null, delivery: 2 }], ...over })
const item = { key: 'ctr_1', kind: 'contract', order_id: null, contract_id: 'ctr_1', replica: false, origin: null, title: 'A direct contract', amount: '60', currency: 'ECU',
  state: { status: 'in_progress', phase: 'agreed' }, deadline: null, created_at: null,
  parties: { payer: { did: CLIENT, name: 'Halden', firm: null, home: { here: true, name: 'EU' } }, provider: { did: WORKER, name: 'Reach', firm: null, home: { here: false, name: 'ASIA' } } },
  my_role: 'payer', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' } }
const mountIt = () => mount(WorkDetail, { props: { item: item as any }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe("releasing and rejecting a milestone from the pane", () => {
  beforeEach(() => { h.acting = { did: CLIENT }; h.get = vi.fn(async () => contract()); h.release = vi.fn(); h.reject = vi.fn() })

  it('release asks first, then releases, and the pane reads the milestone back from the registry', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'wdp-release-1').trigger('click')
    expect(h.release).not.toHaveBeenCalled()                                  // it asks first: it moves money
    expect(tid(w, 'wdp-release-confirm-1').text()).toContain('60 ECU')
    h.release = vi.fn(async () => ({ ok: true }))
    h.get = vi.fn(async () => contract('released', { status: 'completed' }))
    await tid(w, 'wdp-release-send-1').trigger('click'); await flushPromises()
    expect(h.release).toHaveBeenCalledWith('ctr_1', 1, undefined, 2)      // the delivery that was shown
    expect(h.get).toHaveBeenCalledWith('ctr_1')                               // read back
    expect(w.find('[data-testid="wdp-milestone"]').attributes('data-status')).toBe('released')
    expect(tid(w, 'wdp-release-1').exists()).toBe(false)
  })

  it('reject asks why, says it opens a dispute, sends the reason and reads the contract back', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'wdp-reject-1').trigger('click')
    expect(tid(w, 'wdp-reject-note-1').text()).toContain('dispute')
    expect(tid(w, 'wdp-reject-send-1').attributes('disabled')).toBeDefined()
    await tid(w, 'wdp-reject-reason-1').setValue('the draft misses the payee')
    h.reject = vi.fn(async () => ({ ok: true }))
    h.get = vi.fn(async () => contract('rejected', { status: 'disputed' }))
    await tid(w, 'wdp-reject-send-1').trigger('click'); await flushPromises()
    expect(h.reject).toHaveBeenCalledWith('ctr_1', 1, 'the draft misses the payee', 2)
    expect(w.find('[data-testid="wdp-milestone"]').attributes('data-status')).toBe('rejected')
  })

  it("a refusal is the registry's sentence, and nothing changes on screen", async () => {
    h.release = vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status: 403, data: { detail: 'Only the client can release' } } }) })
    const w = mountIt(); await flushPromises()
    await tid(w, 'wdp-release-1').trigger('click')
    await tid(w, 'wdp-release-send-1').trigger('click'); await flushPromises()
    expect(tid(w, 'wdp-act-error-1').text()).toContain('Only the client can release')
    expect(w.find('[data-testid="wdp-milestone"]').attributes('data-status')).toBe('submitted')
  })

  it("prints the server's long decimal strings as the console prints money (V0677 77-W4, session-lead's review)", async () => {
    // the contract rail sends amounts as Decimal strings with every place: the pane prints them grouped, at most four places, never raw
    h.get = vi.fn(async () => contract('submitted', { total_amount: '1234.500000000000000000',
      milestones: [{ seq: 1, title: 'Final', amount: '1234.500000000000000000', status: 'submitted', due_at: null }] }))
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wdp-money').text()).toContain('1,234.5 ECU held in escrow')
    expect(w.find('[data-testid="wdp-milestone"]').text()).toContain('1,234.5 ECU')
    expect(w.text()).not.toContain('1234.500000000000000000')
    await tid(w, 'wdp-release-1').trigger('click')
    expect(tid(w, 'wdp-release-confirm-1').text()).toContain('Release 1,234.5 ECU to')
  })

  it('no door for an identity that may not act; the owner not acting as the client is told whom to act as', async () => {
    h.acting = { did: WORKER }
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'wdp-release-1').exists()).toBe(false)
    expect(tid(w, 'wdp-reject-1').exists()).toBe(false)
    expect(tid(w, 'wdp-act-as-1').text()).toContain('Halden')
  })
})

describe('a newer delivery than the one shown in the pane (90-HA)', () => {
  beforeEach(() => { h.acting = { did: CLIENT }; h.release = vi.fn(); h.reject = vi.fn() })

  it('a 409 reads the contract again, asks anew before a release, and keeps the sentence', async () => {
    const at = (delivery: number) => contract('submitted', { milestones: [{ seq: 1, title: 'Final', amount: '60', status: 'submitted', due_at: null, delivery }] })
    h.get = vi.fn().mockResolvedValueOnce(at(1)).mockResolvedValue(at(2))
    h.release = vi.fn(async () => { throw Object.assign(new Error('409'), { response: { status: 409, data: { detail: 'A newer delivery came at 10:00 UTC. Look at it first. It is delivery 2.' } } }) })
    const w = mountIt(); await flushPromises()
    await tid(w, 'wdp-release-1').trigger('click')
    await tid(w, 'wdp-release-send-1').trigger('click'); await flushPromises()
    expect(h.get).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('A newer delivery came at 10:00 UTC.')
    expect(tid(w, 'wdp-release-send-1').exists(), 'the open confirm would pay the new delivery unseen').toBe(false)
  })
})
