import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F2 auditor 2 (gwo_04aab06be9d3a1446055510f): the Settings profile's empty fields showed "Commander" (display name) and "TheProtocol"
 * (company) as their examples; in a public gallery picture they read as his account. They are neutral now, in every bundle. RED before.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const profile = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8')).settingsView?.profile || {}

describe('the profile\'s example names', () => {
  it('read "Your name" and "Your company" in English', () => {
    expect(profile('en').displayNamePlaceholder).toBe('Your name')
    expect(profile('en').companyPlaceholder).toBe('Your company')
  })
  it('name no real account or company in any language', () => {
    for (const l of LOCALES) {
      for (const k of ['displayNamePlaceholder', 'companyPlaceholder']) {
        const v = profile(l)[k]
        expect(typeof v === 'string' && v.length > 0, `${l}.${k}`).toBe(true)
        expect(/commander|theprotocol/i.test(v), `${l}.${k}: ${v}`).toBe(false)
      }
    }
  })
})
