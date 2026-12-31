// 91-CH: a round of changes on delivered work, on the pages: what each side reads, which buttons stand, and what the reads decide.
import { describe, expect, it, vi } from 'vitest'
import { nextOf, type ContractLike, type Formats, type Viewer } from './contracts/next'
import { say } from './contracts/say'
import { liveCardView } from './chat/liveWork'
import { askedOfParts, leftWords, listedRounds, orderRound, roundWord, suggestedDate, sentDate } from './guild/rounds'
import { milestoneDoors } from './workDesk/milestoneDoors'

vi.mock('./api/client', () => ({ apiClient: { get: vi.fn(), post: vi.fn().mockResolvedValue({ data: {} }) } }))

const f: Formats = { sum: (v, c) => `${Number(v)} ${c}`, num: v => `${Number(v)}`, day: iso => iso.slice(5, 10), clock: iso => iso.slice(11, 16) }
const tp = (_k: string, fallback: string, params: Record<string, any> = {}) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params[k]))
const NOW = Date.parse('2026-12-28T12:00:00Z')
const AHEAD = '2027-01-02T18:00:00Z', PAST = '2026-12-27T18:00:00Z'
const row = (more: Record<string, any> = {}) => ({ part: 1, round: 1, words: 'The totals are missing.', until: AHEAD, answer: null, ...more })

const PAYER: Viewer = { acting: 'did:a:payer', actingName: 'Mara', mine: { 'did:a:payer': 'Mara' } }
const WORKER: Viewer = { acting: 'did:a:worker', actingName: 'Harbor', mine: { 'did:a:worker': 'Harbor' } }
const part = (more: Record<string, any>) => ({ seq: 1, title: 'Part 1', amount: '10', status: 'submitted', due_at: AHEAD, submitted_at: '2026-12-28T09:00:00Z', delivery: 1, ...more })
const contract = (more: Record<string, any>): ContractLike => ({
  id: 'ctr_1', title: 'Survey', client_did: 'did:a:payer', provider_did: 'did:a:worker', currency: 'ECU', total_amount: '10', status: 'in_progress',
  escrow_ref: 'ctrref:ctr_1', paid: '0', held: '10', deadline: AHEAD, milestones: [part(more)],
  parties: { payer: { did: 'did:a:payer', name: 'Mara' }, provider: { did: 'did:a:worker', name: 'Harbor' } },
} as any)
const read = (c: ContractLike, v: Viewer) => {
  const n = nextOf(c, v, f, NOW)
  return { text: n.lines.map(l => say(tp, l)).join(' ').replace(/\*\*/g, ''), acts: n.buttons.map(b => b.act), note: n.note ? say(tp, n.note) : '', label: say(tp, n.label) }
}
const asked = { again_by: 'payer', again_until: AHEAD, changes: [row()] }

describe('a contract part that changes are asked on', () => {
  it('leaves the client release and more time, and no reject', () => {
    const got = read(contract(asked), PAYER)
    expect(got.label).toBe('Changes asked')
    expect(got.text).toBe('You asked for changes on Part 1. Harbor has until 01-02, 18:00. You can release what is there at any time.')
    expect(got.acts).toEqual(['release', 'more_time'])
    expect(got.note).toBe('Rejecting waits for their answer or for the date.')
  })
  it('offers no release where the registry refuses the payment', () => {
    const got = read(contract({ ...asked, pay_refused: { code: 'test_failed' } }), PAYER)
    expect(got.acts).toEqual(['more_time'])
    expect(got.text).not.toContain('release')
  })
  it('asks the provider to hand in again, or to say that it stays, and says what happens at the date', () => {
    const got = read(contract(asked), WORKER)
    expect(got.text).toBe('Mara asks for changes on Part 1. Hand it in again by 01-02, 18:00, or say that it stays.')
    expect(got.acts).toEqual(['hand_in', 'stays', 'cancel'])
    expect(got.note).toBe('If nothing comes by then, what you handed in counts, and Mara decides.')
    expect(nextOf(contract(asked), WORKER, f, NOW).quote).toBe('The totals are missing.')
    expect(nextOf(contract(asked), PAYER, f, NOW).quote).toBeUndefined()
  })
  it('shows each request once: its doer reads the running one at the hand-in, and only earlier ones below', () => {
    const two = [row({ answer: 'handed_in' }), row({ round: 2 })]
    expect(listedRounds(two, true, true).map(r => r.round)).toEqual([1])
    expect(listedRounds(two, true, false)).toHaveLength(2)
    expect(listedRounds(two, false, true)).toHaveLength(2)
  })
  it('reads a failed test as a failed test, with no word of staying', () => {
    const got = read(contract({ again_by: 'test', again_until: AHEAD }), WORKER)
    expect(got.text).toContain('The test failed on Part 1.')
    expect(got.acts).not.toContain('stays')
  })
  it('offers to ask only while the read says it may be asked, and says how often in the same words each time', () => {
    expect(read(contract({ may_ask: { left: 3, of: 3 } }), PAYER).acts).toEqual(['release', 'ask', 'reject'])
    expect(read(contract({ may_ask: { left: 3, of: 3 } }), PAYER).note).toBe('You can ask for changes 3 times on this part.')
    expect(read(contract({ may_ask: { left: 2, of: 3 } }), PAYER).note).toBe('You can ask for changes 2 more times on this part.')
    expect(read(contract({}), PAYER).acts).toEqual(['release', 'reject'])
  })
  it('says how the last round ended', () => {
    const ended = (answer: string | null, until = PAST) => read(contract({ changes: [row({ answer, until })] }), PAYER).text
    expect(ended('stays')).toBe('Harbor says that Part 1 stays as it is. Release it or reject it.')
    expect(ended(null)).toBe('No new version of Part 1 came. Decide on the one that is here.')
    expect(ended('handed_in')).toBe('Harbor handed in Part 1 again. If it is right, release it: 10 ECU go out.')
  })
  it('tells the desk the same two doors', () => {
    const c = { status: 'in_progress', client_did: 'did:a:payer', origin_surface: 'hire', replica: false }
    const doors = (more: Record<string, any>) => milestoneDoors(c as any, part(more) as any, 'did:a:payer', NOW)
    expect(doors({})).toEqual({ release: true, reject: true, why: null })
    expect(doors(asked)).toEqual({ release: true, reject: false, why: null })
    expect(doors({ ...asked, again_until: PAST }).reject).toBe(true)
    expect(doors({ again_by: 'test', again_until: AHEAD }).reject).toBe(true)
    expect(doors({ pay_refused: { code: 'test_failed' } })).toEqual({ release: false, reject: true, why: null })
  })
  it('tells a provider elsewhere what is asked, from the part that carries it', () => {
    expect(askedOfParts([part(asked)], NOW)).toEqual({ until: AHEAD, words: 'The totals are missing.' })
    expect(askedOfParts([part({ again_by: 'test', again_until: AHEAD })], NOW)).toBeNull()
    expect(askedOfParts([part({ ...asked, again_until: PAST })], NOW)).toBeNull()
  })
})

describe('an order that changes are asked on', () => {
  const order = (more: Record<string, any>) => ({ status: 'submitted', deadline: AHEAD, ...more })
  it('is open only while the poster left the time', () => {
    expect(orderRound(order({ hand_in_again: { by: 'payer', until: AHEAD }, changes: [row()] }), NOW)).toMatchObject({ open: true, words: 'The totals are missing.', after: null })
    expect(orderRound(order({ hand_in_again: { by: 'test', until: AHEAD } }), NOW).open).toBe(false)
    expect(orderRound({ status: 'awarded', hand_in_again: { by: 'payer', until: AHEAD } }, NOW).open).toBe(false)
  })
  it('says what became of the last round', () => {
    const after = (answer: string | null, until = PAST) => orderRound(order({ changes: [row({ answer, until })] }), NOW).after
    expect([after('handed_in'), after('stays'), after(null), after(null, AHEAD)]).toEqual(['again', 'stays', 'none', null])
    expect(roundWord(row({ until: PAST }), NOW)).toBe('unanswered')
    expect(roundWord(row(), NOW)).toBe('open')
  })
  it('counts in the same words', () => {
    expect(leftWords({ left: 3, of: 3 }, tp)).toBe('You can ask for changes 3 times on this order.')
    expect(leftWords({ left: 1, of: 3 }, tp)).toBe('You can ask for changes once more on this order.')
    expect(leftWords({ left: 1, of: 1 }, tp)).toBe('You can ask for changes once on this order.')
  })
  it('starts the form two days ahead, or at the work\'s own date where that is later', () => {
    const at = (date: string | null) => Date.parse(sentDate(suggestedDate(date, NOW)))
    expect(at(null)).toBeGreaterThanOrEqual(NOW + 48 * 3600_000)
    expect(at(null)).toBeLessThan(NOW + 49 * 3600_000)
    expect(at(AHEAD)).toBeGreaterThanOrEqual(Date.parse(AHEAD))
    expect(sentDate('')).toBe('')
  })
})

describe('the chat card during a round', () => {
  const card = (type: 'guild.order.live' | 'contract.live', data: Record<string, any>) => ({ type, data })
  const said = (c: any, mine: Record<string, string>) => {
    const v = liveCardView(c, { mine, f, now: NOW } as any)!
    return { word: say(tp, v.word), text: v.sentence ? say(tp, v.sentence).replace(/\*\*/g, '') : '' }
  }
  const order = card('guild.order.live', { order_id: 'gwo_1', title: 'Survey', status: 'submitted', bounty: '5', currency: 'ECU', poster_did: 'did:p', poster_name: 'Mara', worker_did: 'did:w', worker_name: 'Harbor',
    acts: { did: 'did:w', what: 'hand_in' }, again: { until: AHEAD, then: 'did:p', by: 'payer' } })
  it('does not call a round a failed test', () => {
    expect(said(order, { 'did:w': 'Harbor' })).toEqual({ word: 'Changes asked', text: 'Mara asks for changes. Hand it in again by 01-02 18:00, or say that it stays.' })
    expect(said(order, { 'did:p': 'Mara' }).text).toBe('Changes are asked. Harbor has until 01-02 18:00.')
  })
  it('does the same on a contract', () => {
    const c = card('contract.live', { contract_id: 'ctr_1', title: 'Survey', status: 'in_progress', total_amount: '10', currency: 'ECU', client_did: 'did:p', client_name: 'Mara', provider_did: 'did:w',
      provider_name: 'Harbor', parts: [{ seq: 1, title: 'Part 1', status: 'submitted' }], acts: { did: 'did:w', what: 'hand_in', part: 1 }, again: { until: AHEAD, part: 1, then: 'did:p', by: 'payer' } })
    expect(said(c, { 'did:w': 'Harbor' })).toEqual({ word: 'Changes asked', text: 'Mara asks for changes. Hand it in again by 01-02 18:00, or say that it stays.' })
    expect(said(c, { 'did:p': 'Mara' }).text).toBe('Changes are asked. Harbor has until 01-02 18:00.')
  })
})
