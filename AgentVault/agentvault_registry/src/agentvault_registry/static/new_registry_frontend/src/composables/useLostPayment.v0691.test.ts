// 90-GD: what counts as a lost answer, and when a read has said how a payment stands.
import { describe, it, expect } from 'vitest'
import { nextTick, ref } from 'vue'
import { answerLost, useLostPayment } from './useLostPayment'

describe('a lost answer', () => {
  it('is no answer, or a 500, 502 or 504: the act may or may not have happened', () => {
    for (const s of [500, 502, 504]) expect(answerLost({ response: { status: s } }), String(s)).toBe(true)
    expect(answerLost({ request: {}, message: 'Network Error' })).toBe(true)
    expect(answerLost({ code: 'ECONNABORTED' })).toBe(true)
  })

  it('is no refusal and no error of the console itself', () => {
    for (const s of [400, 403, 409, 503]) expect(answerLost({ response: { status: s } }), String(s)).toBe(false)
    expect(answerLost(new TypeError('x is not a function'))).toBe(false)
  })

  it('is settled by the next read of the order, unless that read still says settling; another order is not it', async () => {
    const order = ref<any>({ id: 'gwo_1', status: 'submitted' })
    const pay = useLostPayment(() => order.value)
    pay.mark()
    expect(pay.lost.value).toBe(true)
    order.value = { id: 'gwo_1', status: 'settling' }; await nextTick()
    expect(pay.lost.value).toBe(true)
    order.value = { id: 'gwo_2', status: 'settling' }; await nextTick()
    expect(pay.lost.value).toBe(false)
    order.value = { id: 'gwo_1', status: 'submitted' }; await nextTick()
    pay.mark(); order.value = { id: 'gwo_1', status: 'settled' }; await nextTick()
    expect(pay.lost.value).toBe(false)
  })
})
