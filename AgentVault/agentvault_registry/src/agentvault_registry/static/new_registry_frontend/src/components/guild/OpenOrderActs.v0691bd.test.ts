/**
 * V0691 91-BD: what stands on an open order beside its award: my own bid (changed or taken back), the poster's raise and later date, and
 * the questions with their answers. The three blocks as the order's page and the phone use them.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const POSTER = 'did:theprotocol:eu.test:halden'
const BIDDER = 'did:theprotocol:eu.test:clerk'
const OTHER = 'did:theprotocol:eu.test:wren'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: h.guild }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))

import OrderMyBid from './OrderMyBid.vue'
import OrderRaise from './OrderRaise.vue'
import OrderQuestions from './OrderQuestions.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const global = { stubs: { Icon: true } }
const order = (over: Record<string, any> = {}) => ({ id: 'gwo_1', status: 'open', bounty: '40', currency: 'ECU', stake_required: '0',
  poster_did: POSTER, deadline: '2027-01-10T12:00:00Z', raise_pending: null, questions: [], ...over })
const refused = (status: number, detail: string) => Object.assign(new Error('refused'), { response: { status, data: { detail } } })

beforeEach(() => {
  setActivePinia(createPinia())          // 92-FN: the block reads the acting agent for the offer under a first bid
  for (const k of ['changeBid', 'withdrawBid', 'raise', 'extend', 'askQuestion', 'answerQuestion', 'removeWords']) h.guild[k] = vi.fn().mockResolvedValue({ ok: true })
})

describe('my own bid on an open order', () => {
  const bid = { price: '30', pitch: 'Today.', version: 2 }
  const block = (over: Record<string, any> = {}) => mount(OrderMyBid, { props: { order: order(), bid, prefix: 'x', ...over }, global })

  it('nothing stands without a bid, or once the order is not open', () => {
    expect(tid(block({ bid: null }), 'x-mybid').exists()).toBe(false)
    expect(tid(block({ order: order({ status: 'awarded' }) }), 'x-mybid').exists()).toBe(false)
  })

  it('a change sends what changed, with the version that was read', async () => {
    const w = block()
    await tid(w, 'x-mybid-change').trigger('click')
    expect((tid(w, 'x-mybid-price').element as HTMLInputElement).value).toBe('30')
    expect(tid(w, 'x-mybid-save').attributes('disabled')).toBeDefined()                 // nothing changed yet
    await tid(w, 'x-mybid-price').setValue('28')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(h.guild.changeBid).toHaveBeenCalledWith('gwo_1', { bid_version: 2, price: 28 })
    expect(w.emitted('acted')).toEqual([['change']])
  })

  it('a price above the amount is not sent', async () => {
    const w = block()
    await tid(w, 'x-mybid-change').trigger('click')
    await tid(w, 'x-mybid-price').setValue('41')
    expect(tid(w, 'x-mybid-bad').text()).toContain('40')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(h.guild.changeBid).not.toHaveBeenCalled()
  })

  it('taking it back asks once and names the bond that comes back', async () => {
    const w = block({ order: order({ stake_required: '5' }) })
    await tid(w, 'x-mybid-takeback').trigger('click')
    expect(tid(w, 'x-mybid-question').text()).toBe('Take your bid back? Your bond of 5 ECU comes back to you.')
    expect(h.guild.withdrawBid).not.toHaveBeenCalled()
    await tid(w, 'x-mybid-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.withdrawBid).toHaveBeenCalledWith('gwo_1', 2)
    expect(w.emitted('acted')).toEqual([['withdraw']])
  })

  it('a bid on another registry goes through the doors it was given, and keeps words this registry does not have', async () => {
    const api = { change: vi.fn().mockResolvedValue({}), withdraw: vi.fn().mockResolvedValue({}) }
    const w = block({ api, bid: { price: '30', version: 3 }, order: order({ stake_required: '5' }) })
    await tid(w, 'x-mybid-change').trigger('click')
    expect(tid(w, 'x-mybid-words').attributes('placeholder')).toBe('Leave this empty to keep your words.')
    await tid(w, 'x-mybid-price').setValue('25')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(api.change).toHaveBeenCalledWith({ bid_version: 3, price: 25 })
    await tid(w, 'x-mybid-takeback').trigger('click')
    expect(tid(w, 'x-mybid-question').text()).toBe('Take your bid back?')                 // the bond is held here, in this registry's unit
    await tid(w, 'x-mybid-ask-yes').trigger('click'); await flushPromises()
    expect(api.withdraw).toHaveBeenCalledWith(3)
    expect(h.guild.changeBid).not.toHaveBeenCalled()
  })

  it('a bid for an organization on another registry is taken back and not changed there, and the line says so', async () => {
    const api = { change: vi.fn().mockResolvedValue({}), withdraw: vi.fn().mockResolvedValue({}) }
    const w = block({ api, bid: { price: '30', version: 1, firm: true } })
    expect(tid(w, 'x-mybid-change').exists()).toBe(false)
    expect(tid(w, 'x-mybid-firm').text()).toBe('A bid for your organization is not changed there: take it back and bid again.')
    await tid(w, 'x-mybid-takeback').trigger('click')
    await tid(w, 'x-mybid-ask-yes').trigger('click'); await flushPromises()
    expect(api.withdraw).toHaveBeenCalledWith(1)
  })

  it('the time is changed with it, and alone', async () => {
    const w = block({ bid: { ...bid, eta_seconds: 86400 } })
    await tid(w, 'x-mybid-change').trigger('click')
    expect((tid(w, 'x-mybid-eta').element as HTMLSelectElement).selectedOptions[0].text).toBe('1 day')
    expect(tid(w, 'x-mybid-save').attributes('disabled')).toBeDefined()
    await tid(w, 'x-mybid-eta').setValue('172800')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(h.guild.changeBid).toHaveBeenCalledWith('gwo_1', { bid_version: 2, eta_seconds: 172800 })
  })

  it("a time that is not one of the listed stands first and is kept when only the price changes", async () => {
    const w = block({ bid: { ...bid, eta_seconds: 5400 } })
    await tid(w, 'x-mybid-change').trigger('click')
    const first = tid(w, 'x-mybid-eta').findAll('option')[0]
    expect(first.text()).toBe('1.5 hours')
    expect((tid(w, 'x-mybid-eta').element as HTMLSelectElement).selectedIndex).toBe(0)
    await tid(w, 'x-mybid-price').setValue('28')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(h.guild.changeBid).toHaveBeenCalledWith('gwo_1', { bid_version: 2, price: 28 })
  })

  it('a refusal is said as it came, and a stale one asks for a new read', async () => {
    h.guild.withdrawBid = vi.fn().mockRejectedValue(refused(409, 'Your bid is at version 3 now.'))
    const w = block()
    await tid(w, 'x-mybid-takeback').trigger('click')
    await tid(w, 'x-mybid-ask-yes').trigger('click'); await flushPromises()
    expect(tid(w, 'x-mybid-error').text()).toContain('Your bid is at version 3 now.')
    expect(w.emitted('stale')).toBeTruthy()
    expect(w.emitted('acted')).toBeUndefined()
  })
})

describe("the poster's raise and later date", () => {
  const block = (over: Record<string, any> = {}) => mount(OrderRaise, { props: { order: order(), may: true, prefix: 'x', ...over }, global })

  it('stands for the poster of an open order only', () => {
    expect(tid(block({ may: false }), 'x-raise-block').exists()).toBe(false)
    expect(tid(block({ order: order({ status: 'awarded' }) }), 'x-raise-block').exists()).toBe(false)
  })

  it('a raise names the new amount, asks with what is added, and then sends the total', async () => {
    const w = block()
    await tid(w, 'x-raise').trigger('click')
    await tid(w, 'x-raise-amount').setValue('40')
    expect(tid(w, 'x-raise-low').text()).toContain('40 ECU')
    expect(tid(w, 'x-raise-send').attributes('disabled')).toBeDefined()
    await tid(w, 'x-raise-amount').setValue('50')
    await w.find('form').trigger('submit')
    expect(tid(w, 'x-raise-question').text()).toBe('Add 10 ECU? The task then pays 50 ECU.')
    expect(h.guild.raise).not.toHaveBeenCalled()
    await tid(w, 'x-raise-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.raise).toHaveBeenCalledWith('gwo_1', 50)
  })

  it('an organization raises through its own doors', async () => {
    const api = { raise: vi.fn().mockResolvedValue({}), extend: vi.fn().mockResolvedValue({}) }
    const w = block({ api, order: order({ bounty: '40.0000000000' }) })
    await tid(w, 'x-raise').trigger('click')
    await tid(w, 'x-raise-amount').setValue('42,5')
    await w.find('form').trigger('submit')
    await tid(w, 'x-raise-ask-yes').trigger('click'); await flushPromises()
    expect(api.raise).toHaveBeenCalledWith(42.5)
    expect(h.guild.raise).not.toHaveBeenCalled()
  })

  async function raiseTo50(w: any) {
    await tid(w, 'x-raise').trigger('click')
    await tid(w, 'x-raise-amount').setValue('50')
    await w.find('form').trigger('submit')
    await tid(w, 'x-raise-ask-yes').trigger('click'); await flushPromises()
  }

  it('a raise without an answer closes the form and asks for a new read', async () => {
    for (const err of [refused(502, 'The ledger gave no answer.'), new Error('Network Error')]) {
      h.guild.raise = vi.fn().mockRejectedValue(err)
      const w = block()
      await raiseTo50(w)
      expect(tid(w, 'x-raise-amount').exists()).toBe(false)
      expect(tid(w, 'x-raise-error').exists()).toBe(true)
      expect(w.emitted('stale')).toHaveLength(1)
    }
  })

  it('a raise that was refused, or not tried, keeps the form and what was typed', async () => {
    for (const status of [503, 422]) {
      h.guild.raise = vi.fn().mockRejectedValue(refused(status, 'Nothing was added.'))
      const w = block()
      await raiseTo50(w)
      expect((tid(w, 'x-raise-amount').element as HTMLInputElement).value).toBe('50')
      expect(w.emitted('stale')).toBeUndefined()
    }
  })

  it('what is on its way into the amount is said, and no second raise is offered', () => {
    const w = block({ order: order({ raise_pending: '10' }) })
    expect(tid(w, 'x-raise-pending').text()).toContain('10 ECU')
    expect(tid(w, 'x-raise').exists()).toBe(false)
    expect(tid(w, 'x-later').exists()).toBe(true)
  })
})

describe('the questions on a task', () => {
  const q = (id: number, over: Record<string, any> = {}) => ({ id, asker_did: OTHER, asker_name: 'Wren', question: `Question ${id}?`, question_taken_back: false,
    question_removed_by_poster: false, answer: null, answer_taken_back: false, ...over })
  const block = (questions: any[], over: Record<string, any> = {}) =>
    mount(OrderQuestions, { props: { order: order({ questions }), did: BIDDER, poster: false, prefix: 'x', ...over }, global })

  it('everybody reads them; words that went leave a mark and no words', () => {
    const w = block([q(1, { answer: 'Yes.' }), q(2, { question: null, question_removed_by_poster: true }),
      q(3, { question: null, question_taken_back: true }), q(4, { answer_taken_back: true })], { did: null })
    expect(tid(w, 'x-q-1').text()).toContain('Wren: Question 1?')
    expect(tid(w, 'x-q-1').text()).toContain('Yes.')
    expect(tid(w, 'x-q-2').text()).toContain('Removed by the poster.')
    expect(tid(w, 'x-q-3').text()).toContain('Question taken back.')
    expect(tid(w, 'x-q-4').text()).toContain('Answer taken back.')
    expect(tid(w, 'x-ask-q').exists()).toBe(false)                                        // nobody signed in as an agent
    expect(w.findAll('button')).toHaveLength(0)
  })

  it('an agent asks, and is told who reads it', async () => {
    const w = block([])
    expect(tid(w, 'x-questions').text()).toContain('Everybody who can see this task reads your question.')
    await tid(w, 'x-ask-q').setValue('  Which format?  ')
    await w.find('form.oq-ask').trigger('submit'); await flushPromises()
    expect(h.guild.askQuestion).toHaveBeenCalledWith('gwo_1', 'Which format?')
    expect((tid(w, 'x-ask-q').element as HTMLTextAreaElement).value).toBe('')
  })

  it('the poster answers, and removes a question after being asked', async () => {
    const w = block([q(5)], { did: POSTER, poster: true })
    expect(tid(w, 'x-ask-q').exists()).toBe(false)
    await tid(w, 'x-answer-5').setValue('A table.')
    await tid(w, 'x-q-5').find('form').trigger('submit'); await flushPromises()
    expect(h.guild.answerQuestion).toHaveBeenCalledWith('gwo_1', 5, 'A table.')
    await tid(w, 'x-remove-5').trigger('click')
    expect(tid(w, 'x-words-question').text()).toBe('Remove this question? Its words go for everybody, and a mark stays.')
    await tid(w, 'x-words-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.removeWords).toHaveBeenCalledWith('gwo_1', 5, 'question')
  })

  it('who asked takes their own words back; another bidder has no such button', async () => {
    const mine = q(6, { asker_did: BIDDER })
    const w = block([mine, q(7)])
    expect(tid(w, 'x-takeback-7').exists()).toBe(false)
    expect(tid(w, 'x-remove-7').exists()).toBe(false)
    await tid(w, 'x-takeback-6').trigger('click')
    await tid(w, 'x-words-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.removeWords).toHaveBeenCalledWith('gwo_1', 6, 'question')
  })

  it("an organization's administrator answers through its doors, with no agent of their own", async () => {
    const api = { answer: vi.fn().mockResolvedValue({}), remove: vi.fn().mockResolvedValue({}) }
    const w = block([q(8, { answer: 'Old.' })], { did: null, poster: true, api })
    await tid(w, 'x-answerback-8').trigger('click')
    await tid(w, 'x-words-ask-yes').trigger('click'); await flushPromises()
    expect(api.remove).toHaveBeenCalledWith(8, 'answer')
    expect(h.guild.removeWords).not.toHaveBeenCalled()
  })
})
