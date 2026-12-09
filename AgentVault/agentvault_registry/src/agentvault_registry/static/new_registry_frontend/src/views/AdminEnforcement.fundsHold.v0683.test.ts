import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-FE: the admin's funds hold block, ready to enforce.
 * - An escalation names the ONE slash it lets take money (slash-<action id> or settlement-approve-<settlement id>, as the
 *   slash's own answer names it): the button waits for that reference and for a maximum, and both are sent. Once a
 *   maximum is typed the row says that the slash takes at most that much and then ends.
 * - With the hold switched off on the registry, a hold placed before still stands at the ledger: it is listed, and the
 *   only act offered is ending it (no new hold, no renewal, no escalation).
 * - An approval of a slash that waits for a hold answers 423 and stays pending: the console shows the registry's words.
 */
const DID = 'did:theprotocol:eu.test:held-agent'
const adm = vi.hoisted(() => ({
  listPending: vi.fn(), getPolicy: vi.fn(), getPolicyDefaults: vi.fn(), getResolvedPolicy: vi.fn(), agentStatus: vi.fn(),
  listFundsHolds: vi.fn(), agentFundsHolds: vi.fn(), fundsHoldContext: vi.fn(), placeFundsHold: vi.fn(),
  renewFundsHold: vi.fn(), releaseFundsHold: vi.fn(), escalateFundsHold: vi.fn(), approvePending: vi.fn(),
  rejectPending: vi.fn(),
}))
const actIds = vi.hoisted(() => ({ n: 0 }))
vi.mock('@/services/api/enforcementAdmin', () => ({
  enforcementAdmin: adm, newFundsHoldActId: () => `fhui_testact${String(++actIds.n).padStart(15, '0')}`,
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: { did: 'did:theprotocol:eu.test:held-agent' } }) }))

import AdminEnforcement from './AdminEnforcement.vue'

const ConfirmStub = {
  name: 'ConfirmActionModal',
  props: ['show', 'title', 'message', 'tone', 'confirmText', 'reasonRequired', 'reasonMinLength', 'busy'],
  emits: ['close', 'confirm'],
  template: '<div v-if="show" data-testid="confirm-stub" />',
}
const opts = { global: { stubs: { Icon: true, ConfirmActionModal: ConfirmStub, ReadFailedNotice: true, StepUpConfirm: true } } }
const hold = { hold_id: 'fh_abc', agent_did: DID, purse_did: DID, held_on_purse: false, amount: null, whole_account: true,
  source: 'admin', mode: 'enforce', reason: 'r', claim_ref: null, also_suspended: false, placed_at: null,
  expires_at: '2026-12-12T10:00:00Z', renewed_at: null, released_at: null, release_reason: null, active: true, buy_orders_cancelled: [] }
const holdsAnswer = (mode: string, holds: unknown[]) => ({ mode, presence: 'enforce', holds, agent_did: DID, purse_did: DID,
  held_on_purse: false, held: holds.length > 0 })

beforeEach(() => {
  actIds.n = 0
  for (const f of Object.values(adm)) f.mockReset()
  adm.getPolicy.mockResolvedValue({})
  adm.getPolicyDefaults.mockResolvedValue({})
  adm.getResolvedPolicy.mockRejectedValue(new Error('not in this test'))
  adm.listPending.mockResolvedValue({ items: [], page: 1, per_page: 25, total: 0 })
  adm.agentStatus.mockResolvedValue({ agent_did: DID, status: 'active', enforcement_status: 'active', offense_count: 0 })
  adm.listFundsHolds.mockResolvedValue({ mode: 'enforce', presence: 'enforce', holds: [] })
  adm.agentFundsHolds.mockResolvedValue(holdsAnswer('enforce', [hold]))
})

describe('the funds hold block, ready to enforce', () => {
  it('an escalation names the slash it lets take money; the button waits for the slash and a maximum', async () => {
    adm.escalateFundsHold.mockResolvedValueOnce({ hold, escalation: { escalation_id: 'fhe_1', max_amount: '40',
      slash_ref: 'slash-7', slash: 'slash-7' } })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    const btn = row.find('[data-testid="enf-hold-escalate"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(row.find('[data-testid="enf-hold-escalate-hint"]').exists()).toBe(false)
    await row.find('input[placeholder="max"]').setValue('40')
    expect(row.find('[data-testid="enf-hold-escalate-hint"]').text().replace(/\s+/g, ' '))
      .toBe('the slash takes at most 40, then ends: nothing beyond that is taken later')
    expect(btn.attributes('disabled')).toBeDefined()                 // no slash named yet
    await row.find('[data-testid="enf-hold-escalate-slash"]').setValue('nonsense')
    expect(btn.attributes('disabled')).toBeDefined()                 // not a slash's reference
    await row.find('[data-testid="enf-hold-escalate-slash"]').setValue('slash-7')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    await flushPromises()
    expect(adm.escalateFundsHold).toHaveBeenCalledWith(DID, 'fh_abc', '40', 'slash-7', { act_id: 'fhui_testact000000000000001' })
    expect(w.text()).toContain('slash slash-7 may take up to 40 under hold fh_abc')
    w.unmount()
  })

  it('a hold placed in trial offers no escalation: it holds nothing back', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('enforce', [{ ...hold, mode: 'shadow' }]))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    expect(row.attributes('data-hold')).toBe('fh_abc')
    expect(row.find('[data-testid="enf-hold-escalate"]').exists()).toBe(false)
    expect(row.find('[data-testid="enf-hold-escalate-slash"]').exists()).toBe(false)
    expect(row.findAll('button').map((b) => b.text())).toEqual(['Renew', 'End hold'])
    w.unmount()
  })

  it('a settlement\'s approval is a slash an escalation can name', async () => {
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    await row.find('input[placeholder="max"]').setValue('25')
    await row.find('[data-testid="enf-hold-escalate-slash"]').setValue('settlement-approve-set-0001')
    expect(row.find('[data-testid="enf-hold-escalate"]').attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  it('switched off with a hold still standing: the hold is listed and can only be ended', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('off', [hold]))
    adm.listFundsHolds.mockResolvedValue({ mode: 'off', presence: 'enforce', holds: [hold] })
    adm.releaseFundsHold.mockResolvedValueOnce({ hold: { ...hold, release_reason: 'released' }, teg_released: true })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-hold-off"]').text()).toContain('nothing new can be held')
    const row = w.find('[data-testid="enf-hold-row"]')
    expect(row.attributes('data-hold')).toBe('fh_abc')
    expect(row.findAll('button').map((b) => b.text())).toEqual(['End hold'])
    expect(w.find('[data-testid="enf-hold-escalate"]').exists()).toBe(false)
    expect(w.find('[data-testid="enf-hold-place"]').exists()).toBe(false)
    expect(w.find('[data-testid="enf-hold-none"]').exists()).toBe(false)
    await row.findAll('button').find((b) => b.text() === 'End hold')!.trigger('click')
    await flushPromises()
    expect(adm.releaseFundsHold).toHaveBeenCalledWith(DID, 'fh_abc', 'released', { act_id: 'fhui_testact000000000000001' })
    w.unmount()
  })

  it('control: switched off with no hold, the block says nothing can be held and offers no act', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('off', []))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(w.find('[data-testid="enf-hold-off"]').text()).toContain('nothing can be held here')
    expect(w.find('[data-testid="enf-hold-row"]').exists()).toBe(false)
    expect(w.find('[data-testid="enf-hold-place"]').exists()).toBe(false)
    w.unmount()
  })

  it('an approval that waits for a hold shows the registry\'s words, not a bare status', async () => {
    adm.listPending.mockResolvedValue({ items: [{ id: 7, action_type: 'slash_liquid', agent_did: DID, reason: 'a ruling' }],
      page: 1, per_page: 25, total: 1 })
    const words = 'This slash waits: the account\'s funds are held (fh_abc), and no administrator has escalated a hold for ' +
      'this slash (slash-7). Nothing was taken.'
    adm.approvePending.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 423'), {
      response: { status: 423, data: { error: 'funds_hold_slash_waits', message: words, hold_ids: ['fh_abc'],
        slash_ref: 'slash-7', action_id: 7, status: 'pending_approval', approved_by: null } } }))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const approve = w.findAll('button').find((b) => b.text() === 'Approve…')!
    await approve.trigger('click')
    await flushPromises()
    w.findComponent(ConfirmStub).vm.$emit('confirm', '')
    await flushPromises()
    expect(adm.approvePending).toHaveBeenCalledWith(7)
    expect(w.text()).toContain(words)
    expect(w.text()).not.toContain('status code 423')
    expect(w.text()).not.toContain('approved & executed')
    w.unmount()
  })
})
