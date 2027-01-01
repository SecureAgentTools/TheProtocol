/**
 * V0691 91-LG: OurChat, the Guild, contracts, disputes and an organization's work speak every language of the console.
 * Every text of these areas in the English bundle stands in each of the eight other bundles, with the same placeholders,
 * spelled the same. A text that is missing shows the English fallback inside a translated page; a
 * placeholder that is missing or misspelled shows the raw braces or drops a name or an amount.
 * A text added to one of these areas in English and not translated turns this red, so a complete area stays complete.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const src = resolve(__dirname, '..')
const OTHERS = ['de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const AREAS = ['ourstate', 'chatDelivery', 'guild', 'guildDesk', 'guildOrderPage', 'agreedTest', 'contractsView', 'disputesView',
  'orgWork', 'orgRun', 'orgRuns', 'workSplit', 'workflows']

type Tree = Record<string, unknown>
const bundle = (lang: string): Tree => JSON.parse(readFileSync(resolve(src, `i18n/locales/${lang}.json`), 'utf-8'))
const keysUnder = (node: unknown, path: string, out: Set<string>) => {
  if (typeof node === 'string') out.add(path)
  else if (node && typeof node === 'object') for (const [k, v] of Object.entries(node as Tree)) keysUnder(v, `${path}.${k}`, out)
  return out
}
// a bundle holds a text nested ("ourstate": {"rooms": {...}}) or as one dotted key at the top ("ourstate.rooms.copy"),
// and the console finds it either way: the nested place first, then the dotted key (vue-i18n's own order)
const lookup = (tree: Tree, key: string): string | undefined => {
  const nested = key.split('.').reduce<unknown>((node, part) => (node && typeof node === 'object' ? (node as Tree)[part] : undefined), tree)
  if (typeof nested === 'string') return nested
  const flat = tree[key]
  return typeof flat === 'string' ? flat : undefined
}
const areaTexts = (tree: Tree) => {
  const keys = new Set<string>()
  for (const area of AREAS) {
    keysUnder(tree[area], area, keys)
    for (const k of Object.keys(tree)) if (k.startsWith(`${area}.`)) keys.add(k)
  }
  return new Map([...keys].map((k) => [k, lookup(tree, k) as string]))
}
// the distinct placeholders: a translation may name {name} twice where English says "they", but never drop or misspell one
const placeholders = (text: string) => [...new Set([...text.matchAll(/\{[^{}]*\}/g)].map((m) => m[0]))].sort().join(' ')

describe('the work areas in every language', () => {
  const en = areaTexts(bundle('en'))

  it('the English areas hold what they must hold', () => {
    expect(en.size).toBeGreaterThan(2000)                         // the probe reads the areas, not an empty map
    expect(en.get('guildOrderPage.title')).toBeTruthy()
    expect(en.get('ourstate.thread.orderLock')).toContain('{amount}')
    expect(en.get('ourstate.rooms.row.join')).toContain('{target}')   // written as one dotted key in English
    expect(lookup(bundle('ru'), 'ourstate.rooms.joinGo')).toBeTruthy() // and a translation written so counts
  })

  it.each(OTHERS)('%s holds every text of the areas', (lang) => {
    const tree = bundle(lang)
    const missing = [...en.keys()].filter((k) => lookup(tree, k) === undefined)
    expect(missing).toEqual([])
  })

  it.each(OTHERS)('%s keeps the placeholders of every text', (lang) => {
    const tree = bundle(lang)
    const wrong = [...en.entries()].map(([k, v]) => [k, v, lookup(tree, k)] as const)
      .filter(([, v, t]) => t !== undefined && placeholders(t) !== placeholders(v))
      .map(([k, v, t]) => `${k}: ${placeholders(v)} | ${placeholders(t as string)}`)
    expect(wrong).toEqual([])
  })
})

/**
 * 91-LG2: a phone reads the board in its own language only when the board says nothing without a key. A text between tags, a placeholder,
 * title, aria-label or alt written as is, or a string a person reads inside an expression (a capital, a letter beyond ASCII, or two words)
 * that is not a t() or tp() call's key or English turns this red. A single lowercase word inside an expression is a class, a key or a value
 * of the API and is not judged. 92-FN: the old phone board is gone; judged are the pieces its parts moved into.
 */
const PIECES = ['components/guild/TaskSearch.vue', 'components/guild/WorkElsewhere.vue', 'components/guild/AdminRuling.vue', 'components/guild/AdminTotals.vue']
const read = (f: string) => readFileSync(resolve(src, f), 'utf-8')
const TAG = /<(?:[^>"']|"[^"]*"|'[^']*')*>/g
const ASKED = /\bt[p]?\(\s*'[^']*'(?:\s*,\s*'(?:[^'\\]|\\.)*')?/g
const LITERAL = /'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`/g
const READ_BY_A_PERSON = /[A-Z]|(?![a-z])\p{L}|[a-z]\s+[a-z]/u
const unkeyed = (vue: string): string[] => {
  const script = vue.slice(vue.indexOf('<script'), vue.indexOf('</script>'))
  const template = vue.slice(vue.indexOf('<template>') + 10, vue.lastIndexOf('</template>', vue.indexOf('<script')))
    .replace(/<!--[\s\S]*?-->/g, '')
  const found: string[] = []
  const exprs: string[] = []
  const bare = template.replace(/\{\{([\s\S]*?)\}\}/g, (_, e: string) => { exprs.push(e); return ' ' })
  for (const [tag] of bare.matchAll(TAG)) {
    for (const a of tag.matchAll(/\s(?:[:@][\w.:-]+|v-[\w.:-]+)="([^"]*)"/g)) exprs.push(a[1])
    for (const a of tag.matchAll(/\s(placeholder|title|aria-label|alt|label)="([^"]*)"/g)) {
      if (/\p{L}/u.test(a[2])) found.push(`${a[1]}="${a[2]}"`)
    }
  }
  for (const piece of bare.replace(TAG, '\n').split('\n')) {
    const text = piece.replace(/&[a-z]+;|&#\d+;/g, ' ').trim()
    if (/\p{L}/u.test(text)) found.push(text)
  }
  const code = script.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*import .*$/gm, '').replace(/(^|[^:'"`])\/\/.*$/gm, '$1')
    // an event's name is for the parent component, nobody reads it
    .replace(/\bdefineEmits<[\s\S]*?>\(\)/g, '').replace(/\bemit\(\s*'[^']*'/g, 'emit(')
  for (const e of [...exprs, code]) {
    for (const [lit] of e.replace(ASKED, ' ').matchAll(LITERAL)) if (READ_BY_A_PERSON.test(lit.slice(1, -1))) found.push(lit)
  }
  return found
}

describe("the Guild board's pieces say every text through a key (91-LG2)", () => {
  it('the probe finds a text written into a page', () => {
    const probe = "<template><h1>The Guild</h1><input placeholder=\"price\" /><p>{{ ok ? 'Bid placed' : t('k', 'Fine words') }}</p>"
      + "<b :title=\"'st-' + s\">{{ n > 0 ? t('a.b', 'x') : '' }}</b></template><script setup>ui.showError?.('Action failed', e)</script>"
    expect(unkeyed(probe)).toEqual(['placeholder="price"', 'The Guild', "'Bid placed'", "'Action failed'"])
  })

  it.each(PIECES)('%s holds no text without a key', (f) => {
    expect(read(f)).toContain("t('")                                // the probe reads the piece as it is written
    expect(unkeyed(read(f))).toEqual([])
  })

  it.each(['en', ...OTHERS])('every key those pieces ask stands in %s', (lang) => {
    const tree = bundle(lang)
    const asked = [...new Set(PIECES.flatMap((f) => [...read(f).matchAll(/\bt[p]?\(\s*'([^']+)'/g)].map((m) => m[1])))]
    expect(asked.length).toBeGreaterThan(20)
    expect(asked.filter((k) => lookup(tree, k) === undefined)).toEqual([])
  })
})
