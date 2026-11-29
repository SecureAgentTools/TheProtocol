// V0677 77-TR1: a sentence with parts the template draws (bold, links) stays one translatable sentence.
import { describe, it, expect } from 'vitest'
import { mark, splitMarks } from './i18nMarks'

describe('i18nMarks', () => {
  it('splits an English sentence at its marks, in order', () => {
    const s = `Records are ${mark('retained')} for 10 years: see ${mark('privacy')}.`
    expect(splitMarks(s)).toEqual([
      { mark: null, text: 'Records are ' },
      { mark: 'retained', text: '' },
      { mark: null, text: ' for 10 years: see ' },
      { mark: 'privacy', text: '' },
      { mark: null, text: '.' },
    ])
  })

  it('follows the order a translation puts the parts in', () => {
    const s = `${mark('privacy')} und ${mark('terms')}: Aufzeichnungen werden ${mark('retained')}.`
    expect(splitMarks(s).filter(p => p.mark).map(p => p.mark)).toEqual(['privacy', 'terms', 'retained'])
  })

  it('returns a sentence without marks whole, and nothing for an empty one', () => {
    expect(splitMarks('No parts here.')).toEqual([{ mark: null, text: 'No parts here.' }])
    expect(splitMarks('')).toEqual([])
  })

  it('leaves braces a translator typed as text (only the invisible marks split)', () => {
    expect(splitMarks('Kept {retained} for 10 years')).toEqual([{ mark: null, text: 'Kept {retained} for 10 years' }])
  })
})
