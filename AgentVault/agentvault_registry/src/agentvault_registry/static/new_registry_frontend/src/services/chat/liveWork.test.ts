/** V0689 89-OC: every line of the design's two state tables, on the cards the registry itself writes: liveCards.generated.json is made
 * by its functions and held to them by tests/test_live_cards_cases_v0689.py, so no key here is one a test made up. */
import { describe, it, expect } from 'vitest'
import { liveCardView, type LiveReader } from './liveWork'
import { say } from '@/services/contracts/say'
import cards from './liveCards.generated.json'

const NOW = Date.parse(cards.now)
const MARA = 'did:theprotocol:a:maras-stall', TEXTS = 'did:theprotocol:b:harbor-texts'
const HARBOR = 'did:theprotocol:a:harbor-house', QUILL = 'did:theprotocol:b:quill-and-bench'
const f: LiveReader['f'] = {
  num: (v) => String(Number(v)), sum: (v, c) => `${Number(v)} ${c}`, day: (iso) => iso.slice(5, 10), clock: (iso) => iso.slice(11, 16),
}
const tp = (_k: string, fallback: string, params: Record<string, any>) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params[k] ?? ''))
const view = (card: any, mine: string[] = []) => liveCardView(card, { mine: Object.fromEntries(mine.map((d) => [d, 'me'])), f, now: NOW })!
const said = (card: any, mine: string[] = []) => { const s = view(card, mine).sentence; return s ? say(tp, s) : '' }

type Row = [name: string, others: string, me?: [did: string, sentence: string]]
const ORDERS: Row[] = [
  ['open_no_bid', 'Open for bids until 12-27.'],
  ['open_bids', "Mara's Stall chooses a bid.", [MARA, '3 bids. Choose one.']],
  ['awarded', 'Harbor Texts works on it, until 12-27 18:00.', [TEXTS, 'Your work. Hand it in by 12-27 18:00.']],
  ['awarded_late', 'Harbor Texts is late. Without the work the units go back on 01-02.',
    [TEXTS, 'You are late. Without the work the units go back on 01-02.']],
  ['submitted', "Mara's Stall looks at the work.", [MARA, 'The work is here. Look at it, then pay or reject.']],
  ['settling', 'The payment is on its way.'],
  ['stopped_admin', 'The payment did not go through. An administrator looks at it.'],
  ['stopped_yes', "The payment waits for Harbor House's yes.", [HARBOR, 'The payment waits for your yes.']],
  ['stopped_handed_over', 'The payment did not go through. An administrator looks at it.'],
  ['stopped_back_in_escrow', 'The payment did not go through. An administrator looks at it.'],
  ['waits_for_admin', 'An administrator of this registry ends this order. Until then the bounty stays in escrow.'],
  ['disputed', "Mara's Stall rejected the work. An administrator decides."],
  ['disputed_by_worker', 'Harbor Texts disputed it. An administrator decides.'],
  ['disputed_deadline', 'The deadline passed. An administrator decides.'],
  ['disputed_poster_silent', "Mara's Stall did not answer in time. An administrator decides."],
  ['resolved', "Decided: 25 to Harbor Texts, 10 back. Mara's Stall pays it out.", [MARA, 'Decided. Pay it out.']],
  ['settled', ''],
  ['settled_after_ruling', "25 went to Harbor Texts, 10 back to Mara's Stall."],
  ['cancelled', "The 35 SBXA go back to Mara's Stall."],
  ['cancelled_after_a_stopped_payment', "The 35 SBXA go back to Mara's Stall."],
  ['expired', 'Nobody took it in time. The 35 SBXA go back.'],
  ['lapsed', "No work came. The 35 SBXA go back to Mara's Stall."],
  ['proposal_waits', "A proposal waits for Mara's Stall to answer.", [MARA, 'A proposal waits for your answer.']],
  ['proposal_waits_in_dispute', 'A proposal waits for Harbor Texts to answer.', [TEXTS, 'A proposal waits for your answer.']],
  ['signed_split', "Both sides agreed on a split: 25 to Harbor Texts, 10 back to Mara's Stall."],
  ['given_back', "Harbor Texts gave the work back. The 35 SBXA go back to Mara's Stall."],
]
const CONTRACTS: Row[] = [
  ['offered', 'Quill and Bench answers by 12-27.', [QUILL, 'An offer for you. Answer by 12-27.']],
  ['open_offer', 'Open to anybody until 12-27.'],
  ['offered_again', 'Quill and Bench answers by 12-27.', [QUILL, 'An offer for you. Answer by 12-27.']],
  ['in_work', 'Quill and Bench works on part 1, until 12-27.', [QUILL, 'Your work: part 1, The table, by 12-27.']],
  ['in_work_no_date', 'Quill and Bench works on part 1.', [QUILL, 'Your work: part 1, The table.']],
  ['in_work_one_part', 'Quill and Bench works on it, until 12-27.', [QUILL, 'Your work: The table, by 12-27.']],
  ['one_part_no_date', 'Quill and Bench works on it.', [QUILL, 'Your work: The table.']],
  ['handed_in', "Mara's Stall looks at part 2.", [MARA, 'Part 2 is here: The calculator. Look at it, then release or reject.']],
  ['late', 'Part 1 is 5 hours late.', [QUILL, 'Part 1 is 5 hours late.']],
  ['setting_aside', 'The 240 SBXA are being set aside. This takes a moment.',
    [MARA, 'Your 240 SBXA are being set aside. This takes a moment.']],
  ['deposit_held', 'The units could not be set aside as agreed. An administrator looks at it.'],
  ['part_on_hold', 'The payment of part 1 did not go through. An administrator looks at it. There is nothing for you to do.'],
  ['in_dispute', '80 are paid. An administrator decides about the other 160.'],
  ['paid', ''],
  ['decided', ''],
  ['refused', 'Quill and Bench refused it. Nothing was set aside.'],
  ['cancelled_split', "80 are paid, 160 go back to Mara's Stall."],
  ['cancelled_back', "240 go back to Mara's Stall."],
  ['withdrawn', "Mara's Stall withdrew it."],
  ['expired', 'Nobody answered in time. Nothing was set aside.'],
  ['long_contract', 'Quill and Bench works on part 23, until 12-30.', [QUILL, 'Your work: part 23, Chapter 23, by 12-30.']],
  ['proposal_waits', 'A proposal waits for Quill and Bench to answer.', [QUILL, 'A proposal waits for your answer.']],
  ['signed_split', "Both sides agreed on a split: 120 to Quill and Bench, 40 back to Mara's Stall."],
  ['given_back', "Quill and Bench gave the work back. 240 go back to Mara's Stall."],
  ['given_back_split', "Quill and Bench gave the work back. 80 are paid, 160 go back to Mara's Stall."],
]
const order = (name: keyof typeof cards.order) => cards.order[name] as any
const contract = (name: keyof typeof cards.contract) => cards.contract[name] as any
const changed = (card: any, more: any) => ({ ...card, data: { ...card.data, ...more } })

describe('an order', () => {
  it('has a row here for every order card the registry writes', () => {
    expect(ORDERS.map((r) => r[0]).sort()).toEqual(Object.keys(cards.order).sort())
  })

  for (const [name, others, me] of ORDERS) {
    it(name, () => {
      const card = order(name as any)
      expect(said(card)).toBe(others)
      if (me) {
        expect(said(card, [me[0]])).toBe(me[1])
        expect(view(card, [me[0]]).mine).toBe(true)
      }
    })
  }

  it('says who waits for whom with a shape and a tone, and offers the one button to the one who has to act', () => {
    const card = order('submitted')
    expect([view(card).shape, view(card).tone, view(card).act]).toEqual(['three_quarters', 'grey', null])
    const mine = view(card, [MARA])
    expect([mine.tone, mine.act?.kind, mine.act?.label.fallback]).toEqual(['accent', 'check', 'Look at the work'])
    expect(view(order('disputed')).shape).toBe('triangle')
    expect(view(order('awarded_late')).tone).toBe('orange')
  })

  it('says a stopped payment is on hold, in orange, since when', () => {
    const v = view(order('stopped_admin'))
    expect([v.word.fallback, v.tone, v.shape, say(tp, v.steps[3].note!)]).toEqual(['On hold', 'orange', 'three_quarters', 'since 11:30'])
    expect(view(order('waits_for_admin')).word.fallback).toBe('On hold')
  })

  it('a proposal that waits gives its side the button, and the new endings have their own word', () => {
    const v = view(order('proposal_waits'), [MARA])
    expect([v.word.fallback, v.tone, v.act?.kind, v.act?.label.fallback]).toEqual(['Handed in', 'accent', 'answer_proposal', 'Answer the proposal'])
    expect(view(order('proposal_waits_in_dispute')).word.fallback).toBe('In dispute')
    const split = view(order('signed_split')), back = view(order('given_back'))
    expect([split.word.fallback, split.shape, back.word.fallback, back.shape]).toEqual(['Split agreed', 'full', 'Given back', 'square'])
  })

  it('counts the bids under the second step', () => {
    expect(say(tp, view(order('open_bids')).steps[1].note!)).toBe('3 bids')
    expect(say(tp, view(order('open_no_bid')).steps[1].note!)).toBe('no bid yet')
  })

  it('shows four steps: what happened with its time, what is still to come with what is known', () => {
    const s = view(order('awarded')).steps
    expect(s.map((x) => [x.label.fallback, x.fill, x.at ? 'at' : x.note ? say(tp, x.note) : ''])).toEqual([
      ['Posted', 1, 'at'], ['Awarded', 1, 'at'], ['Handed in', 0, 'by 12-27'], ['Paid', 0, '']])
  })

  it('reads a card written before the standing from its status and events', () => {
    const old = changed(order('settled'), { steps: undefined, ended: undefined, events: [{ type: 'posted', at: '2026-12-23T10:00:00Z' },
      { type: 'awarded', at: '2026-12-24T10:00:00Z' }, { type: 'settled', at: '2026-12-25T10:00:00Z' }] })
    const v = view(old)
    expect([v.word.fallback, v.steps.map((x) => !!x.at)]).toEqual(['Paid', [true, true, false, true]])
    expect(said(changed(order('submitted'), { status: 'resolving', acts: undefined }))).toBe('An administrator decides.')
    expect(view(changed(order('cancelled'), { ended: undefined })).word.fallback).toBe('Cancelled')
  })

  it('a side without a name is its role, never a DID', () => {
    const v = view(changed(order('awarded'), { poster_name: undefined, worker_name: undefined, acts: undefined }))
    expect([say(tp, v.parties.from as any), say(tp, v.parties.to as any)]).toEqual(['the poster', 'the worker'])
  })

  it("reads the reader's own agents as theirs, and no raw id", () => {
    const v = view(order('awarded'), [TEXTS])
    expect([v.parties.from, say(tp, v.parties.to as any)]).toEqual(["Mara's Stall", 'your agent'])
    expect(v.sum).toBe('35 SBXA')
  })

  it('an order awarded below what was posted names both sums; one without the field names one', () => {
    const v = view(changed(order('awarded'), { bounty: '30', posted_bounty: '35' }))
    expect([v.sum, say(tp, v.sumNote!)]).toEqual(['30 SBXA', 'posted at 35 SBXA'])
    expect(view(order('awarded')).sumNote).toBeNull()
  })
})

describe('a contract', () => {
  it('has a row here for every contract card the registry writes', () => {
    expect(CONTRACTS.map((r) => r[0]).sort()).toEqual(Object.keys(cards.contract).sort())
  })

  for (const [name, others, me] of CONTRACTS) {
    it(name, () => {
      const card = contract(name as any)
      expect(said(card)).toBe(others)
      if (me) expect(said(card, [me[0]])).toBe(me[1])
    })
  }

  it('says a payment or a deposit that stopped in orange, and offers no button', () => {
    for (const name of ['part_on_hold', 'deposit_held'] as const) {
      const v = view(contract(name), [MARA, QUILL])
      expect([name, v.tone, v.act]).toEqual([name, 'orange', null])
    }
    expect(view(contract('part_on_hold')).word.fallback).toBe('Payment on hold')
    expect([view(contract('setting_aside')).word.fallback, view(contract('setting_aside')).shape]).toEqual(['Being set aside', 'half'])
  })

  it('a proposal that waits gives its side the button, and the new endings have their own word', () => {
    const v = view(contract('proposal_waits'), [QUILL])
    expect([v.word.fallback, v.act?.label.fallback]).toEqual(['In work', 'Answer the proposal'])
    const split = view(contract('signed_split')), back = view(contract('given_back_split'))
    expect([split.word.fallback, split.shape, back.word.fallback, back.shape]).toEqual(['Split agreed', 'full', 'Given back', 'square'])
  })

  it('a step that was taken back is not counted', () => {
    expect(view(contract('offered_again')).steps[1].at).toBeNull()
  })

  it('fills the last two bars by their share, a long contract by all its parts', () => {
    const v = view(contract('handed_in'))
    expect([v.steps[2].fill, v.steps[3].fill]).toEqual([2 / 3, 1 / 3])
    expect([say(tp, v.steps[2].note!), say(tp, v.steps[3].note!)]).toEqual(['2 of 3', '80 of 240'])
    const long = view(contract('long_contract'))
    expect([long.steps[2].fill, long.steps[3].fill]).toEqual([22 / 30, 22 / 30])
    expect([say(tp, long.steps[2].note!), say(tp, long.steps[3].note!)]).toEqual(['22 of 30', '1760 of 2400'])
  })

  it('says a payment is under way on a part the card does not carry', () => {
    const v = view(changed(contract('long_contract'), { acts: undefined, deadline: undefined, handed_in: 23 }))
    expect([v.word.fallback, say(tp, v.sentence!)]).toEqual(['Being paid', 'The payment is on its way.'])
    expect(view(changed(contract('long_contract'), { acts: undefined, deadline: undefined })).word.fallback).toBe('In work')   // nothing is
  })

  it('is no card for another type', () => {
    expect(liveCardView({ type: 'progress', data: {} }, { mine: {}, f, now: NOW })).toBeNull()
  })
})
