import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-DW: the texts of a removal's prompts and of the notice mail's cancel page are in every locale bundle, each
 * with the placeholders its English has; the step-up dialog's own texts stay where that dialog is translated (English
 * and German, the other bundles fall back to English for the whole dialog).
 * BASE (4b8942a6a): none of these keys.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)

const EVERY = [
  'cockpit.decide.matchCodeRemovalLabel', 'cockpit.decide.matchCodeRemovalNeeded', 'cockpit.decide.matchCodeRemovalWrong',
  'cockpit.decide.matchCodeRemovalRefused', 'cockpit.decide.notDeniable', 'deviceRemoval.alreadyDone',
  ...['tagline', 'title', 'lead', 'missing', 'confirm', 'working', 'done', 'next', 'spent', 'signIn'].map((k) => `deviceRemoval.link.${k}`),
]
const PLACEHOLDERS: Record<string, string[]> = {
  'cockpit.decide.matchCodeRemovalWrong': ['{n}'],
  'deviceRemoval.link.done': ['{names}'],
}

describe("a removal's texts in the locale bundles", () => {
  it('every locale holds each key, with the placeholders the English has', () => {
    const missing: string[] = []
    for (const loc of LOCALES) {
      const b = bundle(loc)
      for (const k of EVERY) {
        const v = at(b, k)
        if (typeof v !== 'string' || !v.trim()) { missing.push(`${loc} ${k}`); continue }
        for (const p of PLACEHOLDERS[k] || []) if (!v.includes(p)) missing.push(`${loc} ${k} lacks ${p}`)
      }
    }
    expect(missing).toEqual([])
  })

  it("the step-up dialog's code line is where the dialog is translated", () => {
    for (const loc of ['en', 'de']) expect(at(bundle(loc), 'membership.stepUp.matchCode'), loc).toMatch(/\S/)
  })

  it("every locale's cancel dialog names the notice mail's link as the other way to cancel", () => {
    const MAIL: Record<string, RegExp> = { en: /notice mail/, de: /mail/i, es: /correo/, fr: /courriel/, pt: /email/,
                                           ru: /письм/, ja: /メール/, ko: /메일/, zh: /邮件/ }
    for (const loc of LOCALES) expect(at(bundle(loc), 'deviceRemoval.stepLead'), loc).toMatch(MAIL[loc])
  })
})
