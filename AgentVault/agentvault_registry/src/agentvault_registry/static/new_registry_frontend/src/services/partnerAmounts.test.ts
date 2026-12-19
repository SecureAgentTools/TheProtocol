// V0686 86-TP: the exact decimal arithmetic behind the partners page. A ledger's amount is a decimal STRING (a Python Decimal can
// print "0E-18" or "5E+3"); a float turns 21.2 x 3 into 63.599999999999994. A value that could not be read stays null all the way
// to the page, which says "not read": it is never 0.
import { describe, expect, it } from 'vitest'
import { decToString, formatDec, parseDec, percentOf, subDec } from './partnerAmounts'

describe('reading an amount', () => {
  it('reads plain, signed, fractional and exponent forms exactly', () => {
    expect(decToString(parseDec('13'))).toBe('13')
    expect(decToString(parseDec('0.5'))).toBe('0.5')
    expect(decToString(parseDec('-0.125'))).toBe('-0.125')
    expect(decToString(parseDec('5E+3'))).toBe('5000')
    expect(decToString(parseDec('0E-18'))).toBe('0')
    expect(decToString(parseDec('1.5e-2'))).toBe('0.015')
    expect(decToString(parseDec(' 7 '))).toBe('7')
    expect(decToString(parseDec(4.25))).toBe('4.25')
    expect(decToString(parseDec('123456789012345678901234567890.123456789012345678'))).toBe('123456789012345678901234567890.123456789012345678')
  })
  it('a value that is not an amount is null, never 0', () => {
    for (const bad of [null, undefined, '', ' ', 'abc', '1,5', '1.2.3', 'NaN', 'Infinity', NaN, Infinity, {}, [], true, '1e99999']) {
      expect(parseDec(bad as any), String(bad)).toBeNull()
    }
  })
})

describe('arithmetic that does not drift', () => {
  it('subtracts exactly: 0.3 - 0.1 is 0.2, not 0.19999999999999998', () => {
    expect(decToString(subDec(parseDec('0.3'), parseDec('0.1')))).toBe('0.2')
  })
  it('a part of a cap is exact: 21.2 percent of 3 and 20 percent of 50 percent of 3000', () => {
    expect(decToString(percentOf(parseDec('3'), parseDec('21.2')))).toBe('0.636')
    const work = percentOf(parseDec('3000'), parseDec('50'))
    expect(decToString(work)).toBe('1500')
    expect(decToString(percentOf(work, parseDec('20')))).toBe('300')
    expect(decToString(percentOf(parseDec('0.5'), parseDec('50')))).toBe('0.25')
  })
  it('null passes through every operation: an unread number never becomes a part or a difference', () => {
    expect(subDec(null, parseDec('1'))).toBeNull()
    expect(subDec(parseDec('1'), null)).toBeNull()
    expect(percentOf(null, parseDec('50'))).toBeNull()
    expect(percentOf(parseDec('100'), null)).toBeNull()
    expect(decToString(null)).toBeNull()
    expect(formatDec(null, 'en')).toBeNull()
  })
})

describe('the reader\'s number format', () => {
  it('uses the locale\'s grouping and decimal mark and keeps every digit', () => {
    expect(formatDec(parseDec('4864.5'), 'en')).toBe('4,864.5')
    expect(formatDec(parseDec('4864.5'), 'de')).toBe('4.864,5')
    expect(formatDec(parseDec('0.123456789012345678'), 'en')).toBe('0.123456789012345678')
    expect(formatDec(parseDec('3000'), 'ja')).toBe('3,000')
  })
  it('an unknown locale falls back to a readable number', () => {
    expect(formatDec(parseDec('1234.5'), 'not-a-locale-tag-@@')).toMatch(/1.?234[.,]5/)
  })
})
