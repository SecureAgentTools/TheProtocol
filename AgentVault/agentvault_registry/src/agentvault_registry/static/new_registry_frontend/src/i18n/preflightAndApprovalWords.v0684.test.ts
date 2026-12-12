import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0684 83-EA: the words around an agent's announcement say what the desk does with it. Reading an announcement grants
 * nothing (the desk records no preview for it, and the confirmation that follows has its own wait), so no bundle says
 * that reading one now answers the confirmation sooner or that reading time counts. The room's approval card speaks every
 * locale: its words are in all nine bundles, translated, each with the placeholders the English names.
 * RED on fe0bba062 (BASE): the first, second and fourth tests (the third is the control).
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)
const desk = readFileSync(resolve(__dirname, '../components/cockpit/DecisionQueue.vue'), 'utf8')

/** Each locale's words for "sooner" and "reading time" (the claims the words must not make). */
const CLAIMS: Record<string, string[]> = {
  en: ['sooner', 'reading time', 'faster'],
  de: ['schneller', 'Lesezeit'],
  es: ['antes a la', 'tiempo de lectura'],
  fr: ['plus tôt', 'temps de lecture'],
  pt: ['mais cedo', 'tempo de leitura'],
  ru: ['быстрее', 'время чтения'],
  ja: ['より早く', '読了時間'],
  ko: ['더 빨리', '읽은 시간'],
  zh: ['更快', '阅读时间'],
}
const STRIP = ['cockpit.preflight.note', 'cockpit.preflight.diverged']
const APPROVAL = ['approvalAsks', 'approvalWhere', 'approvalApproved', 'approvalDenied', 'approvalBy', 'approvalOwner',
  'approvalApprover', 'approvalPending', 'approvalUsed', 'approvalWithdrawn'].map(k => `ourstate.card.${k}`)
const placeholders = (s: string) => (s.match(/\{\w+\}/g) || []).sort()

describe("the announcement strip's words", () => {
  it('claim no sooner answer and no reading time, in any locale', () => {
    const off: string[] = []
    for (const loc of LOCALES) {
      const b = bundle(loc)
      for (const k of STRIP) {
        const v = String(at(b, k) ?? '')
        if (!v.trim()) { off.push(`${loc} ${k} missing`); continue }
        for (const claim of CLAIMS[loc]) if (v.toLowerCase().includes(claim.toLowerCase())) off.push(`${loc} ${k}: "${claim}"`)
      }
    }
    expect(off).toEqual([])
  })

  it('say that an announcement cannot be approved and shortens no wait, and the desk falls back to the same words', () => {
    const en = bundle('en')
    expect(at(en, 'cockpit.preflight.note')).toContain('none of them can be approved')
    expect(at(en, 'cockpit.preflight.note')).toContain('does not shorten the wait')
    for (const k of STRIP) expect(desk, k).toContain(`'${at(en, k)}'`)
  })

  it('are translated in every locale (the control)', () => {
    const en = bundle('en')
    for (const loc of LOCALES.filter(l => l !== 'en')) {
      for (const k of STRIP) expect(at(bundle(loc), k), `${loc} ${k}`).not.toBe(at(en, k))
    }
  })
})

describe("the room's approval card", () => {
  it('has its words in every locale, translated, with the placeholders the English names', () => {
    const en = bundle('en')
    const off: string[] = []
    for (const loc of LOCALES) {
      const b = bundle(loc)
      for (const k of APPROVAL) {
        const v = at(b, k)
        if (typeof v !== 'string' || !v.trim()) { off.push(`${loc} ${k} missing`); continue }
        if (loc !== 'en' && v.toLowerCase() === String(at(en, k)).toLowerCase()) off.push(`${loc} ${k} is the English`)
        if (placeholders(v).join() !== placeholders(String(at(en, k))).join()) off.push(`${loc} ${k} placeholders`)
      }
    }
    expect(off).toEqual([])
  })
})
