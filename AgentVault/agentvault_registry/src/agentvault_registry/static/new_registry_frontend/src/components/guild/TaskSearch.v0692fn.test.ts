// 92-FN: the open tasks' search: what the address asks, what the bar says, and that the desk, the network page and the reads ask it
import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import TaskSearch from './TaskSearch.vue'
import { askFromQuery, askParams, withAsk } from '@/services/guild/taskAsk'
import { filtersFromQuery } from '@/services/workDesk/desk'
import { workItemsParams } from '@/services/api/workItems'
import { askedFilters, filtered, grouped, noFilters, type NetworkRow } from '@/services/guild/networkBoard'

const row = (id: string, over: Partial<NetworkRow> = {}): NetworkRow =>
  ({ id, title: 'A task', bounty: '10', currency: 'ECU', status: 'open', host_registry: 'https://far', created_at: `2026-12-0${id.charCodeAt(0) - 96}`, ...over })

describe('what an address asks', () => {
  it('keeps what a read takes and leaves out the rest', () => {
    expect(askFromQuery({ q: '  plan ', min_amount: '2,5', max_amount: 'many', has_test: '1', no_bond: 'yes', sort: 'cheapest', order: 'x' }))
      .toEqual({ q: 'plan', min_amount: '2.5', has_test: '1' })
  })
  it('replaces the question and keeps the rest of the address', () => {
    expect(withAsk({ view: 'network', q: 'old', sort: 'due' }, { skill: 'translation' })).toEqual({ view: 'network', skill: 'translation' })
    expect(askParams({ q: 'a', has_test: '1', no_bond: '1' })).toEqual({ q: 'a', has_test: true, no_bond: true })
  })
  it('goes to the desk\'s list for the open tasks only', () => {
    const query = { q: 'plan', no_bond: '1', sort: 'amount', has_test: '1' }
    expect(workItemsParams(filtersFromQuery('board', query))).toMatchObject({ scope: 'board', q: 'plan', no_bond: true, sort: 'amount', has_test: true })
    expect(filtersFromQuery('my-work', query)).not.toHaveProperty('q')
  })
})

describe('the other registries\' rows', () => {
  const rows = [row('a', { title: 'Translate the terms', bounty: '40', deadline: '2027-03-03' }),
                row('b', { required_skills: ['Data checking', 'for-org:org-7'], stake_required: '5' }),
                row('c', { bounty: 25, deadline: '2027-03-02', poster_name: 'Terms Office' })]
  const ids = (ask: Record<string, string>) => {
    const f = { ...noFilters(), ...askedFilters(askFromQuery(ask)) }
    return grouped(filtered(rows, f, 0), [], new Map(), f.sort).flatMap((g) => g.rows).map((r) => r.id).join('')
  }
  it('are asked every word, a skill, the amount and the bond, and sorted as asked', () => {
    expect(ids({})).toBe('cba')
    expect(ids({ q: 'terms translate' })).toBe('a')
    expect(ids({ q: 'checking' })).toBe('b')
    expect(ids({ q: 'org-7' })).toBe('')
    expect(ids({ skill: 'data checking' })).toBe('b')
    expect(ids({ min_amount: '20', max_amount: '30' })).toBe('c')
    expect(ids({ no_bond: '1' })).toBe('ca')
    expect(ids({ sort: 'amount' })).toBe('acb')
    expect(ids({ sort: 'due' })).toBe('cab')
  })
})

describe('the bar', () => {
  const bar = (modelValue = {}) => mount(TaskSearch, { props: { modelValue } })
  const said = (w: ReturnType<typeof bar>) => w.emitted('update:modelValue')?.map((e) => e[0])
  it('says a button, a sorting and what was typed, each once', async () => {
    vi.useFakeTimers()
    const w = bar({ q: 'plan' })
    await w.get('[data-testid="ts-nobond"]').trigger('click')
    await w.get('[data-testid="ts-sort"]').setValue('due')
    await w.get('[data-testid="ts-q"]').setValue('spring plan')
    vi.advanceTimersByTime(500)
    expect(said(w)).toEqual([{ q: 'plan', no_bond: '1' }, { q: 'plan', sort: 'due' }, { q: 'spring plan' }])
    vi.useRealTimers()
  })
  it('follows the address and says nothing that is said already', async () => {
    const w = bar({ q: 'one' })
    await w.setProps({ modelValue: { q: 'two', min_amount: '3' } })
    expect((w.get('[data-testid="ts-q"]').element as HTMLInputElement).value).toBe('two')
    await w.get('[data-testid="ts-q"]').trigger('keydown.enter')
    expect(said(w)).toBeUndefined()
    await w.get('[data-testid="ts-more"]').trigger('click')
    expect((w.get('[data-testid="ts-min"]').element as HTMLInputElement).value).toBe('3')
  })
  it('hides the test button where this registry serves no tests', () => {
    expect(mount(TaskSearch, { props: { modelValue: {}, tests: false } }).find('[data-testid="ts-test"]').exists()).toBe(false)
  })
})
