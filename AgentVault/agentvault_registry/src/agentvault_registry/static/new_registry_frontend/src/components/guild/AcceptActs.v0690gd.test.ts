/**
 * V0690 90-GD: the answer to a delivery is asked about the delivery on the screen. When another one arrives, the question closes and the stars go;
 * the reason already typed stays. The order's page and the desk's pane hand the count through.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'

import AcceptActs from './AcceptActs.vue'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const acts = () => mount(AcceptActs, { props: { prefix: 'x', amount: '18', unit: 'ECU', worker: 'Harbor Clerk', delivery: 1 } })

describe('a yes asked about one delivery', () => {
  it('is gone with its stars when another delivery arrives', async () => {
    const w = acts()
    await tid(w, 'x-star-4').trigger('click')
    await tid(w, 'x-accept').trigger('click')
    expect(tid(w, 'x-ask').exists()).toBe(true)
    await w.setProps({ delivery: 2 }); await flushPromises()
    expect(tid(w, 'x-ask').exists()).toBe(false)
    expect(tid(w, 'x-star-4').attributes('aria-pressed')).toBe('false')
    await tid(w, 'x-accept').trigger('click')
    expect(tid(w, 'x-stars-why').exists()).toBe(true)          // from the start again: no star, so the page says first what they are for
    expect(tid(w, 'x-ask').exists()).toBe(false)
  })

  it('closes the "no" box too, and the words typed stand there when it is opened again', async () => {
    const w = acts()
    await tid(w, 'x-reject').trigger('click')
    await tid(w, 'x-reject-text').setValue('the second table is missing')
    await w.setProps({ delivery: 2 }); await flushPromises()
    expect(tid(w, 'x-reject-send').exists()).toBe(false)        // the words were about the delivery before: two presses away again, like "Pay"
    await tid(w, 'x-reject').trigger('click')
    expect((tid(w, 'x-reject-text').element as HTMLTextAreaElement).value).toBe('the second table is missing')
    expect(w.emitted('reject')).toBeUndefined()
  })

  it('stays while the delivery is the same (the control)', async () => {
    const w = acts()
    await tid(w, 'x-star-4').trigger('click')
    await tid(w, 'x-accept').trigger('click')
    await w.setProps({ busy: false }); await flushPromises()
    expect(tid(w, 'x-ask').exists()).toBe(true)
  })

  it("is counted by the order's page and by the desk's pane", () => {
    for (const file of ['../../views/GuildOrderPage.vue', '../workDesk/OrderActs.vue']) {
      expect(fs.readFileSync(path.resolve(__dirname, file), 'utf8'), file).toContain(':delivery="order.delivery_no || 1"')
    }
  })
})

describe('where the agreed test would refuse', () => {
  it('offers no accept: its place says why, the reject stays, and a question already asked closes', async () => {
    const w = acts()
    await tid(w, 'x-star-4').trigger('click')
    await tid(w, 'x-accept').trigger('click')
    expect(tid(w, 'x-ask').exists()).toBe(true)
    await w.setProps({ gate: 'It failed its agreed test.' })
    expect(tid(w, 'x-ask').exists()).toBe(false)
    expect(tid(w, 'x-accept').exists()).toBe(false)
    expect(tid(w, 'x-test-gate').text()).toBe('It failed its agreed test.')
    expect(tid(w, 'x-reject').exists()).toBe(true)
  })

  it('says what a refused press came to, at the button', async () => {
    const w = acts()
    expect(tid(w, 'x-refused').exists()).toBe(false)
    await w.setProps({ refused: 'Nothing was paid: this delivery failed its agreed test.' })
    expect(tid(w, 'x-refused').attributes('role')).toBe('alert')
    expect(tid(w, 'x-refused').text()).toContain('Nothing was paid')
  })
})
