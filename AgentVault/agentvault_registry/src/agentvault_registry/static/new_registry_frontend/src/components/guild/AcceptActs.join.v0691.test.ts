/**
 * V0691: where the rounds of changes (91-CH) meet the test's gate and the lost answer (90-GD) on the accept row: while the gate refuses, asking
 * for changes stays offered; while a payment's answer is lost, no act of the round is offered; and a failed test is said once, by the round's line.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import AcceptActs from './AcceptActs.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const round = (over: Record<string, unknown> = {}) => ({ open: false, until: null, words: '', after: null, mayAsk: { left: 2, of: 2 }, payRefused: false,
  date: null, rows: [], ...over })
const acts = (props: Record<string, unknown>) => mount(AcceptActs, { props: { prefix: 'x', amount: '18', unit: 'ECU', worker: 'Harbor Clerk', delivery: 1,
  round: round(), ...props } })

describe('the accept row with a round, a gate and a lost answer', () => {
  it('keeps "Ask for changes" where the test would refuse the accept', () => {
    const w = acts({ gate: 'Its agreed test has no verdict yet, so it cannot be accepted until there is one.' })
    expect(tid(w, 'x-accept').exists()).toBe(false)
    expect(tid(w, 'x-test-gate').exists()).toBe(true)
    expect(tid(w, 'x-ask').exists()).toBe(true)
    expect(tid(w, 'x-reject').exists()).toBe(true)
  })

  it('offers no act of the round while a payment\'s answer is lost', () => {
    const w = acts({ lost: true })
    expect(tid(w, 'x-read-again').exists()).toBe(true)
    for (const id of ['x-accept', 'x-ask', 'x-more-time', 'x-reject', 'x-round-under', 'x-star-1']) expect(tid(w, id).exists(), id).toBe(false)
  })

  it('says a failed test once, in the round\'s line, and keeps asking for changes', () => {
    const w = acts({ gate: 'It failed its agreed test, so it cannot be accepted.', round: round({ payRefused: true }) })
    expect(tid(w, 'x-round-line').exists()).toBe(true)
    expect(tid(w, 'x-test-gate').exists()).toBe(false)
    expect(tid(w, 'x-accept').exists()).toBe(false)
    expect(tid(w, 'x-ask').exists()).toBe(true)
  })
})
