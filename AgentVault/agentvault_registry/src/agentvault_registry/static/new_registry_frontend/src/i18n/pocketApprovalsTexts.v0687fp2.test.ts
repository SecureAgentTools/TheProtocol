import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0687 87-FP2: the new texts of Pocket's Approvals and of the waiting panel are in every locale bundle, translated (not the
 * English), with the placeholders the views fill; and the German door sentence is a sentence that names the tab by the German
 * bundle's own name for it. BASE (cbf2f5eb0): none of the five keys in any bundle; the first German draft read "„Offen“ zählt
 * insgesamt {n} wartende.", which has no verb and is not a sentence.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)
const KEYS: Record<string, string | null> = {
  'pocket.approvals.enrolledDone': null,
  'pocket.approvals.emptyHere': null,
  'pocket.approvals.needsYouWaiting': '{n}',
  'pocket.approvals.openNeedsYou': null,
  'ourstate.approvals.notWaitingNamed': '{title}',
}

describe("87-FP2's texts in the locale bundles", () => {
  it('every locale holds each key, translated, with the placeholder the view fills', () => {
    const en = bundle('en')
    const off: string[] = []
    for (const loc of LOCALES) {
      const b = bundle(loc)
      for (const [k, ph] of Object.entries(KEYS)) {
        const v = at(b, k)
        if (typeof v !== 'string' || !v.trim()) { off.push(`${loc} ${k} missing`); continue }
        if (loc !== 'en' && v === at(en, k)) off.push(`${loc} ${k} is the English`)
        if (ph && !v.includes(ph)) off.push(`${loc} ${k} lacks ${ph}`)
      }
    }
    expect(off).toEqual([])
  })

  it("the German door sentence has a verb and names the tab as the German bundle names it", () => {
    const de = bundle('de')
    const tab = at(de, 'pocket.tabs.needsYou')
    const said = at(de, 'pocket.approvals.needsYouWaiting')
    expect(said).toBe(`Unter „${tab}“ warten insgesamt {n}.`)
    expect(said).toMatch(/\bwarten\b/)
    expect(at(de, 'pocket.approvals.openNeedsYou')).toBe(`„${tab}“ öffnen`)
  })
})
