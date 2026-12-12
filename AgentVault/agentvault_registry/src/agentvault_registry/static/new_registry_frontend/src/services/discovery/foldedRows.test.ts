import { describe, it, expect } from 'vitest'
import { narrowingFilters, foldedRowMeets, foldRows } from './foldedRows'

/**
 * V0684 83-PF: while a Discover filter narrows the list, no row is appended that the filter did not select; a row from
 * another registry (the cross-currency rescue) or the federated index shows only when it meets the filter. With no
 * filter on, the list is as before. BASE (fe0bba062): the module is new (the view appended both sources unfiltered).
 */

/** The request as Discover builds it with nothing chosen (buildDiscoverParams). */
const NONE = {
  q: '', origins: [] as string[], pricing: '', tag: '', verified_only: false, active_24h: false, bonded_only: false,
  include_unbonded: undefined, answerable_only: undefined, quantum: undefined, physical: undefined, compute: undefined,
  sort: 'relevance', limit: 30, offset: 0,
}
const ask = (over: Record<string, unknown>) => ({ ...NONE, ...over })

/** A rescue row as discover lists it, and an index entry with the row Discover makes of it. */
const rescue = (did: string, origin: string, bonded = true) => ({ did, agent_did: did, originRegistry: origin, is_bonded: bonded })
const entry = (did: string, source: string, bonded: boolean) => ({ did, source, bond: { status: bonded ? 'locked' : 'none', isBonded: bonded } })
const toRow = (e: any) => ({ did: e.did, agent_did: e.did, origin_registry_name: e.source, is_local: false, is_bonded: !!e.bond?.isBonded, __index: true })

describe('which request parameters narrow the list', () => {
  it('nothing chosen narrows nothing', () => {
    expect(narrowingFilters(NONE)).toEqual([])
  })

  it('each filter Discover sends narrows it, the search included', () => {
    const each: Record<string, unknown> = {
      q: 'robot', origins: ['ASIA'], pricing: 'paid', tag: 'vision', verified_only: true, active_24h: true, bonded_only: true,
      answerable_only: true, quantum: { quantum_only: 'true' }, physical: { physical_only: 'true' }, compute: { compute_only: 'true' },
    }
    for (const [k, v] of Object.entries(each)) expect(narrowingFilters(ask({ [k]: v })), k).toEqual([k])
  })

  it('ordering, paging and widening to agents without a bond narrow nothing', () => {
    expect(narrowingFilters(ask({ sort: 'newest', limit: 60, offset: 30, include_unbonded: true }))).toEqual([])
  })

  it('a filter the request gains later narrows too, so the folded rows stay out until a rule answers it', () => {
    expect(narrowingFilters(ask({ some_new_filter: 'x' }))).toEqual(['some_new_filter'])
    expect(foldedRowMeets(rescue('did:a', 'ASIA'), ask({ some_new_filter: 'x' }))).toBe(false)
  })

  it('a filter group with nothing set inside narrows nothing; one part set narrows', () => {
    expect(narrowingFilters(ask({ physical: { physical_only: '', physical_site: '  ' } }))).toEqual([])
    expect(narrowingFilters(ask({ physical: { physical_only: '', physical_site: 'hall-3' } }))).toEqual(['physical'])
  })
})

describe('whether a folded row meets the filters', () => {
  it('with no filter on, every folded row meets them (the list as before)', () => {
    expect(foldedRowMeets(rescue('did:a', 'ASIA', false), NONE)).toBe(true)
    expect(foldedRowMeets(toRow(entry('did:b', 'rosa', false)), NONE)).toBe(true)
  })

  it('a registry picked: a row from it meets (any case), a row from another does not', () => {
    const picked = ask({ origins: ['Asia'] })
    expect(foldedRowMeets(rescue('did:a', 'ASIA'), picked)).toBe(true)
    expect(foldedRowMeets(toRow(entry('did:b', 'asia', true)), picked)).toBe(true)
    expect(foldedRowMeets(rescue('did:c', 'Rosa'), picked)).toBe(false)
    expect(foldedRowMeets(toRow(entry('did:d', 'nila', true)), picked)).toBe(false)
  })

  it('this registry alone: no folded row meets it (each is another registry\'s)', () => {
    const local = ask({ origins: ['local'] })
    expect(foldedRowMeets(rescue('did:a', 'ASIA'), local)).toBe(false)
    expect(foldedRowMeets(toRow(entry('did:b', 'rosa', true)), local)).toBe(false)
  })

  it('"other registries" with none picked: every folded row from another registry meets it; a row naming no registry does not', () => {
    const others = ask({ origins: ['ASIA', 'Rosa'] })
    const scope = { everyOtherRegistry: true }
    expect(foldedRowMeets(toRow(entry('did:b', 'unmirrored-frame', true)), others, scope)).toBe(true)
    expect(foldedRowMeets(toRow(entry('did:b', 'unmirrored-frame', true)), others), 'without the scope: only the listed ones').toBe(false)
    expect(foldedRowMeets({ did: 'did:l', originRegistry: null, is_bonded: true }, others, scope)).toBe(false)
    expect(foldedRowMeets({ did: 'did:l', is_local: true, origin_registry_name: 'EU', is_bonded: true }, others, scope)).toBe(false)
  })

  it('bonded only: a bonded row meets it, one without a bond does not', () => {
    expect(foldedRowMeets(rescue('did:a', 'ASIA', true), ask({ bonded_only: true }))).toBe(true)
    expect(foldedRowMeets(rescue('did:a', 'ASIA', false), ask({ bonded_only: true }))).toBe(false)
  })

  it('the machine and compute filters, and every other filter, keep a folded row out', () => {
    const row = rescue('did:a', 'ASIA', true)
    for (const over of [{ physical: { physical_only: 'true' } }, { compute: { compute_only: 'true' } }, { quantum: { quantum_only: 'true' } },
      { pricing: 'free' }, { tag: 'vision' }, { verified_only: true }, { active_24h: true }, { answerable_only: true }, { q: 'robot' }]) {
      expect(foldedRowMeets(row, ask(over)), JSON.stringify(over)).toBe(false)
      expect(foldedRowMeets(toRow(entry('did:b', 'rosa', true)), ask(over)), JSON.stringify(over)).toBe(false)
    }
  })
})

describe('the folded rows of a list', () => {
  const page = [{ did: 'did:p1' }, { did: 'did:shared' }]
  const foreign = [rescue('did:shared', 'ASIA'), rescue('did:f1', 'ASIA'), rescue('did:f2', 'Rosa', false)]
  const index = [entry('did:p1', 'asia', true), entry('did:f1', 'asia', true), entry('did:i1', 'rosa', true), entry('did:i2', 'nila', true),
    entry('did:u1', 'rosa', false), entry('did:u2', 'nila', false)]
  const fold = (params: Record<string, unknown>, extra: Record<string, unknown> = {}) =>
    foldRows({ page, foreign, index, includeUnbonded: false, params, toRow, ...extra })
  const dids = (rows: any[]) => rows.map((r) => r.did)

  it('control, no filter on: the rescue minus the page, the index rows held nowhere here and bonded, the rest withheld', () => {
    const f = fold(NONE)
    expect(dids(f.foreign)).toEqual(['did:f1', 'did:f2'])
    expect(dids(f.index)).toEqual(['did:i1', 'did:i2'])
    expect(f.withheld).toBe(2)
    const wide = fold(NONE, { includeUnbonded: true })
    expect(dids(wide.index)).toEqual(['did:i1', 'did:i2', 'did:u1', 'did:u2'])
    expect(wide.withheld).toBe(0)
  })

  it('the machine filter on, nothing typed: nothing is appended and nothing is offered as withheld', () => {
    const f = fold(ask({ physical: { physical_only: 'true' } }))
    expect(f.foreign).toEqual([])
    expect(f.index).toEqual([])
    expect(f.withheld).toBe(0)
  })

  it('the compute filter on: the same', () => {
    const f = fold(ask({ compute: { compute_only: 'true', compute_hardware_class: 'gpu' } }))
    expect([f.foreign.length, f.index.length, f.withheld]).toEqual([0, 0, 0])
  })

  it('one registry picked: only its rows are appended, and only its rows count as withheld', () => {
    const f = fold(ask({ origins: ['Rosa'] }))
    expect(dids(f.foreign)).toEqual(['did:f2'])
    expect(dids(f.index)).toEqual(['did:i1'])
    expect(f.withheld).toBe(1)
  })

  it('bonded only: the rescue row without a bond stays out, and nothing is offered as withheld', () => {
    const f = fold(ask({ bonded_only: true }))
    expect(dids(f.foreign)).toEqual(['did:f1'])
    expect(dids(f.index)).toEqual(['did:i1', 'did:i2'])
    expect(f.withheld).toBe(0)
  })

  it('a row the rescue holds is never folded in from the index, even when the rescue row stays out', () => {
    const f = fold(ask({ origins: ['asia'] }), { foreign: [rescue('did:i1', 'Rosa')] })
    expect(dids(f.index)).not.toContain('did:i1')
  })
})
