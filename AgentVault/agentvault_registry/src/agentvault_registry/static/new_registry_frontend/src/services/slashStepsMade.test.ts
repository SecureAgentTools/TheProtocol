/**
 * V0683 83-FF: the steps a slash already made, in words, as the registry answers them (`steps_made`).
 */
import { describe, expect, it } from 'vitest'
import { AxiosError } from 'axios'
import { decisionRefusal, stepLine, stepsTaken, type StepMade } from './slashStepsMade'

const AGENT = 'did:theprotocol:test:agent'
const step = (over: Partial<StepMade>): StepMade => ({
  source: 'liquid', agent_did: AGENT, amount: '0', unlocked: '0', penalty: '0', penalty_moved: '0', done: true,
  tx_id: null, at: null, ...over,
})

describe('the steps a slash already made', () => {
  it('keeps the steps that took something, as the registry counts them', () => {
    const bond = step({ source: 'bond', amount: '40' })
    const released = step({ source: 'stake', unlocked: '30', done: false })
    const penalty = step({ source: 'stake', penalty_moved: '3' })
    const nothing = step({ source: 'liquid' })
    expect(stepsTaken([bond, nothing, released, penalty])).toEqual([bond, released, penalty])
    expect(stepsTaken(null)).toEqual([])
    expect(stepsTaken(undefined)).toEqual([])
  })

  it('says each step in words, and names another agent of a cascade', () => {
    expect(stepLine(step({ source: 'bond', amount: '40' }), AGENT)).toBe('40 of the reputation bond, forfeited')
    expect(stepLine(step({ source: 'liquid', amount: '18' }), AGENT)).toBe('18 liquid units, moved to the treasury')
    expect(stepLine(step({ source: 'stake', unlocked: '30', amount: '27', penalty_moved: '3' }), AGENT)).toBe(
      '30 locked units released, 27 of them moved to the treasury, a penalty of 3 moved to the treasury')
    expect(stepLine(step({ source: 'stake', unlocked: '30', done: false }), AGENT)).toBe(
      '30 locked units released (its moves to the treasury are not all made yet)')
    expect(stepLine(step({ source: 'liquid', amount: '5', agent_did: 'did:theprotocol:test:child' }), AGENT)).toBe(
      '5 liquid units, moved to the treasury (did:theprotocol:test:child)')
  })

  it("reads a decision's refusal in the registry's words: `message`, else `detail`", () => {
    const refused = (data: unknown) => new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', undefined,
      undefined, { status: 409, statusText: '', data, headers: {}, config: {} } as any)
    expect(decisionRefusal(refused({ error: 'slash_steps_made', message: 'This slash already took 40.' })))
      .toBe('This slash already took 40.')
    expect(decisionRefusal(refused({ detail: 'running now' }))).toBe('running now')
    expect(decisionRefusal(refused({ error: 'x' }))).toBeNull()
    expect(decisionRefusal(new Error('network'))).toBeNull()
  })
})
