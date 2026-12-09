import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-FF: the admin's funds hold block says what a hold stops as the registry now reads it.
 * - What a hold stops follows the mode it was placed in: switched off, or in trial, a hold placed in enforce still stops
 *   what it holds until a person ends it, and the block says so.
 * - A hold in force here that the TEG no longer has is said on its row (and in the list of holds in force), and the only
 *   act offered is ending it.
 * - The slash an escalation names is sent as it is typed: a settlement's id may hold spaces.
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
  expires_at: '2026-12-12T10:00:00Z', renewed_at: null, released_at: null, release_reason: null, active: true,
  buy_orders_cancelled: [], teg_released_at: null, teg_gone: false, teg_gone_at: null }
const gone = { ...hold, teg_gone: true, teg_gone_at: '2026-12-07T08:00:00Z' }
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

const text = (w: ReturnType<typeof mount>, id: string) => w.find(`[data-testid="${id}"]`).text().replace(/\s+/g, ' ')

describe('the funds hold block says what a hold stops', () => {
  it('switched off with a hold placed in enforce: it still stops what it holds until it is ended', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('off', [hold]))
    adm.listFundsHolds.mockResolvedValue({ mode: 'off', presence: 'enforce', holds: [hold] })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(text(w, 'enf-hold-off')).toContain('nothing new can be held')
    expect(text(w, 'enf-hold-off')).toContain('one placed in enforce still stops what it holds')
    expect(text(w, 'enf-hold-off')).not.toContain('stays at the ledger')
    expect(text(w, 'enf-holds-off')).toContain('a hold still in force binds until it is ended')
    w.unmount()
  })

  it('in trial mode with a hold placed in enforce: that hold still stops what it holds', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('shadow', [hold]))
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    expect(text(w, 'enf-hold-mode')).toContain('A hold placed in enforce still stops what it holds until it is ended')
    expect(text(w, 'enf-hold-mode')).not.toContain('nothing is stopped yet')
    w.unmount()
  })

  it('a hold the TEG no longer has: its row and the list say so, and it can only be ended', async () => {
    adm.agentFundsHolds.mockResolvedValue(holdsAnswer('enforce', [gone]))
    adm.listFundsHolds.mockResolvedValue({ mode: 'enforce', presence: 'enforce', holds: [gone] })
    adm.releaseFundsHold.mockResolvedValueOnce({ hold: { ...gone, release_reason: 'released' }, teg_released: true })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    expect(row.find('[data-testid="enf-hold-teg-gone"]').text().replace(/\s+/g, ' '))
      .toContain('The TEG no longer has this hold (found 2026-12-07 08:00Z)')
    expect(row.findAll('button').map((b) => b.text())).toEqual(['End hold'])
    expect(row.find('[data-testid="enf-hold-escalate"]').exists()).toBe(false)
    expect(row.find('[data-testid="enf-hold-escalate-slash"]').exists()).toBe(false)
    expect(text(w, 'enf-holds-teg-gone')).toContain('its payouts and slashes here keep waiting')
    await row.findAll('button').find((b) => b.text() === 'End hold')!.trigger('click')
    await flushPromises()
    expect(adm.releaseFundsHold).toHaveBeenCalledWith(DID, 'fh_abc', 'released', { act_id: 'fhui_testact000000000000001' })
    w.unmount()
  })

  it('control: a hold the TEG still has offers renewal and escalation, and no such line', async () => {
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    expect(row.find('[data-testid="enf-hold-teg-gone"]').exists()).toBe(false)
    expect(row.findAll('button').map((b) => b.text())).toEqual(['Renew', 'End hold', 'Escalate'])
    w.unmount()
  })

  it('the slash an escalation names is sent as it is typed, spaces and all', async () => {
    const ref = 'settlement-approve-peer  set 1 '
    adm.escalateFundsHold.mockResolvedValueOnce({ hold, escalation: { escalation_id: 'fhe_1', max_amount: '30',
      slash_ref: 'h-0123', slash: ref } })
    const w = mount(AdminEnforcement, opts)
    await flushPromises()
    const row = w.find('[data-testid="enf-hold-row"]')
    await row.find('input[placeholder="max"]').setValue('30')
    await row.find('[data-testid="enf-hold-escalate-slash"]').setValue(ref)
    const btn = row.find('[data-testid="enf-hold-escalate"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    await flushPromises()
    expect(adm.escalateFundsHold).toHaveBeenCalledWith(DID, 'fh_abc', '30', ref, { act_id: 'fhui_testact000000000000001' })
    w.unmount()
  })
})
