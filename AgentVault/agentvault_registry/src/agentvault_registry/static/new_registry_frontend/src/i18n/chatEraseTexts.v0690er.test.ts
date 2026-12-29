// V0690 90-ER (erase a line for good): every text the page asks for is in all nine languages, with the same {placeholders}, and the
// code's own fallback is en.json's text word for word. The take-back's four texts came with it: its question opens from the erase's too.
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import en from './locales/en.json'
import de from './locales/de.json'
import es from './locales/es.json'
import fr from './locales/fr.json'
import ja from './locales/ja.json'
import ko from './locales/ko.json'
import pt from './locales/pt.json'
import ru from './locales/ru.json'
import zh from './locales/zh.json'
import { COPY_KEYS, MARK_KEYS, REASON_KEYS } from '@/services/chat/erase'

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const OTHERS: Record<string, unknown> = { de, es, fr, ja, ko, pt, ru, zh }
const KEYS = [
  ...['button', 'forGood', 'where', 'readFailed', 'whereNone', 'why', 'sentence', 'sentenceDays', 'confirm', 'takeBack'].map((k) => `ourstate.erase.${k}`),
  ...[...Object.values(MARK_KEYS), ...Object.values(REASON_KEYS), ...Object.values(COPY_KEYS)].map((k) => k[0]),
  ...['delete', 'deleteAsk', 'deleteConfirm', 'deleteKeep'].map((k) => `ourstate.thread.${k}`),
]
const at = (bundle: any, key: string): unknown => key.split('.').reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), bundle)
const holes = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
const SOURCES = ['views/pocket/PocketOurStateThread.vue', 'components/ourstate/ChatEraseAsk.vue', 'services/chat/erase.ts']
  .map((f) => readFileSync(resolve(SRC, f), 'utf8')).join('\n')

describe('erasing a line speaks every language (V0690 90-ER)', () => {
  it.each(KEYS)('%s', (key) => {
    const e = at(en, key) as string
    expect(typeof e, `en lacks ${key}`).toBe('string')
    const quoted = [`'${e.replace(/'/g, "\\'")}'`, `"${e}"`]
    expect(quoted.some((q) => SOURCES.includes(q)), `${key}: the code's fallback is not en.json's text`).toBe(true)
    for (const [lang, bundle] of Object.entries(OTHERS)) {
      const v = at(bundle, key) as string
      expect(typeof v, `${lang} lacks ${key}`).toBe('string')
      expect(v.trim(), `${lang}: ${key} is empty`).not.toBe('')
      expect(v, `${lang}: ${key} is the English unchanged`).not.toBe(e)
      expect(holes(v), `${lang}: ${key} has other placeholders`).toEqual(holes(e))
    }
  })
})
