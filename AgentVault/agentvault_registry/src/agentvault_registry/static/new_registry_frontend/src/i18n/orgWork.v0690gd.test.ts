/**
 * V0690 90-GD: every sentence of an organization's order row stands in every language bundle and comes out of the translator with its
 * values filled in (the room line starts with "@", which the bundles write as a literal).
 */
import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'

const bundles = import.meta.glob('./locales/*.json', { eager: true }) as Record<string, { default: any }>
const KEYS = ['taskLink', 'askCancel', 'theOrg', 'doesIt', 'paysFor', 'doorOther', 'doorNone', 'doorClosed', 'doorUnknown', 'writeTo', 'openAgents',
  'lineAward', 'lineAccept', 'asked', 'askedNotIn', 'actFailed']
const VALUES: Record<string, string> = { amount: 'AMOUNT', unit: 'UNIT', agent: 'AGENT', org: 'ORG', name: 'NAME', did: 'did:theprotocol:x', title: 'TITLE', bid: 'BID', link: 'LINK' }

describe('the organization row in the nine languages', () => {
  const langs = Object.keys(bundles).map((p) => p.replace(/^.*\/(\w+)\.json$/, '$1')).sort()
  const en = bundles['./locales/en.json'].default.orgWork

  it('has nine bundles', () => expect(langs).toEqual(['de', 'en', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']))

  it.each(langs)('%s: every key is there and renders with its values', (lang) => {
    const messages = bundles[`./locales/${lang}.json`].default
    const { global } = createI18n({ legacy: false, locale: lang, messages: { [lang]: messages }, missingWarn: false, fallbackWarn: false })
    for (const k of KEYS) {
      expect(typeof messages.orgWork[k], `${lang} orgWork.${k}`).toBe('string')
      const out = global.t(`orgWork.${k}`, VALUES) as string
      const named = [...String(en[k]).matchAll(/\{([a-z]+)\}/g)].map((m) => m[1])
      for (const n of named) expect(out, `${lang} orgWork.${k} {${n}}`).toContain(VALUES[n])
      expect(out, `${lang} orgWork.${k}`).not.toMatch(/\{|\}/)
      if (k.startsWith('line')) expect(out.startsWith(`@${VALUES.did} `), `${lang} orgWork.${k}`).toBe(true)
    }
  })
})
