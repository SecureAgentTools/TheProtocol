import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'

/**
 * V0675 75-AV (the order of work room 2026-11-24 09:00Z: "Avt no mentions. It's legacy unit we have started with. It's not there anymore."): the console says no AVT
 * anywhere a reader meets it: not in any locale's text, not in the docs source, not in a view's own words. A frame's unit is the registry's own (ECU, ACU, ...), or
 * "units". D6-835 (V0642) did the places the docs gallery shows; this is the whole tree, with a NAMED allowlist and a reason for each entry.
 *
 * Kept on purpose, and listed in the order's hand-in: code identifiers (formatAVT and the like), API field names and values, migrations, comments (a comment is not a text
 * a reader meets), the tests themselves and fixtures, and the files in ALLOWED below.
 * The word boundary is ASCII only: `\b` treats a CJK letter as a word character, so "AVT補償" and "配布済みAVT" slipped past it.
 */
const SRC = path.resolve(__dirname, '..')
const LEGACY = /(?<![A-Za-z0-9_])AVT(?![A-Za-z0-9_])/

/** every file that may keep the word, with the reason (an entry whose file no longer holds the word fails: the list cannot go stale) */
const ALLOWED: Record<string, string> = {
  'views/BlogView.vue': "the journal's published posts: dated history, and the figure captions quote what the screenshots show",
  'components/common/FlareEncirclement.vue': "the flare art paints the word as its coin glyph (the flare names and art stay, D6-835's rule)",
  'services/ApiTesterLogic.ts': 'a sample API request body: the currency field takes a code, and the sample names one',
  'views/AgentWorldCesium.vue': "a debug hook's currency code type (a code identifier, not text a reader meets)",
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = path.join(dir, name)
    if (statSync(p).isDirectory()) { if (name !== 'node_modules') walk(p, out); continue }
    out.push(p)
  }
  return out
}
const rel = (p: string) => path.relative(SRC, p).split(path.sep).join('/')
const isTestOrFixture = (r: string) => /\.(test|spec)\.|(^|\/)__tests__\/|(^|\/)__fixtures__\/|\.fixture\.|^e2e\//.test(r)

/** the text a reader can meet: block comments, HTML comments and line comments taken out (a URL's // keeps its colon) */
export function withoutComments(src: string): string {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/<!--[\s\S]*?-->/g, '')
    .split('\n').map((l) => l.replace(/(^|[^:'"`])\/\/.*$/, '$1')).join('\n')
}
const hitsIn = (src: string) => withoutComments(src).split('\n').filter((l) => LEGACY.test(l)).map((l) => l.trim().slice(0, 110))

const sources = walk(SRC).filter((p) => /\.(vue|ts|js|mjs|html)$/.test(p)).map(rel).filter((r) => !isTestOrFixture(r) && r !== 'i18n/noLegacyUnit.test.ts')
const docs = walk(path.join(SRC, 'assets/docs')).filter((p) => p.endsWith('.md')).map(rel)

type Tree = { [k: string]: string | Tree }
function values(o: Tree, p = '', out: Array<[string, string]> = []): Array<[string, string]> {
  for (const [k, v] of Object.entries(o)) { if (typeof v === 'string') out.push([p ? `${p}.${k}` : k, v]); else values(v, p ? `${p}.${k}` : k, out) }
  return out
}
const LOCALES = path.join(SRC, 'i18n/locales')
const bundles = readdirSync(LOCALES).filter((f) => f.endsWith('.json'))

describe('no AVT in what a reader meets (V0675 75-AV)', () => {
  it('the nine locale bundles are all read', () => {
    expect(bundles.length).toBe(9)
  })
  it.each(bundles)('%s: no value names AVT', (file) => {
    const tree = JSON.parse(readFileSync(path.join(LOCALES, file), 'utf-8')) as Tree
    const hits = values(tree).filter(([, v]) => LEGACY.test(v)).map(([k, v]) => `${k}: ${v.slice(0, 60)}`)
    expect(hits).toEqual([])
  })
  it('the docs source (the console\'s doc folder, which PUBLIC_DOCS and the docs site are built from) names no AVT', () => {
    expect(docs.length, 'the docs folder is read').toBeGreaterThan(20)
    const hits = docs.flatMap((r) => readFileSync(path.join(SRC, r), 'utf-8').split('\n').filter((l) => LEGACY.test(l)).map((l) => `${r}: ${l.trim().slice(0, 90)}`))
    expect(hits).toEqual([])
  })
  it('no view, component, service or composable names AVT outside a comment, except the named files', () => {
    expect(sources.length, 'the source tree is read').toBeGreaterThan(500)
    const bad = sources.filter((r) => !(r in ALLOWED)).flatMap((r) => hitsIn(readFileSync(path.join(SRC, r), 'utf-8')).map((l) => `${r}: ${l}`))
    expect(bad).toEqual([])
  })
  it.each(Object.entries(ALLOWED))('the allowlist entry %s still holds the word (the list cannot go stale): %s', (file) => {
    expect(sources, `${file} is in the scanned tree`).toContain(file)
    expect(hitsIn(readFileSync(path.join(SRC, file), 'utf-8')).length, `${file} no longer names AVT: take it off the list`).toBeGreaterThan(0)
  })
  it('the checker itself can fail: it sees the word beside CJK text, in a template string and in a double-quoted string, and ignores a comment', () => {
    expect(LEGACY.test('配布済みAVT')).toBe(true)
    expect(LEGACY.test('AVT補償')).toBe(true)
    expect(hitsIn("const m = `Issue ${n} AVT on Frame`")).toHaveLength(1)
    expect(hitsIn('title="// ISSUE AVT UNITS"')).toHaveLength(1)
    expect(hitsIn('// formatAVT is a name, and AVT in a comment is history')).toHaveLength(0)
    expect(hitsIn('/* AVT */ const x = 1')).toHaveLength(0)
    expect(LEGACY.test('formatAVT')).toBe(false)
    expect(LEGACY.test('AVTs')).toBe(false)
  })
})
