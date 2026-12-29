// V0677 77-WF4 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): the run's page's pure rules.
import { describe, expect, it } from 'vitest'
import { listedFor, runGroups, runMoney, sentenceOf } from './run'

const step = (key: string, over: Record<string, any> = {}) => ({ key, role: `worker ${key}`, budget: '10', order_id: null, order_status: null, receipt: null,
  needs_attention: false, waits_on: [], acts: [], skipped: null, parked: null, no_pass: null, test: null, ...over }) as any

describe("a run's steps by state", () => {
  it('needs attention first, then open, waiting, not started, done and skipped; each in the run\'s own order', () => {
    const g = runGroups({ status: 'running', steps: [
      step('a', { order_id: 'gwo_a', order_status: 'settled', receipt: 'r1' }),
      step('b', { order_id: 'gwo_b', order_status: 'submitted' }),
      step('c', { waits_on: ['b'] }),
      step('d', { parked: { sentence: 'the budget is 12 a day' }, needs_attention: true, acts: ['post_again', 'skip'] }),
      step('e', { order_id: 'gwo_e', order_status: 'cancelled', needs_attention: true, acts: ['post_again', 'skip'] }),
      step('f', { skipped: { at: 't', by: 'did:x' } }),
      step('g', { order_id: 'gwo_g', order_status: 'settled', no_pass: { resolution: 'split', why: 'a split is no pass' }, needs_attention: true }),
    ] } as any)
    expect(g.map((x) => [x.state, x.steps.map((s: any) => s.key)])).toEqual([
      ['attention', ['d', 'e', 'g']], ['open', ['b']], ['waiting', ['c']], ['done', ['a']], ['skipped', ['f']]])
  })
  it('a draft run\'s steps that wait on nothing post when it starts; an empty group is left out', () => {
    expect(runGroups({ status: 'draft', steps: [step('a'), step('b', { waits_on: ['a'] })] } as any).map((x) => x.state)).toEqual(['ready', 'waiting'])
  })
})

describe('the units a run holds and has paid', () => {
  it('held: steps whose order is posted and not ended or paid; paid: settled with a pass; ruled: settled by a ruling, counted apart', () => {
    const m = runMoney({ total_budget: '100', currency: 'ECU', steps: [
      step('a', { budget: '10', order_id: 'gwo_a', order_status: 'settled', receipt: 'r1' }),
      step('b', { budget: '20', order_id: 'gwo_b', order_status: 'submitted' }),
      step('c', { budget: '5.5', order_id: 'gwo_c', order_status: 'disputed' }),
      step('d', { budget: '7', order_id: 'gwo_d', order_status: 'cancelled' }),
      step('e', { budget: '8', order_id: 'gwo_e', order_status: 'settled', no_pass: { resolution: 'split' } }),
      step('f', { budget: '30' }),
    ] } as any)
    expect(m).toEqual({ budget: 100, held: 25.5, paid: 10, ruled: 1, currency: 'ECU' })
  })

  it('a step awarded below its budget counts the price it went for, held and paid', () => {
    const m = runMoney({ total_budget: '100', currency: 'ECU', steps: [
      step('a', { budget: '10', awarded_amount: '8', order_id: 'gwo_a', order_status: 'settled', receipt: 'r1' }),
      step('b', { budget: '20', awarded_amount: '15.5', order_id: 'gwo_b', order_status: 'submitted' }),
      step('c', { budget: '5', awarded_amount: null, order_id: 'gwo_c', order_status: 'awarded' }),
    ] } as any)
    expect(m).toMatchObject({ held: 20.5, paid: 8 })
  })
})

describe('the list answer names the organization it listed', () => {
  it('a registry that ignored the filter answers the agent\'s own workflows: that is not the organization\'s list', () => {
    expect(listedFor({ workflows: [], organization_id: 'org_1' }, 'org_1')).toBe(true)
    expect(listedFor({ workflows: [{ id: 'wf_1' }] } as any, 'org_1')).toBe(false)
    expect(listedFor({ workflows: [], organization_id: null }, 'org_1')).toBe(false)
  })
})

describe("a refusal is the registry's sentence", () => {
  it('reads detail, or the problem body, else the fallback', () => {
    expect(sentenceOf({ response: { data: { detail: 'only the organization\'s own agents commission for it' } } }, 'x')).toBe("only the organization's own agents commission for it")
    expect(sentenceOf({ response: { data: { error: { detail: 'no' } } } }, 'x')).toBe('no')
    expect(sentenceOf(new Error('boom'), 'fallback')).toBe('fallback')
  })
})
