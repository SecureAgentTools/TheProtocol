import { describe, expect, it } from 'vitest'
import de from './locales/de.json'

/**
 * V0687 87-FP: the re-acceptance window speaks to the person as "du" in every sentence. bodyNoDate said "Sie" (a person saw it when
 * the registry named no day), every other sentence of the window said "du".
 */
const FORMAL = /\b(Sie|Ihr|Ihre|Ihren|Ihrem|Ihrer|Ihres|Ihnen)\b|\b(lesen|akzeptieren|entscheiden|laden|versuchen)\s+Sie\b/

function strings(o: any, path = ''): Array<[string, string]> {
  return Object.entries(o).flatMap(([k, v]) => typeof v === 'string' ? [[`${path}${k}`, v] as [string, string]] : strings(v, `${path}${k}.`))
}

describe('legalReconsent (de)', () => {
  const all = strings((de as any).legalReconsent)
  it('the sentences are found, so a reader that finds none cannot pass', () => {
    expect(all.length).toBeGreaterThanOrEqual(14)
    expect(all.map(([k]) => k)).toContain('bodyNoDate')
  })
  it('no sentence of the window uses the formal address', () => {
    expect(all.filter(([, v]) => FORMAL.test(v)).map(([k]) => k)).toEqual([])
  })
  it('control: the formal form the reader looks for is found where it is', () => {
    expect(FORMAL.test('Bitte lesen Sie, was sich geändert hat')).toBe(true)
    expect(FORMAL.test('Ihre Zustimmung')).toBe(true)
    expect(FORMAL.test('Bitte lies, was sich geändert hat')).toBe(false)
  })
})
