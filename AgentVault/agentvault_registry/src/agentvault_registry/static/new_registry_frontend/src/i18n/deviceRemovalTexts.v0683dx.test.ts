import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * V0683 83-DX: the texts of an account recovery's code, of a removal's prompt that cannot be declined and of a cancel
 * that met the removal at its time are in every locale bundle, each with the placeholders its English has; the recovery's
 * texts name an account recovery in each language. The declined text of the cancel dialog is gone (its prompt cannot be
 * declined).
 * BASE (a089184e7): none of the new keys; the declined text in every bundle.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'pt', 'ru', 'ja', 'ko', 'zh'] as const
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(__dirname, `locales/${loc}.json`), 'utf8'))
const at = (o: any, path: string) => path.split('.').reduce((v, k) => (v == null ? v : v[k]), o)

const RECOVERY = ['cockpit.decide.matchCodeRecoveryLabel', 'cockpit.decide.matchCodeRecoveryNeeded',
  'cockpit.decide.matchCodeRecoveryWrong', 'cockpit.decide.matchCodeRecoveryRefused']
const EVERY = [...RECOVERY, 'cockpit.decide.notDeniableRemoval', 'deviceRemoval.cancelledPartly']
const PLACEHOLDERS: Record<string, string[]> = {
  'cockpit.decide.matchCodeRecoveryWrong': ['{n}'],
  'deviceRemoval.cancelledPartly': ['{kept}', '{gone}'],
}
const NAMES: Record<string, RegExp> = { en: /account recovery/, de: /Kontowiederherstellung/, es: /recuperación de cuenta/,
  fr: /récupération de compte/, pt: /recuperação de conta/, ru: /восстановлени[ея] аккаунта/, ja: /アカウント復旧/,
  ko: /계정 복구/, zh: /账户恢复/ }

describe("83-DX's texts in the locale bundles", () => {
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

  it("every locale's recovery texts name an account recovery", () => {
    const off: string[] = []
    for (const loc of LOCALES) for (const k of RECOVERY) if (!NAMES[loc].test(String(at(bundle(loc), k)))) off.push(`${loc} ${k}`)
    expect(off).toEqual([])
  })

  it("the cancel dialog's declined text is gone from every bundle", () => {
    for (const loc of LOCALES) expect(at(bundle(loc), 'deviceRemoval.stepDenied'), loc).toBeUndefined()
  })
})
