import { describe, expect, it } from 'vitest'
import { oneStop } from './sentence'

describe('a sentence that ends in a short date', () => {
  it('keeps one full stop, and leaves the rest as written', () => {
    expect(oneStop('Warten Sie bis 1. Jan..')).toBe('Warten Sie bis 1. Jan.')
    expect(oneStop('Choose one, or wait until Jan 1.')).toBe('Choose one, or wait until Jan 1.')
    expect(oneStop('Reading...')).toBe('Reading...')
    expect(oneStop('没有。')).toBe('没有。')
  })
})
