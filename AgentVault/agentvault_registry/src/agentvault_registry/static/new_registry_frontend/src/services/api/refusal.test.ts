import { describe, it, expect } from 'vitest'
import { refusalMessage, serverRefusal } from './refusal'

/** V0683 83-DW: a refusal whose detail is an object reaches the registry's clients as JSON text; a screen says its
 *  message. BASE (5ef959c5a): the screens printed the text as it came, braces and all. */
const answer = (status: number, detail: unknown) => ({ message: `Request failed with status code ${status}`,
  response: { status, data: { detail, error: { detail } } } })

describe('what a refusal says', () => {
  it("an object's message, whether it came as an object or as JSON text", () => {
    const obj = { error: 'not_deniable', message: 'This prompt cannot be declined.' }
    expect(refusalMessage(answer(409, JSON.stringify(obj)))).toBe('This prompt cannot be declined.')
    expect(refusalMessage(answer(409, obj))).toBe('This prompt cannot be declined.')
    expect(serverRefusal(answer(409, JSON.stringify(obj))).error).toBe('not_deniable')
  })
  it('a sentence as it came', () => {
    expect(refusalMessage(answer(404, 'Device not found'))).toBe('Device not found')
    expect(serverRefusal(answer(404, 'Device not found'))).toEqual({})
  })
  it('an object with no message: the fallback, never the braces', () => {
    const said = refusalMessage(answer(403, JSON.stringify({ error: 'device_required' })), 'Not accepted.')
    expect(said).toBe('Not accepted.')
    expect(said).not.toContain('{')
  })
  it('no answer at all: the request\'s own words, else the fallback', () => {
    expect(refusalMessage(new Error('Network Error'), 'Not sent.')).toBe('Network Error')
    expect(refusalMessage({}, 'Not sent.')).toBe('Not sent.')
  })
})
