/**
 * V0683 83-DZ: an announcement read against its ask. An amount the agent wrote another way is the ask's own; any other
 * difference in an amount written as text is one, never hidden by a float or a pattern (an amount sent as a JSON number
 * has been read as a float before any of this runs); whatever an agent sends is read as text, in time linear in its
 * size.
 */
import { describe, expect, it } from 'vitest'
import { announcedOver, sameAmount, statedText } from './announced'

describe('one amount written two ways', () => {
  it.each([
    ['12', '12'], ['12', '12.0'], ['012.50', '12.5'], ['+12', '12'], ['-0', '0'], ['0.000', '0'], [' 12 ', '12'],
    ['00', '0'], ['-12.10', '-12.1'],
  ])('reads %j and %j as the same', (a, b) => {
    expect(sameAmount(a, b)).toBe(true)
    expect(sameAmount(b, a)).toBe(true)
  })

  it.each([
    ['12.5', '12'], ['112', '12'], ['1.01', '1.1'], ['10', '1'], ['-12', '12'], ['12', '12.000000000000000001'],
    ['1e3', '1000'], ['.5', '0.5'], ['12', '12 ECU'], ['', '0'], ['0x10', '16'], ['-0.5', '0.5'], ['-0.10', '0.1'],
  ])('reads %j and %j as different', (a, b) => {
    expect(sameAmount(a, b)).toBe(false)
    expect(sameAmount(b, a)).toBe(false)
  })

  it('compares an amount longer than any amount as written, at once', () => {
    const long = '1.' + '0'.repeat(100_000) + '1'
    // built whole before the clock starts, as an agent's text arrives (off the wire, in one piece)
    const longUnit = JSON.parse(JSON.stringify('a1'.repeat(4_000_000)))
    const started = performance.now()
    expect(sameAmount(long, '1')).toBe(false)
    expect(sameAmount('1', long)).toBe(false)
    expect(sameAmount(long, long)).toBe(true)
    expect(announcedOver({ amount: '1', currency: 'ECU' }, { amount: long })).toEqual({ amount: long, currency: 'ECU' })
    expect(announcedOver({ amount: '1', currency: 'ECU' }, { currency: longUnit })).toEqual({ amount: '1', currency: longUnit })
    // 64 characters are read as an amount, 65 are not
    expect(sameAmount('1.' + '0'.repeat(62), '1')).toBe(true)
    expect(sameAmount('1.' + '0'.repeat(63), '1')).toBe(false)
    expect(performance.now() - started).toBeLessThan(250)
  })
})

describe('what an agent stated, as text', () => {
  it.each([
    ['ECU', 'ECU'], [12.5, '12.5'], [0, '0'], [false, 'false'],
    [JSON.parse('{"toString": 1}'), '{"toString":1}'], [JSON.parse('[1, "a"]'), '[1,"a"]'],
  ])('reads %j as %j', (v, text) => {
    expect(statedText(v)).toBe(text)
  })

  it('reads a list or an object nested very deep as its text, or as its bare shape where the engine cannot write it out', () => {
    // whether an engine can write out this depth is the engine's own (V8 before 13.8 cannot): either answer is text
    const depth = 100_000
    const list = '['.repeat(depth) + ']'.repeat(depth)
    const object = '{"a":'.repeat(depth) + '1' + '}'.repeat(depth)
    expect(['[…]', list]).toContain(statedText(JSON.parse(list)))
    expect(['{…}', object]).toContain(statedText(JSON.parse(object)))
  })
})

describe('the ask as an announcement describes it', () => {
  const ASK = { verb: 'contracts.engage', amount: '12', currency: 'ECU', counterparty_did: null, agent_did: 'did:a' }

  it('keeps the ask where the announcement says nothing', () => {
    expect(announcedOver(ASK, { verb: null, amount: null, currency: '', counterparty_did: undefined })).toEqual(ASK)
  })

  it("takes the ask's own amount and unit where the announcement wrote them another way", () => {
    expect(announcedOver(ASK, { amount: '012.00', currency: ' ecu' })).toEqual(ASK)
    expect(announcedOver({ ...ASK, amount: 12.5 }, { amount: '12.50' })).toEqual({ ...ASK, amount: 12.5 })
  })

  it('reads a unit as the ask\'s only when, trimmed, it differs in the case of letters a to z alone', () => {
    expect(announcedOver({ ...ASK, currency: 'SOL' }, { currency: 'sol' })).toEqual({ ...ASK, currency: 'SOL' })
    expect(announcedOver({ ...ASK, currency: 'ECU' }, { currency: '\u3000ecu\ufeff' })).toEqual(ASK)
    expect(announcedOver({ ...ASK, currency: 'SOL' }, { currency: '\u017fol' })).toEqual({ ...ASK, currency: '\u017fol' })
    expect(announcedOver({ ...ASK, currency: 'SS' }, { currency: '\u00df' })).toEqual({ ...ASK, currency: '\u00df' })
    expect(announcedOver({ ...ASK, currency: 'KRW' }, { currency: '\u212aRW' })).toEqual({ ...ASK, currency: '\u212aRW' })
    expect(announcedOver({ ...ASK, currency: 'AZ' }, { currency: 'az' })).toEqual({ ...ASK, currency: 'AZ' })
    expect(announcedOver({ ...ASK, currency: 'A@' }, { currency: 'a`' })).toEqual({ ...ASK, currency: 'a`' })
    expect(announcedOver({ ...ASK, currency: 'A[' }, { currency: 'a{' })).toEqual({ ...ASK, currency: 'a{' })
    expect(announcedOver({ ...ASK, currency: 'ECU' }, { currency: 'ECUX' })).toEqual({ ...ASK, currency: 'ECUX' })
    expect(announcedOver({ ...ASK, currency: 'ECUX' }, { currency: 'ecu' })).toEqual({ ...ASK, currency: 'ecu' })
  })

  it('puts over the ask what the announcement stated, as text', () => {
    expect(announcedOver(ASK, { amount: '13', currency: 'AVT', counterparty_did: JSON.parse('{"toString": 1}') }))
      .toEqual({ ...ASK, amount: '13', currency: 'AVT', counterparty_did: '{"toString":1}' })
  })

  it('reads no announcement as none', () => {
    expect(announcedOver(ASK, null)).toBeNull()
    expect(announcedOver(ASK, undefined)).toBeNull()
  })
})
