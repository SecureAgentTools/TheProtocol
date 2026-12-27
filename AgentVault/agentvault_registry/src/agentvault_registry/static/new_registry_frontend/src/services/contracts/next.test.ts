// V0689 89-CP: what a contract says to each reader. One case per state: the words, the buttons and who gets them.
import { describe, expect, it } from 'vitest'
import { barOf, groupOf, nextOf, rowOf, stepsOf, type ContractLike, type Formats, type Viewer } from './next'
import { say, segments } from './say'

const f: Formats = { sum: (v, c) => `${Number(v)} ${c}`, num: v => `${Number(v)}`, day: iso => iso.slice(5, 10), clock: iso => iso.slice(11, 16) }
const tp = (_k: string, fallback: string, params: Record<string, any> = {}) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params[k]))
const NOW = Date.parse('2026-12-28T12:00:00Z')

const PAYER: Viewer = { acting: 'did:a:payer', actingName: 'Mara', mine: { 'did:a:payer': 'Mara' } }
const WORKER: Viewer = { acting: 'did:a:worker', actingName: 'Harbor', mine: { 'did:a:worker': 'Harbor' } }
const OTHER: Viewer = { acting: 'did:a:x', actingName: 'X', mine: { 'did:a:x': 'X', 'did:a:payer': 'Mara' } }
const STRANGER: Viewer = { acting: 'did:a:s', actingName: 'S', mine: { 'did:a:s': 'S' } }

const part = (seq: number, amount: string, status = 'pending', more: Record<string, any> = {}) => ({ seq, title: `Part ${seq}`, amount, status, due_at: '2027-01-02T23:59:00Z', ...more })
const contract = (over: Record<string, any> = {}): ContractLike => ({
  id: 'ctr_1', title: 'Survey', client_did: 'did:a:payer', provider_did: 'did:a:worker', currency: 'ECU', total_amount: '30', status: 'agreed',
  escrow_ref: 'ctrref:ctr_1', paid: '0', held: '30', deadline: '2027-01-02T23:59:00Z', milestones: [part(1, '10'), part(2, '20')],
  parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: { did: 'did:a:worker', name: 'Harbor' } }, events: [], ...over,
} as unknown as ContractLike)

const read = (c: ContractLike, v: Viewer) => {
  const n = nextOf(c, v, f, NOW)
  return { n, words: n.lines.map(l => say(tp, l)).join(' '), acts: n.buttons.map(b => b.act), links: n.links.map(b => b.act) }
}

describe('an offer', () => {
  const offered = contract({ status: 'offered', escrow_ref: null, held: '0', offer_expires_at: '2026-12-30T23:59:00Z' })
  it('asks the provider to accept or refuse, and names the sum and the parts', () => {
    const r = read(offered, WORKER)
    expect(r.words).toBe('Mara offers you this work: 30 ECU in 2 parts. If you accept, their 30 ECU are set aside for you.')
    expect(r.acts).toEqual(['accept', 'refuse'])
    expect(say(tp, r.n.when!)).toBe('answer by 12-30')
  })
  it('lets the payer withdraw it and says that nothing is held', () => {
    const r = read(offered, PAYER)
    expect(r.words).toContain('Nothing is held before they accept.')
    expect(r.acts).toEqual(['withdraw'])
  })
  it('to everybody: anybody may take it, its author may only withdraw it', () => {
    const open = contract({ ...offered, provider_did: null, parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: null } })
    expect(read(open, STRANGER).acts).toEqual(['take'])
    expect(read(open, PAYER).acts).toEqual(['withdraw'])
  })
})

describe('work under way', () => {
  it('gives the provider the next part to hand in', () => {
    const r = read(contract(), WORKER)
    expect(r.words).toBe('Hand in Part 1 by 01-02. 30 ECU are set aside for the contract; this part brings you 10 ECU.')
    expect(r.acts).toEqual(['hand_in', 'cancel'])
    expect(r.n.buttons[0].seq).toBe(1)
  })
  it('says a missed day with its hour and keeps the buttons', () => {
    const late = contract({ milestones: [part(1, '10', 'pending', { due_at: '2026-12-28T09:00:00Z' }), part(2, '20')] })
    const r = read(late, WORKER)
    expect(r.n.tone).toBe('orange')
    expect(say(tp, r.n.when!)).toBe('3 hours late')
    expect(r.acts).toEqual(['hand_in', 'cancel'])
  })
  it('says one minute in the singular', () => {
    const late = contract({ milestones: [part(1, '10', 'pending', { due_at: '2026-12-28T11:59:00Z' }), part(2, '20')] })
    expect(say(tp, read(late, WORKER).n.when!)).toBe('1 minute late')
    const later = contract({ milestones: [part(1, '10', 'pending', { due_at: '2026-12-28T11:58:00Z' }), part(2, '20')] })
    expect(say(tp, read(later, WORKER).n.when!)).toBe('2 minutes late')
  })
  it('asks the payer to release or reject what was handed in', () => {
    const handed = contract({ milestones: [part(1, '10', 'submitted', { submitted_at: '2026-12-28T10:00:00Z' }), part(2, '20')] })
    const r = read(handed, PAYER)
    expect(r.words).toBe('Harbor handed in Part 1. If it is right, release it: 10 ECU go out, 20 ECU stay held.')
    expect(r.acts).toEqual(['release', 'reject'])
    expect(read(handed, WORKER).acts).toEqual(['hand_in', 'cancel'])
  })
  it('gives no button while a payment is on its way, and says when the units have left', () => {
    const going = contract({ milestones: [part(1, '10', 'releasing'), part(2, '20')] })
    expect(read(going, PAYER).acts).toEqual([])
    const left = contract({ milestones: [part(1, '10', 'releasing', { paid_out: true }), part(2, '20')] })
    expect(read(left, PAYER).words).toBe('Paid. The contract is being brought up to date.')
    const long = contract({ milestones: [part(1, '10', 'releasing'), part(2, '20')],
      events: [{ seq: 4, event_type: 'releasing', actor_did: 'did:a:payer', payload: { seq: 1 }, created_at: '2026-12-28T11:00:00Z' }] })
    expect(read(long, PAYER).words).toBe('The payment is being checked. Do not pay another way.')
  })
  it('says that a held payment is an administrator\'s', () => {
    const held = contract({ milestones: [part(1, '10', 'releasing', { on_hold: true }), part(2, '20')] })
    const r = read(held, PAYER)
    expect(r.n.state).toBe('on_hold')
    expect(r.acts).toEqual([])
  })
})

describe('the end', () => {
  it('in dispute: what is still held and two doors', () => {
    const r = read(contract({ status: 'disputed' }), WORKER)
    expect(r.words).toContain('An administrator decides who gets the 30 ECU that are held.')
    expect(r.acts).toEqual(['add_evidence', 'see_dispute'])
  })
  it('refused: the reason, and the payer may offer it again', () => {
    const c = contract({ status: 'cancelled', ended_as: 'refused', held: '0', events: [{ seq: 2, event_type: 'refused', actor_did: 'did:a:worker', payload: { reason: 'No time' }, created_at: '2026-12-27T08:00:00Z' }] })
    expect(read(c, PAYER).words).toBe('Harbor refused it: “No time” Nothing was held.')
    expect(read(c, PAYER).acts).toEqual(['offer_again'])
  })
  it('cancelled after a payment: who got what', () => {
    const c = contract({ status: 'cancelled', ended_as: 'cancelled', paid: '10', held: '0',
      events: [{ seq: 5, event_type: 'cancelled', actor_did: 'did:a:payer', payload: {}, created_at: '2026-12-27T08:00:00Z' }] })
    expect(read(c, PAYER).words).toBe('You cancelled it. 20 ECU came back to you, 10 ECU were paid before.')
  })
})

describe('the reader', () => {
  it('with another of their agents acting: one button to switch, and no act', () => {
    const r = read(contract(), OTHER)
    expect(r.acts).toEqual(['act_as'])
    expect(r.words).toBe('This contract belongs to your agent Mara. You act as X now.')
  })
  it('who is neither side reads who pays and who works, and gets no side\'s button', () => {
    const handed = contract({ milestones: [part(1, '10', 'submitted'), part(2, '20')] })
    const r = read(handed, STRANGER)
    expect(r.words).toBe('Mara pays, Harbor does the work.')
    expect(r.acts).toEqual([])
    expect(r.links).toEqual([])
  })
})

describe('a row, a bar and the steps', () => {
  it('counts what is paid and held and groups by what is wanted', () => {
    const c = contract({ wants: 'check', paid: '10', held: '20', milestones: [part(1, '10', 'released'), part(2, '20', 'submitted', { submitted_at: '2026-12-28T10:00:00Z' })] })
    const row = rowOf(c, PAYER, f, NOW)
    expect(say(tp, row.under!)).toBe('10 paid, 20 held')
    expect(groupOf(c)).toBe('yours')
    expect(barOf(c).map(p => p.kind)).toEqual(['paid', 'handed'])
    expect(row.at).toBe('2026-12-28T10:00:00Z')
  })
  it('a part of a sentence drawn strong keeps a title that holds asterisks', () => {
    const phrase = { key: 'k', fallback: '**{part}** was due.', params: { part: 'a ** b' } }
    expect(segments(tp, phrase)).toEqual([{ text: 'a ** b', strong: true }, { text: ' was due.', strong: false }])
  })
  it('tells the record newest first, in the reader\'s words', () => {
    const c = contract({ events: [
      { seq: 1, event_type: 'offered', actor_did: 'did:a:payer', payload: {}, created_at: '2026-12-26T08:00:00Z' },
      { seq: 2, event_type: 'agreed', actor_did: 'did:a:worker', payload: {}, created_at: '2026-12-26T09:00:00Z' },
      { seq: 3, event_type: 'milestone_released', actor_did: 'did:a:payer', payload: { seq: 1, amount: '10' }, created_at: '2026-12-27T09:00:00Z' }] })
    expect(stepsOf(c, PAYER, f).map(s => say(tp, s.phrase))).toEqual(['you released part 1, 10 ECU', 'Harbor accepted', 'you offered it to Harbor'])
  })
})
