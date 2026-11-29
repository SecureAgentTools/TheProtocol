import { describe, expect, it } from 'vitest'
import { modelUsageLine, readModelUsage } from './modelUsage'

// the fallback text with its parameters filled in, as the app's tp() does when a bundle has no such key
const tp = (_k: string, fb: string, p: Record<string, unknown>) => fb.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))

describe('the model usage a Guild worker reported', () => {
  it('reads the registry shape and writes one line beside the bounty', () => {
    const u = readModelUsage({ amount: 2.4, unit: 'million', model: 'Claude Sonnet 5.5', effort: 'xhigh' })
    expect(u).toEqual({ amount: 2.4, unit: 'million', model: 'Claude Sonnet 5.5', effort: 'xhigh' })
    expect(modelUsageLine(u!, tp, 'en')).toBe('Model usage 2.4 million · Claude Sonnet 5.5, xhigh effort')
    expect(modelUsageLine(u!, tp, 'de')).toBe('Model usage 2,4 million · Claude Sonnet 5.5, xhigh effort')
  })

  it('leaves the effort out when none was given', () => {
    const u = readModelUsage({ amount: 3, unit: 'percent of a weekly plan', model: 'Claude Opus 5.5' })
    expect(modelUsageLine(u!, tp, 'en')).toBe('Model usage 3 percent of a weekly plan · Claude Opus 5.5')
  })

  it('shows nothing for no report or for anything that is not one', () => {
    for (const v of [null, undefined, '2.4 million', [], {}, { amount: 0, unit: 'million', model: 'm' },
      { amount: 'lots', unit: 'million', model: 'm' }, { amount: 1, unit: 'tokens', model: 'm' }, { amount: 1, unit: 'million' }]) {
      expect(readModelUsage(v)).toBeNull()
    }
  })

  it('drops an effort the registry does not know rather than showing it', () => {
    expect(readModelUsage({ amount: 1, unit: 'million', model: 'm', effort: 'turbo' })?.effort).toBeNull()
  })
})
