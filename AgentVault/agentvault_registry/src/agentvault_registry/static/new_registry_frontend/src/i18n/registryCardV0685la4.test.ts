// V0685 85-LA4: the two strings the registry card window gained are in all nine bundles and translated (the fold's label carries its count slot;
// the coordinates row's label is a word of its own), and the card's own reference lines have their English text in the bundle.
import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import de from './locales/de.json'
import es from './locales/es.json'
import fr from './locales/fr.json'
import ja from './locales/ja.json'
import ko from './locales/ko.json'
import pt from './locales/pt.json'
import ru from './locales/ru.json'
import zh from './locales/zh.json'

const BUNDLES: Record<string, any> = { en, de, es, fr, ja, ko, pt, ru, zh }

describe('the registry card window\'s new strings, in nine languages', () => {
  it.each(Object.keys(BUNDLES))('%s has the fold label with its count slot and the coordinates label', (l) => {
    const rc = BUNDLES[l].registryCardView
    expect(typeof rc.showEmpty, l).toBe('string')
    expect(rc.showEmpty, l).toContain('{n}')
    expect(typeof rc.fields.operator_coordinates, l).toBe('string')
    expect(rc.fields.operator_coordinates.length, l).toBeGreaterThan(1)
  })

  it.each(Object.keys(BUNDLES).filter((l) => l !== 'en'))('%s is translated, not the English text', (l) => {
    const rc = BUNDLES[l].registryCardView
    expect(rc.showEmpty, l).not.toBe(en.registryCardView.showEmpty)
    expect(rc.fields.operator_coordinates, l).not.toBe(en.registryCardView.fields.operator_coordinates)
  })

  it('the English reference lines say which certificate covers the act', () => {
    const r = (en as any).sovereignRegistryCard.regulation
    expect(r.coveredBy).toBe('Covered by certificate {id}')
    expect(r.coveredByDemo).toBe('Covered by certificate {id}, demonstration')
    // the keys the removed per-act certificate box read are gone, so no bundle carries a string nothing reads
    for (const k of ['sameCertificate', 'scope', 'until', 'demoHoldingNote2']) expect(r[k], k).toBeUndefined()
  })
})
