// 91-CP: the ruler reads each part and may end the contract or name a new date; what was not touched is not sent.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RulingParts from './RulingParts.vue'

const money = { goes_on: true, needs_until: true, dates: [{ seq: 3, from: '2027-01-09T12:00:00+00:00', to: '2027-01-15T12:00:00+00:00' }],
  parts: [{ seq: 2, title: 'Index', amount: '25', state: 'rejected', goes: 'worker', becomes: 'paid' },
    { seq: 3, title: 'Glossary', amount: '10', state: 'never_begun', goes: 'stays', becomes: 'in_work' }] }

describe('RulingParts', () => {
  it('says for each part where it stands, where its units go and what it becomes', () => {
    const w = mount(RulingParts, { props: { money, goesOn: true, until: '' } })
    expect(w.findAll('[data-testid="rp-part"]').map(r => r.findAll('td').map(c => c.text()))).toEqual([
      ['2 · Index · 25', 'rejected', 'to the worker', 'paid'], ['3 · Glossary · 10', 'never begun', 'stay held', 'in work']])
    expect(w.get('[data-testid="rp-date"]').text()).toContain('Part 3 is due')
    expect(w.find('[data-testid="rp-until"]').exists()).toBe(true)
  })

  it('offers the choice only where there is one, and tells it', async () => {
    const w = mount(RulingParts, { props: { money, goesOn: true, until: '' } })
    await w.get('[data-testid="rp-ends"]').trigger('change')
    expect(w.emitted('update:goesOn')![0]).toEqual([false])
    expect(mount(RulingParts, { props: { money: { ...money, goes_on: null }, goesOn: true, until: '' } }).find('[data-testid="rp-ends"]').exists()).toBe(false)
  })
})
