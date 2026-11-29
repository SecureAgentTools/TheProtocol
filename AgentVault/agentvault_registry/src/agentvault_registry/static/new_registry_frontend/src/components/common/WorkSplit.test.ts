/** V0677 77-R6: the card's line of a record's groups. */
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import WorkSplit from './WorkSplit.vue'

const part = (jobs: number) => ({ jobs, volume: [] })

describe('the work split line', () => {
  it('for others always, the other groups when they hold work', () => {
    const w = mount(WorkSplit, { props: { split: { for_others: part(0), in_house: part(3), not_stated: part(0) }, mode: 'line' } })
    expect(w.get('[data-testid="work-split-line"]').text()).toBe('0 for others · 3 in-house')
  })
})
