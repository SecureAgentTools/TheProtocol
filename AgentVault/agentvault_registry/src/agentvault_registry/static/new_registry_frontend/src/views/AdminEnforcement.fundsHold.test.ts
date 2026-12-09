import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0682 82-FH: the admin's funds hold block. A hold is placed only with a statement of reasons of 20 characters or more;
 * the registry answers each act with a challenge a person confirms (428 step_up_required), and the console then sends the
 * same act again with the approval and the SAME act id, so a resend never acts twice. A refused act says why in the
 * registry's own words ({error, message}, not `detail`). With the hold off on the registry the block says so and offers no
 * act; the list of holds in force says when its read failed instead of "none".
 */
const DID = 'did:theprotocol:eu.test:held-agent'
const adm = vi.hoisted(() => ({
  listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn(),
  listFundsHolds: vi.fn(), agentFundsHolds: vi.fn(), fundsHoldContext: vi.fn(), placeFundsHold: vi.fn(),
  renewFundsHold: vi.fn(), releaseFundsHold: vi.fn(), escalateFundsHold: vi.fn(),
}))
// a new id on each call, as the real one: a resend that drew a fresh id would send ...002 instead of the act's own ...001
const actIds = vi.hoisted(() => ({ n: 0 }))
vi.mock('@/services/api/enforcementAdmin', () => ({
  enforcementAdmin: adm, newFundsHoldActId: () => `fhui_testact${String(++actIds.n).padStart(15, '0')}`,
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: { did: 'did:theprotocol:eu.test:held-agent' } }) }))

import AdminEnforcement from './AdminEnforcement.vue'

const StepUpStub = {
  name: 'StepUpConfirm',
  props: ['show', 'challenge', 'busy', 'error', 'title', 'lead', 'deniedText', 'expiredText'],
  emits: ['update:show', 'approved', 'code', 'sign'],
  template: '<div data-testid="stepup-stub">{{ challenge && challenge.challengeId }}|{{ error }}</div>',
}
const opts = { global: { stubs: { Icon: true, ConfirmActionModal: true, ReadFailedNotice: { template: '<div data-testid="enf-holds-failed" />' }, StepUpConfirm: StepUpStub } } }
const challenge428 = (id: string, methods = ['totp', 'device']) => Object.assign(new Error('428'), {
  response: { status: 428, data: { error: 'step_up_required', message: 'confirm it', step_up: {
    challenge_id: id, challenge_hash: 'h', facts: { verb: 'Hold this agent\'s funds' }, expires_at: null, ttl_seconds: 120, methods } } },
})
const hold = { hold_id: 'fh_abc', agent_did: DID, purse_did: DID, held_on_purse: false, amount: null, whole_account: true,
  source: 'admin', mode: 'shadow', reason: 'r', claim_ref: null, also_suspended: false, placed_at: null,
  expires_at: '2026-12-12T10:00:00Z', renewed_at: null, released_at: null, release_reason: null, active: true, buy_orders_cancelled: [] }
const REASON = 'Payments to six new accounts within an hour, each just under the limit.'

beforeEach(() => {
  actIds.n = 0
  for (const f of Object.values(adm)) f.mockReset()
  adm.getPolicy.mockResolvedValue({})
  adm.getPolicyDefaults.mockResolvedValue({})
  adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
  adm.listPending.mockResolvedValue({ pending: [] })
  adm.agentStatus.mockResolvedValue({ agent_did: DID, status: 'active', enforcement_status: 'active', offense_count: 0 })
  adm.listFundsHolds.mockResolvedValue({ mode: 'shadow', presence: 'enforce', holds: [] })
  adm.agentFundsHolds.mockResolvedValue({ mode: 'shadow', presence: 'enforce', holds: [], agent_did: DID, purse_did: DID,
    held_on_purse: false, held: false })
})

describe('the funds hold block', () => {
  it('placing waits for a statement of reasons of 20 characters', async () => {
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-hold-mode"]').text()).toContain('Trial mode')
    const btn = w.find('[data-testid="enf-hold-place"]')
    expect(btn.attributes('disabled')).toBeDefined()
    await w.find('[data-testid="enf-hold-reason"]').setValue('too short')
    expect(btn.attributes('disabled')).toBeDefined()
    await w.find('[data-testid="enf-hold-reason"]').setValue(REASON)
    expect(btn.attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  it('a 428 opens the confirmation; the approval resends the same act with the same act id', async () => {
    adm.placeFundsHold.mockRejectedValueOnce(challenge428('ch_1')).mockResolvedValueOnce({ hold })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    await w.find('[data-testid="enf-hold-reason"]').setValue(REASON)
    await w.find('[data-testid="enf-hold-place"]').trigger('click')
    await flushPromises()
    expect(adm.placeFundsHold).toHaveBeenCalledTimes(1)
    expect(adm.placeFundsHold.mock.calls[0][0]).toBe(DID)
    expect(adm.placeFundsHold.mock.calls[0][1]).toMatchObject({ source: 'admin', reason: REASON, act_id: 'fhui_testact000000000000001' })
    expect(adm.placeFundsHold.mock.calls[0][1].challenge_id).toBeUndefined()
    const stub = w.findComponent(StepUpStub)
    expect(stub.exists()).toBe(true)
    expect(stub.text()).toContain('ch_1')
    stub.vm.$emit('approved', 'ch_1')
    await flushPromises()
    expect(adm.placeFundsHold).toHaveBeenCalledTimes(2)
    expect(adm.placeFundsHold.mock.calls[1][1]).toMatchObject({ act_id: 'fhui_testact000000000000001', challenge_id: 'ch_1', reason: REASON })
    expect(w.findComponent(StepUpStub).exists()).toBe(false)
    expect(adm.agentFundsHolds).toHaveBeenCalledTimes(2)   // the block reads the holds again after the act
    w.unmount()
  })

  it('a code is sent with the challenge it answers; a refused code says so beside the new challenge', async () => {
    adm.placeFundsHold.mockRejectedValueOnce(challenge428('ch_1')).mockRejectedValueOnce(challenge428('ch_2'))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    await w.find('[data-testid="enf-hold-reason"]').setValue(REASON)
    await w.find('[data-testid="enf-hold-place"]').trigger('click')
    await flushPromises()
    w.findComponent(StepUpStub).vm.$emit('code', '123456')
    await flushPromises()
    expect(adm.placeFundsHold.mock.calls[1][1]).toMatchObject({ totp_code: '123456', challenge_id: 'ch_1', act_id: 'fhui_testact000000000000001' })
    const stub = w.findComponent(StepUpStub)
    expect(stub.text()).toContain('ch_2')
    expect(stub.text()).toContain('That code was not accepted')
    w.unmount()
  })

  it('closing the confirmation changes nothing and says so', async () => {
    adm.placeFundsHold.mockRejectedValueOnce(challenge428('ch_1'))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    await w.find('[data-testid="enf-hold-reason"]').setValue(REASON)
    await w.find('[data-testid="enf-hold-place"]').trigger('click')
    await flushPromises()
    w.findComponent(StepUpStub).vm.$emit('update:show', false)
    await flushPromises()
    expect(w.findComponent(StepUpStub).exists()).toBe(false)
    expect(adm.placeFundsHold).toHaveBeenCalledTimes(1)
    expect(w.text()).toContain('Not confirmed, so nothing changed.')
    w.unmount()
  })

  it('a refused act shows the registry\'s message, not a bare status', async () => {
    adm.agentFundsHolds.mockResolvedValue({ mode: 'shadow', presence: 'enforce', holds: [hold], agent_did: DID, purse_did: DID,
      held_on_purse: false, held: true })
    adm.releaseFundsHold.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 409'), {
      response: { status: 409, data: { error: 'funds_hold_ended', message: 'hold fh_abc already ended (released)' } } }))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    expect(row.attributes('data-hold')).toBe('fh_abc')
    const end = row.findAll('button').find((b) => b.text() === 'End hold')!
    await end.trigger('click')
    await flushPromises()
    expect(adm.releaseFundsHold).toHaveBeenCalledWith(DID, 'fh_abc', 'released', { act_id: 'fhui_testact000000000000001' })
    expect(w.text()).toContain('hold fh_abc already ended (released)')
    w.unmount()
  })

  it('off on the registry: the block says so and offers no act', async () => {
    adm.agentFundsHolds.mockResolvedValue({ mode: 'off', presence: 'enforce', holds: [], agent_did: DID, purse_did: DID,
      held_on_purse: false, held: false })
    adm.listFundsHolds.mockResolvedValue({ mode: 'off', presence: 'enforce', holds: [] })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-hold-off"]').exists()).toBe(true)
    expect(w.find('[data-testid="enf-hold-place"]').exists()).toBe(false)
    expect(w.find('[data-testid="enf-holds-off"]').exists()).toBe(true)
    w.unmount()
  })

  it('the holds in force: a failed read is no "no hold is in force"', async () => {
    adm.listFundsHolds.mockRejectedValue(Object.assign(new Error('502'), { response: { status: 502 } }))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-holds-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="enf-holds-none"]').exists()).toBe(false)
    w.unmount()
  })
})
