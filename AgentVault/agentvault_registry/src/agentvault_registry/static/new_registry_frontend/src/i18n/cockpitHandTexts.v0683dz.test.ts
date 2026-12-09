import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-DZ: the decision card's hand line and the desk's "not shown" are in every locale bundle, translated (not the
 * English), as the money decision's lines around them are: one English line among translated ones reads as a different
 * kind of fact. BASE (6d407e59a): the hand line in English only, "not shown" in no bundle.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)
const KEYS = ['cockpit.shown.hand', 'cockpit.decide.lineNotShown']
const NEIGHBOURS = ['cockpit.shown.agent', 'cockpit.shown.counterparty', 'cockpit.shown.mandate', 'cockpit.decide.changed']

describe("83-DZ's texts in the locale bundles", () => {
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

  it('the lines around them are translated in every locale too (the control)', () => {
    const en = bundle('en')
    for (const loc of LOCALES.filter(l => l !== 'en')) {
      for (const k of NEIGHBOURS) expect(at(bundle(loc), k), `${loc} ${k}`).not.toBe(at(en, k))
    }
  })
})
