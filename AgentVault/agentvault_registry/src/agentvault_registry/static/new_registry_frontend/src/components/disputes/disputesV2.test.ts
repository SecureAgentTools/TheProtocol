/**
 * V0657 (a), disputes v2: the ruling screen.
 *  - RulingPanel: the three rulings (the console offered two, item 6), the ruler's reason (item 5), a Guild order's
 *    split, and what the ruling does BEFORE the click, read from the server's preview (item 7): who gets what, each
 *    reputation change, the enforcement step; confirm only with a ruling, a reason and a preview that answered.
 *  - DisputeEvidence: the order as evidence (item 8): linked, "nothing was handed in" when nothing was, the deadline.
 *  - CorrectionPanel: the correction rail, its preview, why required.
 *  - RulerQueue: one queue, and a record for a disputed order that has none (item 3). V0686 86-DS: a contract's release that is
 *    held is ended from its row (HeldReleaseForm). V0687 87-SP: and so is a Guild order's payout that is held, and (87-TG)
 *    delivered work of another network's agent that its parties can not decide any more.
 * RED on origin/v0656/cut: none of these components exist.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({
  previewRuling: vi.fn(), previewCorrection: vi.fn(), correctRuling: vi.fn(), rulerQueue: vi.fn(), fileQueueRecord: vi.fn(), endHeldRelease: vi.fn(),
  endHeldPayout: vi.fn(), endTreatyWork: vi.fn(),
  updateRuling: vi.fn(),
}))
vi.mock('@/services/api/disputes', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  disputesApi: { previewRuling: h.previewRuling, previewCorrection: h.previewCorrection, correctRuling: h.correctRuling,
    rulerQueue: h.rulerQueue, fileQueueRecord: h.fileQueueRecord, endHeldRelease: h.endHeldRelease, endHeldPayout: h.endHeldPayout,
    endTreatyWork: h.endTreatyWork },
}))
vi.mock('@/stores/disputes', () => ({ useDisputesStore: () => ({ updateRuling: h.updateRuling }) }))

import RulingPanel from './RulingPanel.vue'
import DisputePaymentEvidence from './DisputePaymentEvidence.vue'
import DisputeEvidence from './DisputeEvidence.vue'
import CorrectionPanel from './CorrectionPanel.vue'
import RulerQueue from './RulerQueue.vue'
import { HELD_CONTRACT, HELD_WORK, PAYING_REFUSED, RULED_WORK, SPLIT_PREVIEW } from '@/services/guild/otherNetwork.fixture'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:8db7b75e-6d87-4a1e-b530-42effe5787ab'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:0fc15206-ca13-4257-884f-656866dd1bb1'
const dispute = (over: Record<string, any> = {}) => ({
  id: '12', status: 'open', claimant_did: POSTER, respondent_did: WORKER, claimant_name: 'session-lead',
  respondent_name: 'session-tester', reason: 'x', description: 'x', evidence: [], created_at: 'now', updated_at: 'now',
  guild_order_id: 'gwo_x', ...over,
}) as any
const guildPreview = {
  dispute_id: 12, ruling: 'IN_FAVOR_OF_COMPLAINANT', ruling_words: 'in favour of the complainant',
  money: { kind: 'guild_split', moves: true, escrow: '25', worker_gets: '0', poster_gets: '25', currency: 'ECU', handed_in: false,
    stake: { amount: '5', goes_to: 'the poster (slashed)' } },
  reputation: [{ did: WORKER, name: 'session-tester', change: -10, why: 'missed the deadline (the ruling)' }],
  enforcement: { agent_did: WORKER, agent_name: 'session-tester', offense_count_before: 0, escalation_level: 1, action: 'warn' },
}
const stubs = { RouterLink: { template: '<a :data-to="JSON.stringify(to)"><slot /></a>', props: ['to'] } }

describe('RulingPanel', () => {
  beforeEach(() => { setActivePinia(createPinia()); Object.values(h).forEach((f) => f.mockReset()) })

  it('offers the three rulings, by the parties\' names', () => {
    const w = mount(RulingPanel, { props: { dispute: dispute() } })
    const choices = w.findAll('[data-ruling]')
    expect(choices.map((c) => c.attributes('data-ruling'))).toEqual(['IN_FAVOR_OF_COMPLAINANT', 'IN_FAVOR_OF_DEFENDANT', 'DISMISSED'])
    expect(choices[0].text()).toContain('session-lead')
    expect(choices[1].text()).toContain('session-tester')
  })

  it('shows what the ruling does before the click, and confirms only with a reason', async () => {
    h.previewRuling.mockResolvedValue(guildPreview)
    h.updateRuling.mockResolvedValue({ dispute: dispute({ status: 'resolved' }) })
    const w = mount(RulingPanel, { props: { dispute: dispute() } })
    await w.find('[data-ruling="IN_FAVOR_OF_COMPLAINANT"] input').setValue(true)
    await flushPromises()
    expect(h.previewRuling).toHaveBeenCalledWith('12', 'IN_FAVOR_OF_COMPLAINANT', null)
    expect(w.find('[data-testid="ruling-money"]').text()).toContain('the poster gets 25')
    expect(w.find('[data-testid="ruling-money"]').text()).toContain('Nothing was handed in')
    expect(w.find('[data-testid="ruling-reputation"]').text()).toContain('session-tester: -10')
    expect(w.find('[data-testid="ruling-enforcement"]').text()).toContain('level 1, warn')
    const confirm = w.find('[data-testid="ruling-confirm"]')
    expect(confirm.attributes('disabled'), 'no reason yet').toBeDefined()
    await w.find('[data-testid="ruling-note"]').setValue('The deadline passed with nothing handed in.')
    expect(confirm.attributes('disabled')).toBeUndefined()
    await confirm.trigger('click')
    await flushPromises()
    expect(h.updateRuling).toHaveBeenCalledWith('12', 'IN_FAVOR_OF_COMPLAINANT', 'The deadline passed with nothing handed in.', null)
    expect(w.emitted('done')).toBeTruthy()
  })

  it('the ruler\'s split goes to the preview and to the ruling', async () => {
    h.previewRuling.mockResolvedValue(guildPreview)
    h.updateRuling.mockResolvedValue({})
    const w = mount(RulingPanel, { props: { dispute: dispute() } })
    await w.find('[data-ruling="DISMISSED"] input').setValue(true)
    await w.find('[data-testid="ruling-split-on"]').setValue(true)
    await w.find('[data-testid="ruling-split"]').setValue('40')
    await flushPromises()
    expect(h.previewRuling).toHaveBeenLastCalledWith('12', 'DISMISSED', 0.4)
    await w.find('[data-testid="ruling-note"]').setValue('Half the work was done.')
    await w.find('[data-testid="ruling-confirm"]').trigger('click')
    await flushPromises()
    expect(h.updateRuling).toHaveBeenCalledWith('12', 'DISMISSED', 'Half the work was done.', 0.4)
  })

  it.each([['there', true], [null, false]])('says when the worker\'s share goes to another registry (%s; V0687 87-SP)', async (home, away) => {
    h.previewRuling.mockResolvedValue({ ...guildPreview, money: { ...guildPreview.money, worker_gets: '25', poster_gets: '0', worker_home: home } })
    const w = mount(RulingPanel, { props: { dispute: dispute() } })
    await w.find('[data-ruling="IN_FAVOR_OF_DEFENDANT"] input').setValue(true)
    await flushPromises()
    expect(w.find('[data-testid="ruling-money"]').text()).toContain('the worker gets 25')
    expect(w.text().includes('The worker is on another registry, there:')).toBe(away)
  })

  it('says when the worker\'s part goes to another network, in place of another registry (V0687 87-TG)', async () => {
    h.previewRuling.mockResolvedValue(SPLIT_PREVIEW)
    const w = mount(RulingPanel, { props: { dispute: dispute() } })
    await w.find('[data-ruling="DISMISSED"] input').setValue(true)
    await flushPromises()
    const money = w.find('[data-testid="ruling-money"]').text()
    expect(money).toContain('the worker gets 6 ECU, the poster gets 4 ECU')
    expect(money).toContain('The worker is on another network (partner.example.net): its part is paid there in that network\'s unit, at the rate on the day of the payment, less the exchange fee.')
    expect(money).not.toContain('another registry')
  })

  it('a dispute about no order offers no split, and a preview that failed rules nothing', async () => {
    h.previewRuling.mockRejectedValue({ response: { data: { detail: 'Dispute 12 is already ruled' } } })
    const w = mount(RulingPanel, { props: { dispute: dispute({ guild_order_id: null }) } })
    expect(w.find('[data-testid="ruling-split-on"]').exists()).toBe(false)
    await w.find('[data-ruling="IN_FAVOR_OF_DEFENDANT"] input').setValue(true)
    await w.find('[data-testid="ruling-note"]').setValue('Reason enough.')
    await flushPromises()
    expect(w.find('[data-testid="ruling-preview"]').attributes('data-state')).toBe('failed')
    expect(w.find('[data-testid="ruling-confirm"]').attributes('disabled')).toBeDefined()
  })
})

describe('DisputeEvidence', () => {
  it('links the order and says nothing was handed in', () => {
    const w = mount(DisputeEvidence, { global: { stubs }, props: { dispute: dispute({ guild_order: {
      id: 'gwo_x', title: 'Fix the board', status: 'disputed', bounty: '25', currency: 'ECU', escrow_held: '25',
      deadline: '2026-11-05T17:00:00Z', handed_in: false, spec: 'Make it pass.', events: [{ seq: 1, event_type: 'posted' }] } }) } })
    expect(w.find('[data-testid="dispute-order-link"]').attributes('data-to')).toContain('"order":"gwo_x"')
    expect(w.find('[data-testid="dispute-handin"]').text()).toBe('Nothing was handed in.')
    expect(w.text()).toContain('Make it pass.')
  })

  it('a contract dispute has its link (contract_ref)', () => {
    const w = mount(DisputeEvidence, { global: { stubs }, props: { dispute: dispute({ guild_order_id: null, contract_ref: 'ctr_abc' }) } })
    expect(w.find('[data-testid="dispute-contract-link"]').attributes('data-to')).toContain('ctr_abc')
  })
})

describe('RulingPanel on a contract (V0686 86-DS)', () => {
  beforeEach(() => { setActivePinia(createPinia()); Object.values(h).forEach((f) => f.mockReset()) })

  it.each([
    [{ why: 'The release of milestone 1 of contract ctr_1 is held for an administrator.' }, 'is held for an administrator'],
    [{}, 'The contract is not disputed any more'],
  ])('says why a ruling moves no money', async (more, said) => {
    h.previewRuling.mockResolvedValue({ ...guildPreview, money: { kind: 'contract_split', moves: false, ...more } })
    const w = mount(RulingPanel, { props: { dispute: dispute({ guild_order_id: null }) } })
    await w.find('[data-ruling="DISMISSED"] input').setValue(true)
    await flushPromises()
    expect(w.text()).toContain(said)
  })

  it.each([['there', true], [null, false]])('says when the share goes to another registry (%s)', async (home, away) => {
    h.previewRuling.mockResolvedValue({ ...guildPreview, money: { kind: 'contract_split', moves: true, provider_pct: 100, remainder: '100',
      provider_gets: '100', client_gets: '0', provider_home: home } })
    const w = mount(RulingPanel, { props: { dispute: dispute({ guild_order_id: null }) } })
    await w.find('[data-ruling="DISMISSED"] input').setValue(true)
    await flushPromises()
    expect(w.text()).toContain('the provider gets 100')
    expect(w.text().includes('The provider is on another registry, there:')).toBe(away)
  })
})

describe('CorrectionPanel', () => {
  beforeEach(() => { setActivePinia(createPinia()); Object.values(h).forEach((f) => f.mockReset()) })

  it('offers the other rulings, previews the correction and needs a reason', async () => {
    h.previewCorrection.mockResolvedValue({ from_ruling: 'IN_FAVOR_OF_COMPLAINANT', to_ruling: 'IN_FAVOR_OF_DEFENDANT',
      reverse_reputation: [{ did: WORKER, change: -10 }], reverse_enforcement: [{ action_id: 'ea_1', agent_did: WORKER, action: 'warn' }],
      apply_reputation: [{ did: WORKER, change: 2, why: 'the ruling went its way' }], money: 'none' })
    h.correctRuling.mockResolvedValue({ ok: true })
    const d = dispute({ status: 'resolved', ruling: 'IN_FAVOR_OF_COMPLAINANT', parties: {
      complainant: { did: POSTER, name: 'session-lead' }, defendant: { did: WORKER, name: 'session-tester' } } })
    const w = mount(CorrectionPanel, { props: { dispute: d } })
    expect(w.findAll('[data-ruling]').map((c) => c.attributes('data-ruling'))).toEqual(['IN_FAVOR_OF_DEFENDANT', 'DISMISSED'])
    await w.find('[data-ruling="IN_FAVOR_OF_DEFENDANT"] input').setValue(true)
    await flushPromises()
    const text = w.find('[data-testid="correction-preview"]').text()
    expect(text).toContain('session-tester: +10 reputation given back')
    expect(text).toContain('the warn is reversed')
    expect(text).toContain('moves no money')
    const confirm = w.find('[data-testid="correction-confirm"]')
    await w.find('[data-testid="correction-note"]').setValue('too short')
    expect(confirm.attributes('disabled')).toBeDefined()
    await w.find('[data-testid="correction-note"]').setValue('It delivered and was paid.')
    await confirm.trigger('click')
    await flushPromises()
    expect(h.correctRuling).toHaveBeenCalledWith('12', 'IN_FAVOR_OF_DEFENDANT', 'It delivered and was paid.')
  })
})

describe('RulerQueue', () => {
  beforeEach(() => { setActivePinia(createPinia()); Object.values(h).forEach((f) => f.mockReset()) })

  it('lists every kind, and gives an order without a record its record', async () => {
    h.rulerQueue.mockResolvedValue({ items: [
      { kind: 'dispute', id: 1, dispute_id: 1, title: 'Fix the board', reason_text: 'The worker handed nothing in by the deadline',
        complainant_did: POSTER, complainant_name: 'session-lead', defendant_did: WORKER, defendant_name: 'session-tester',
        at_stake: { amount: '25', currency: 'ECU', what: 'the order\'s escrow' } },
      { kind: 'guild', id: 'gwo_orphan', dispute_id: null, title: 'Lost record', reason_text: 'No open dispute record' },
    ] })
    h.fileQueueRecord.mockResolvedValue({ dispute_id: 31 })
    const w = mount(RulerQueue)
    await flushPromises()
    const rows = w.findAll('[data-testid="ruler-queue-row"]')
    expect(rows.map((r) => r.attributes('data-kind'))).toEqual(['dispute', 'guild'])
    expect(rows[0].text()).toContain('session-tester')
    await w.find('[data-testid="ruler-queue-open"]').trigger('click')
    expect(w.emitted('open')![0]).toEqual([1])
    await w.find('[data-testid="ruler-queue-file"]').trigger('click')
    await flushPromises()
    expect(h.fileQueueRecord).toHaveBeenCalledWith('guild', 'gwo_orphan')
    expect(w.emitted('open')![1]).toEqual([31])
  })

  // V0686 86-DS: the payouts of contracts that are held or late
  const held = (over: Record<string, any> = {}) => ({ kind: 'held', id: 'ctr_1:m2', dispute_id: null, contract_ref: 'ctr_1', seq: 2, title: 'Port survey',
    reason_text: 'The release to another registry stopped, and its units may have reached the provider', endings: ['paid', 'not_paid'],
    complainant_did: POSTER, defendant_did: WORKER, at_stake: { amount: '40', currency: 'ECU', what: "the contract's escrow" }, ...over })
  const queued = async (...items: any[]) => {
    h.rulerQueue.mockResolvedValue({ items })
    const w = mount(RulerQueue)
    await flushPromises()
    return w
  }
  const row = (w: any, id: string) => w.findAll('[data-testid="ruler-queue-row"]').find((r: any) => r.text().includes(id))!

  it('counts the held payouts apart from what waits for a ruling, and offers an act only where there is one', async () => {
    const w = await queued({ kind: 'dispute', id: 1, dispute_id: 1, title: 'Fix the board' }, held(),
      held({ id: 'ctr_2', contract_ref: 'ctr_2', seq: null, title: 'Late refund', endings: [], reason_text: 'The registry tries again by itself' }))
    expect(w.find('.dsp-q__head').text()).toContain('1 waiting for a ruling')
    expect(w.find('[data-testid="ruler-queue-held"]').text()).toBe('Payouts held or late: 2')
    expect(row(w, 'Port survey').find('[data-testid="ruler-queue-end"]').exists()).toBe(true)
    expect(row(w, 'Late refund').findAll('button')).toHaveLength(0)
    expect(w.find('[data-testid="held-release"]').exists()).toBe(false)
    expect((await queued({ kind: 'dispute', id: 1, dispute_id: 1 })).find('[data-testid="ruler-queue-held"]').exists()).toBe(false)
  })

  it('ends a held release with a reason, and reads the queue again', async () => {
    const w = await queued(held())
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    const form = w.find('[data-testid="held-release"]')
    expect(form.findAll('[data-ending]').map((o) => o.attributes('data-ending'))).toEqual(['paid', 'not_paid'])
    const confirm = form.find('[data-testid="held-release-confirm"]')
    await form.find('[data-testid="held-release-reason"]').setValue('It has nothing.')
    expect(confirm.attributes('disabled')).toBeDefined()                     // no ending chosen
    await form.find('[data-ending="not_paid"] input').setValue(true)
    await form.find('[data-testid="held-release-reason"]').setValue('  a  ')
    expect(confirm.attributes('disabled')).toBeDefined()                     // no reason
    await form.trigger('submit')
    expect(h.endHeldRelease).not.toHaveBeenCalled()
    await form.find('[data-testid="held-release-reason"]').setValue('  It has nothing.  ')
    h.endHeldRelease.mockResolvedValue({ status: 'submitted', records: 'No record says whether the transfer went through.' })
    h.rulerQueue.mockResolvedValue({ items: [] })
    await form.trigger('submit')
    await flushPromises()
    expect(h.endHeldRelease.mock.calls).toEqual([['ctr_1', 2, 'not_paid', 'It has nothing.', false]])
    expect(h.rulerQueue).toHaveBeenCalledTimes(2)
    expect(w.findAll('[data-testid="ruler-queue-row"]')).toHaveLength(0)
  })

  it('shows why an ending was refused, and keeps what was written', async () => {
    const w = await queued(held())
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    await w.find('[data-ending="not_paid"] input').setValue(true)
    await w.find('[data-testid="held-release-reason"]').setValue('It has nothing.')
    h.endHeldRelease.mockRejectedValue({ response: { status: 409, data: { detail: 'This release can only be ended as paid. The ledger debited the payer for transfer x-1.' } } })
    await w.find('[data-testid="held-release"]').trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toContain('can only be ended as paid')
    expect(w.find('[data-testid="held-release-checked"]').exists()).toBe(false)      // a record contradicts it: a look changes nothing
    expect((w.find('[data-testid="held-release-reason"]').element as HTMLTextAreaElement).value).toBe('It has nothing.')
    expect(h.rulerQueue).toHaveBeenCalledTimes(1)
    // a refusal that carries its sentence in an object (a funds hold's) is read too: the registry sends that object as JSON text
    h.endHeldRelease.mockRejectedValue({ response: { status: 423, data: { detail: JSON.stringify({ code: 'funds_hold_waits', message: "The client's funds are held." }) } } })
    await w.find('[data-testid="held-release"]').trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe("The client's funds are held.")
  })

  it('asks for a look at the provider\'s account where no record settles it, and sends the ending once that is said', async () => {
    const w = await queued(held())
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    await w.find('[data-ending="not_paid"] input').setValue(true)
    await w.find('[data-testid="held-release-reason"]').setValue('It has nothing.')
    const unsettled = { response: { status: 409, data: { detail: JSON.stringify({ error: 'held_release_unchecked', message: 'No record says whether the transfer went through.' }) } } }
    h.endHeldRelease.mockRejectedValue(unsettled)
    const confirm = () => w.find('[data-testid="held-release-confirm"]').attributes('disabled')
    const look = () => w.find('[data-testid="held-release-checked"]')
    const send = async () => { await w.find('[data-testid="held-release"]').trigger('submit'); await flushPromises() }
    expect([look().exists(), confirm()]).toEqual([false, undefined])
    await send()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe('No record says whether the transfer went through.')
    expect([look().exists(), confirm() !== undefined]).toEqual([true, true])
    await send()
    expect(h.endHeldRelease).toHaveBeenCalledTimes(1)                        // nothing is sent before it is said
    await look().setValue(true)
    expect(confirm()).toBeUndefined()
    await w.find('[data-ending="paid"] input').setValue(true)                // the other ending is another decision
    expect([(look().element as HTMLInputElement).checked, confirm() !== undefined]).toEqual([false, true])
    await look().setValue(true)
    h.endHeldRelease.mockResolvedValue({ status: 'released', records: 'No record says whether the transfer went through.' })
    h.rulerQueue.mockResolvedValue({ items: [] })
    await send()
    expect(h.endHeldRelease.mock.calls[1]).toEqual(['ctr_1', 2, 'paid', 'It has nothing.', true])
    expect(w.findAll('[data-testid="ruler-queue-row"]')).toHaveLength(0)
  })

  // V0687 87-SP: the payouts of Guild orders that are held or late
  const heldOrder = (over: Record<string, any> = {}) => ({ kind: 'held', id: 'gwo_1', dispute_id: null, guild_order_id: 'gwo_1', title: 'Harbour map',
    reason_text: 'The payout to another registry stopped, and its units may have reached the worker', endings: ['paid', 'not_paid'],
    complainant_did: POSTER, defendant_did: WORKER, at_stake: { amount: '97.5', currency: 'ECU', what: "the order's escrow" }, ...over })

  it('calls the unconfirmed units of a signed change what they are', async () => {
    const w = await queued(held({ id: 'ctr_1:change2', title: 'Tide gauge', seq: null, endings: [],
      reason_text: 'Units of a signed change of terms are not confirmed yet. The registry asks the ledger by itself' }))
    expect(row(w, 'Tide gauge').find('.dsp-q__kind').text()).toBe('Change of terms')
    expect(row(w, 'Tide gauge').findAll('button')).toHaveLength(0)
  })

  it('says which payouts are an order\'s, and offers an act only where there is one', async () => {
    const w = await queued(held(), heldOrder(), heldOrder({ id: 'gwo_2', guild_order_id: 'gwo_2', title: 'Tide table', endings: [],
      reason_text: 'The order is split, and its payout is not confirmed yet. The registry tries again by itself' }))
    expect(w.find('[data-testid="ruler-queue-held"]').text()).toBe('Payouts held or late: 3')
    const kinds = ['Port survey', 'Harbour map', 'Tide table'].map((title) => row(w, title).find('.dsp-q__kind').text())
    expect(kinds).toEqual(['Contract payout', 'Guild payout', 'Guild payout'])
    expect(row(w, 'Port survey').find('[data-testid="ruler-queue-end"]').text()).toBe('End the release')
    expect(row(w, 'Harbour map').find('[data-testid="ruler-queue-end"]').text()).toBe('End the payout')
    expect(row(w, 'Tide table').findAll('button')).toHaveLength(0)
  })

  it('ends a held payout of an order in an order\'s words, after a look where no record settles it', async () => {
    const w = await queued(heldOrder())
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    const form = w.find('[data-testid="held-release"]')
    expect(form.text()).toContain('Look at the worker\'s account first.')
    expect(form.text()).toContain('The worker has the units. The order is settled')
    expect(form.text()).toContain('They go back to the escrow from the account they were sent through, and the order can be split.')
    expect(form.text()).toContain('which anyone can read')
    expect(form.text()).not.toMatch(/provider|milestone|contract|client|release/i)
    await form.find('[data-ending="not_paid"] input').setValue(true)
    await form.find('[data-testid="held-release-reason"]').setValue('It has nothing.')
    // the registry's own answer, recorded from its route: the object travels as JSON text
    const message = "No record says whether the transfer went through. The payer's account sent the same amount in that time: x-418687b3 to "
      + "did:theprotocol:there:worker at 2026-12-19T03:47:06. Look at the worker's account on its own registry, then send the ending again and say "
      + 'that you have checked.'
    const detail = JSON.stringify({ error: 'held_release_unchecked', message })
    h.endHeldPayout.mockRejectedValue({ response: { status: 409, data: { error: { detail, type: 'conflict' }, title: 'Conflict', status: 409, detail } } })
    await form.trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe(message)
    const look = w.find('[data-testid="held-release-checked"]')
    expect(look.element.closest('label')!.textContent).toContain('I have looked at the worker\'s account on its own registry.')
    await look.setValue(true)
    h.endHeldPayout.mockRejectedValue({ response: { status: 500, data: {} } })
    await form.trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe('The payout was not ended.')
    h.endHeldPayout.mockResolvedValue({ status: 'disputed', records: message })
    h.rulerQueue.mockResolvedValue({ items: [] })
    await form.trigger('submit')
    await flushPromises()
    expect(h.endHeldPayout.mock.calls).toEqual([['gwo_1', 'not_paid', 'It has nothing.', false], ['gwo_1', 'not_paid', 'It has nothing.', true],
      ['gwo_1', 'not_paid', 'It has nothing.', false]])
    expect(h.endHeldRelease).not.toHaveBeenCalled()
    expect(w.findAll('[data-testid="ruler-queue-row"]')).toHaveLength(0)
  })

  // V0687 87-TG: delivered work of another network's agent that its parties can not decide any more; the items are the registry's own, recorded
  const openWork = async (item: any = HELD_WORK) => {
    const w = await queued(item)
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    return { w, form: w.find('[data-testid="held-release"]') }
  }
  it('lists such work in its own words, with why it waits', async () => {
    const w = await queued(heldOrder(), HELD_WORK)
    expect(w.find('[data-testid="ruler-queue-held"]').text()).toBe('Payouts held or late: 2')
    const it = row(w, 'Translate a page')
    expect(it.find('.dsp-q__kind').text()).toBe('Guild work, other network')
    expect(it.text()).toContain('The work was delivered, and an administrator ends the order: the room kept for it has ended (closed by the ledger of pframe.example.net')
    expect(it.find('[data-testid="ruler-queue-end"]').text()).toBe('End the order')
  })

  it('ends it one way or the other, with a reason, and asks for no look at an account', async () => {
    const { w, form } = await openWork()
    expect(form.find('legend').text()).toBe('Who gets the bounty?')
    expect(form.findAll('[data-ending]').map((o) => [o.attributes('data-ending'), o.text().replace(/\s+/g, ' ')])).toEqual([
      ['returned', 'The poster. The whole bounty goes back. The worker gets nothing.'],
      ['paid', 'The worker. It is paid now, if a treaty with its network runs. Otherwise this is refused and nothing changes.']])
    expect(form.text()).toContain('which anyone can read')
    expect(form.text()).not.toMatch(/release|milestone|provider/i)
    await form.find('[data-testid="held-release-reason"]').setValue('  The treaty is over.  ')
    expect(form.find('[data-testid="held-release-confirm"]').attributes('disabled')).toBeDefined()        // no ending chosen
    await form.find('[data-ending="returned"] input').setValue(true)
    expect(form.find('[data-testid="held-release-confirm"]').text()).toBe('End the order')
    h.endTreatyWork.mockResolvedValue({ ok: true, act: 'guild', reference: HELD_WORK.id, ending: 'returned', status: 'cancelled', dispute: null })
    h.rulerQueue.mockResolvedValue({ items: [] })
    await form.trigger('submit')
    await flushPromises()
    expect(h.endTreatyWork.mock.calls).toEqual([['guild', HELD_WORK.id, 'returned', 'The treaty is over.']])
    expect([h.endHeldPayout.mock.calls.length, h.endHeldRelease.mock.calls.length]).toEqual([0, 0])
    expect(h.rulerQueue).toHaveBeenCalledTimes(2)
    expect(w.findAll('[data-testid="ruler-queue-row"]')).toHaveLength(0)
  })

  it('pays a ruling that never arrived as it was ruled, and offers nothing else while its room stands', async () => {
    const { form } = await openWork(RULED_WORK)
    expect(form.findAll('[data-ending]').map((o) => [o.attributes('data-ending'), o.text().replace(/\s+/g, ' ')])).toEqual([
      ['paid', 'The worker. Paid now as dispute #1 was ruled: worker 60%, poster 40%. If the payment is refused, nothing changes.']])
    const { form: both } = await openWork({ ...RULED_WORK, endings: ['returned', 'paid'], ruled: { dispute_id: 7, worker_share: '0.335' } })
    expect(both.findAll('[data-ending]').map((o) => o.attributes('data-ending'))).toEqual(['returned', 'paid'])
    expect(both.find('[data-ending="paid"]').text()).toContain('as dispute #7 was ruled: worker 33.5%, poster 66.5%.')
  })

  it('shows the registry\'s words when the worker cannot be paid yet, and keeps what was written', async () => {
    const { w, form } = await openWork()
    await form.find('[data-ending="paid"] input').setValue(true)
    await form.find('[data-testid="held-release-reason"]').setValue('It was good work.')
    h.endTreatyWork.mockRejectedValue({ response: { status: PAYING_REFUSED.status, data: PAYING_REFUSED.body } })
    await form.trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe(PAYING_REFUSED.body.detail)
    expect(w.find('[data-testid="held-release-checked"]').exists()).toBe(false)
    expect((form.find('[data-testid="held-release-reason"]').element as HTMLTextAreaElement).value).toBe('It was good work.')
    expect(h.rulerQueue).toHaveBeenCalledTimes(1)
    h.endTreatyWork.mockRejectedValue({ response: { status: 500, data: {} } })
    await form.trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe('The order was not ended.')
  })

  // V0688 87-TC: the same for a contract of another network's agent, in the contract's words and never the order's
  it('lists a contract of another network in its own words, with why it waits', async () => {
    const w = await queued(HELD_WORK, HELD_CONTRACT)
    const it = row(w, 'Survey the harbour')
    expect(it.find('.dsp-q__kind').text()).toBe('Contract work, other network')
    expect(it.text()).toContain('Work was delivered on the contract, and an administrator ends it: no room is kept for milestone 1')
    expect(it.find('[data-testid="ruler-queue-end"]').text()).toBe('End the contract')
    expect(row(w, 'Translate a page').find('.dsp-q__kind').text()).toBe('Guild work, other network')
    expect(row(w, 'Translate a page').find('[data-testid="ruler-queue-end"]').text()).toBe('End the order')
  })

  it('ends a contract one way or the other, in the contract\'s words, through the same call with its own kind', async () => {
    const { w, form } = await openWork(HELD_CONTRACT)
    expect(form.find('legend').text()).toBe('Who gets the units of the work that was handed in?')
    expect(form.findAll('[data-ending]').map((o) => [o.attributes('data-ending'), o.text().replace(/\s+/g, ' ')])).toEqual([
      ['returned', 'The client. All that is left in the contract\'s escrow goes back. The provider gets nothing more.'],
      ['paid', 'The provider. The milestones that were handed in are paid now, if a treaty with the provider\'s network runs. Otherwise this is refused and nothing changes.']])
    expect(form.text()).toContain('where its parties read it')
    expect(form.text()).not.toMatch(/bounty|order|worker|poster/i)
    await form.find('[data-testid="held-release-reason"]').setValue('  Agreed with both sides.  ')
    await form.find('[data-ending="paid"] input').setValue(true)
    expect(form.find('[data-testid="held-release-confirm"]').text()).toBe('End the contract')
    h.endTreatyWork.mockResolvedValue({ ok: true, act: 'contracts', reference: HELD_CONTRACT.id, ending: 'paid', status: 'completed' })
    h.rulerQueue.mockResolvedValue({ items: [] })
    await form.trigger('submit')
    await flushPromises()
    expect(h.endTreatyWork.mock.calls).toEqual([['contracts', HELD_CONTRACT.id, 'paid', 'Agreed with both sides.']])
    expect([h.endHeldPayout.mock.calls.length, h.endHeldRelease.mock.calls.length]).toEqual([0, 0])
    expect(w.findAll('[data-testid="ruler-queue-row"]')).toHaveLength(0)
  })

  it('says the contract was not ended when the registry refuses without a reason of its own', async () => {
    const { w, form } = await openWork(HELD_CONTRACT)
    await form.find('[data-ending="returned"] input').setValue(true)
    await form.find('[data-testid="held-release-reason"]').setValue('It was good work.')
    h.endTreatyWork.mockRejectedValue({ response: { status: 500, data: {} } })
    await form.trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid="held-release-said"]').text()).toBe('The contract was not ended.')
  })

  it('offers only the endings the registry names', async () => {
    const w = await queued(held({ endings: ['paid'] }))
    await w.find('[data-testid="ruler-queue-end"]').trigger('click')
    expect(w.findAll('[data-ending]').map((o) => o.attributes('data-ending'))).toEqual(['paid'])
  })
})

describe('a dispute about a payment (V0691 91-PD)', () => {
  const about = { kind: 'a2a_payment', token_id: 't', moves: true, amount: '2.000000', currency: 'ECU', why: null,
    to_did: POSTER, to_name: 'session-lead', refused: true }

  async function preview(money: Record<string, any>, more: Record<string, any> = {}) {
    h.previewRuling.mockResolvedValue({ ...guildPreview, money, ...more })
    const w = mount(RulingPanel, { props: { dispute: dispute({ guild_order_id: null }) } })
    await w.find('[data-ruling="IN_FAVOR_OF_COMPLAINANT"] input').setValue(true)
    await flushPromises()
    return w
  }

  it.each([[true, 'refused'], [false, 'unpaid']])('says what the ruling pays (refused: %s)', async (refused, word) => {
    const w = await preview({ ...about, refused })
    expect(w.find('[data-testid="ruling-money"]').text()).toBe(`This ruling pays the ${word} payment of 2 ECU to session-lead.`)
    expect(w.find('[data-testid="ruling-payments"]').exists()).toBe(false)
  })

  it('names the payments between the two that it leaves alone', async () => {
    const w = await preview({ kind: 'wallet_compensation', moves: false, why: 'This ruling moves no money.' }, {
      payments_between: [{ token_id: 't', amount: '1.500000', currency: 'ECU', state: 'claimed', date: '2026-12-29T10:00:00+00:00',
        from_did: WORKER, to_did: POSTER, from_name: 'session-tester', to_name: null }],
    })
    const line = w.find('[data-testid="ruling-payments"]').text()
    expect(line).toContain('1.5 ECU from session-tester to ')
    expect(line).toContain('being collected')
    expect(line).toContain('This ruling does not touch it.')
  })

  it('shows the payment to whoever reads the dispute', () => {
    const w = mount(DisputePaymentEvidence, { props: { payment: { token_id: 't', amount: '2.000000', currency: 'ECU', status: 'released',
      from_did: WORKER, to_did: POSTER, taken_up_at: '2026-12-28T10:00:00+00:00', delivered_at: null, answer_digest: 'ab'.repeat(32),
      delivered_note: 'done', refused_at: '2026-12-29T10:00:00+00:00', reason: 'refused_other_answer', payer_words: 'not it' } } })
    expect(w.text()).toContain('2 ECU')
    expect(w.find('[data-testid="dispute-payment-line"]').text()).toBe('done')
    expect(w.find('[data-testid="dispute-payment-reason"]').text()).toBe('Another answer arrived than the service says it sent')
    expect(w.find('[data-testid="dispute-payment-words"]').text()).toBe('not it')
    expect(w.text()).toContain('ab'.repeat(32))
    expect(w.find('[data-testid="dispute-payment-paid"]').exists()).toBe(false)
  })

  it('shows when a payment the dispute is about was paid', () => {
    const w = mount(DisputePaymentEvidence, { props: { payment: { token_id: 't', amount: '2.000000', currency: 'ECU', status: 'settled',
      from_did: WORKER, to_did: POSTER, taken_up_at: '2026-12-28T10:00:00+00:00', delivered_at: null, refused_at: null,
      settled_at: '2026-12-29T12:00:00+00:00' } } })
    expect(w.find('[data-testid="dispute-payment-paid"]').text()).toContain('2026')
  })
})
