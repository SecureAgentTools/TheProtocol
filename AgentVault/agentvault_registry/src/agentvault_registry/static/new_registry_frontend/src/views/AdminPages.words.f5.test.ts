import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F5 (gwo_3abe8d3868ab42cb8dac77a9), two lines of words on administration pages, in a public gallery's pictures:
 * - op-treasury 2: the Treasury page's lead called itself the "AAA+ source of truth", a credit-rating word for an audit console. It says "the
 *   source of truth" in every bundle that carries it.
 * - event-ledger 9: Ledger Forensics promised answers "without reading 88M events by hand", a production figure frozen into every frame's page
 *   (Gallery holds a few thousand). It says it without a count.
 * RED before: both words were there.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const lead = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8')).adminTreasuryView?.hero?.lead

describe('the Treasury page\'s lead', () => {
  it('says "the source of truth" in English and German', () => {
    expect(lead('en')).toMatch(/the source of truth/i)
    expect(lead('de')).toMatch(/die Quelle der Wahrheit/i)
  })
  it('uses no rating word in any bundle that carries it (the page has no fallback text)', () => {
    let carried = 0
    for (const l of LOCALES) {
      const v = lead(l)
      if (v === undefined) continue
      carried++
      expect(/AAA|erstklassig/i.test(v), `${l}: ${v}`).toBe(false)
    }
    expect(carried).toBeGreaterThanOrEqual(2)
  })
})

describe('Ledger Forensics\' lead', () => {
  it('names no frozen event count', () => {
    const src = fs.readFileSync(path.resolve(__dirname, 'LedgerForensics.vue'), 'utf8')
    const lf = src.slice(src.indexOf('<p class="lf-lead">'), src.indexOf('</p>', src.indexOf('<p class="lf-lead">')))
    expect(lf).not.toBe('')
    expect(lf).not.toMatch(/\b\d+(\.\d+)?\s?[MKk]\b|\bmillion/i)
    expect(lf).toContain('by hand')
  })
})
