import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-DY: the link page's two new sentences (a link a newer mail replaced; too many tries from one network) are in
 * every locale bundle, translated (not the English), and the replaced one names where the removal is cancelled instead.
 * BASE (39efdda7c): neither key in any bundle.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)
const KEYS = ['deviceRemoval.link.replaced', 'deviceRemoval.link.limited']

describe("83-DY's texts in the locale bundles", () => {
  it('every locale holds each key, translated', () => {
    const en = bundle('en')
    const off: string[] = []
    for (const loc of LOCALES) {
      const b = bundle(loc)
      for (const k of KEYS) {
        const v = at(b, k)
        if (typeof v !== 'string' || !v.trim()) { off.push(`${loc} ${k} missing`); continue }
        if (loc !== 'en' && v === at(en, k)) off.push(`${loc} ${k} is the English`)
      }
    }
    expect(off).toEqual([])
  })

  it('the replaced sentence names the enrolled devices (Pocket) in every locale', () => {
    for (const loc of LOCALES) expect(String(at(bundle(loc), 'deviceRemoval.link.replaced')), loc).toContain('Pocket')
  })
})
