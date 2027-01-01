/**
 * V0692: every sentence of the public organization directory, and of the firms lane in Discovery, stands in every language bundle. A t() call with an English fallback
 * shows English in a bundle that lacks the key, so a missing key is silent: the keys are read from the two components and from the card model they share.
 */
import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import component from '@/components/organizations/OrgDirectory.vue?raw'
import card from '@/services/firmCard.ts?raw'
import lane from '@/components/discovery/FirmsLane.vue?raw'

const bundles = import.meta.glob('./locales/*.json', { eager: true }) as Record<string, { default: any }>
const KEYS = [...new Set([...(component + card + lane).matchAll(/\bt[p]?\(\s*'([A-Za-z][\w]*(?:\.\w+)+)'/g)].map((m) => m[1]))].sort()
const at = (messages: any, key: string): unknown => key.split('.').reduce((o: any, p) => o?.[p], messages)

describe('the organization directory in the nine languages', () => {
  const langs = Object.keys(bundles).map((p) => p.replace(/^.*\/(\w+)\.json$/, '$1')).sort()
  const en = bundles['./locales/en.json'].default

  it('has nine bundles and reads the keys', () => {
    expect(langs).toEqual(['de', 'en', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'])
    expect(KEYS).toEqual(expect.arrayContaining(['orgDirectory.title', 'orgDirectory.memberTip', 'firmsLane.settled', 'firmsLane.asFirm',
      'firmsLane.memberLabel', 'firmsLane.commissionedCol', 'orgDirectory.members', 'orgDirectory.agents', 'firmsLane.title', 'firmsLane.agentsWhy']))
  })

  it.each(langs)('%s: every key is there and renders with its values', (lang) => {
    const messages = bundles[`./locales/${lang}.json`].default
    const { global } = createI18n({ legacy: false, locale: lang, messages: { [lang]: messages }, missingWarn: false, fallbackWarn: false })
    for (const k of KEYS) {
      expect(typeof at(messages, k), `${lang} ${k}`).toBe('string')
      const named = [...String(at(en, k)).matchAll(/\{(\w+)\}/g)].map((m) => m[1])
      const out = global.t(k, Object.fromEntries(named.map((n) => [n, `<<${n}>>`]))) as string
      for (const n of named) expect(out, `${lang} ${k} {${n}}`).toContain(`<<${n}>>`)
      expect(out, `${lang} ${k}`).not.toMatch(/\{|\}/)
    }
  })
})
