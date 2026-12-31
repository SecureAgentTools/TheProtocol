/**
 * V0691 91-BD: every text the Guild's blocks, the phone's two sheets and the Network page name by its key is in every language's bundle.
 * A key that is missing shows the English fallback, and no other test says so.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const src = resolve(__dirname, '..')
const LANGS = ['de', 'en', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const FILES = ['components/guild/OrderMyBid.vue', 'components/guild/OrderQuestions.vue', 'components/guild/OrderRaise.vue', 'components/guild/NetworkTasks.vue',
  'components/pocket/guild/PocketWorkSheet.vue', 'components/pocket/guild/PocketBidSheet.vue']

const keysOf = (file: string) => [...new Set([...readFileSync(resolve(src, file), 'utf-8').matchAll(/\btp?\(\s*'([A-Za-z0-9_.]+\.[A-Za-z0-9_]+)'\s*,/g)].map((m) => m[1]))]
const bundle = (lang: string) => JSON.parse(readFileSync(resolve(src, `i18n/locales/${lang}.json`), 'utf-8'))
const at = (tree: any, key: string) => key.split('.').reduce((node: any, part) => (node ? node[part] : undefined), tree)

describe('the texts of the surfaces where one decides about a bid', () => {
  it('every key named there is in every language', () => {
    const keys = FILES.flatMap(keysOf)
    expect(keys).toContain('pocket.earn.noChange')                 // the probe finds what it must find
    const missing = LANGS.flatMap((lang) => { const tree = bundle(lang); return keys.filter((k) => typeof at(tree, k) !== 'string').map((k) => `${lang}: ${k}`) })
    expect(missing).toEqual([])
  })
})
