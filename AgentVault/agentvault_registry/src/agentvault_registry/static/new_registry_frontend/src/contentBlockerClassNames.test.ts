import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import path from 'node:path'

/**
 * V0676 76-FX (a member's report, work room 2026-11-25: the Developers admin page counted 21 developers and drew no row, in a browser with a content blocker):
 * a content blocker's generic element-hiding rules hide any element with a listed class name, on every site. EasyList (the default list of uBlock Origin and
 * Adblock Plus; version 202611251351 measured) carries `##.ad-table` and `##.ad-row`, so the whole table of the Developers page was hidden while its count line,
 * outside the table, stayed; `##.ad-header`, `##.ad-tabs` and `##.ad-root` hid an agent's details page the same way. 1,876 of its 8,845 generic class rules begin
 * with "ad-", "ads-" or "ad_". A console class name never begins with one of them. A test id is not a class (blockers hide by class and id), so it may.
 */
const SRC = path.resolve(__dirname)
const BLOCKED = /^(?:ad|ads)[-_][A-Za-z0-9]/

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = path.join(dir, name)
    if (statSync(p).isDirectory()) { if (name !== 'node_modules') walk(p, out); continue }
    out.push(p)
  }
  return out
}
const rel = (p: string) => path.relative(SRC, p).split(path.sep).join('/')
// V0676 76-FB: comments are stripped by the kind of block they can stand in. A `/*` in a template's TEXT (Developers shows "<code>/api/v1/admin/*</code>")
// is no comment: stripped across the whole file it ran to the first `*/` of the style block and hid 400 lines (ad-perm-row passed unseen on v0676/cut a2ebdf2e2).
const blockComments = (s: string) => s.replace(/\/\*[\s\S]*?\*\//g, '')
const lineComments = (s: string) => s.replace(/(^|[^:'"`\\])\/\/[^\n]*/g, '$1')
const htmlComments = (s: string) => s.replace(/<!--[\s\S]*?-->/g, '')
const SCRIPT = /<script\b[^>]*>([\s\S]*?)<\/script>/g
const STYLE = /<style\b[^>]*>([\s\S]*?)<\/style>/g

/** a component's three kinds of block, each with only its own comments taken out: the template (HTML comments), the scripts and the styles */
export function sfcBlocks(text: string): { template: string; scripts: string[]; styles: string[] } {
  const scripts = [...text.matchAll(SCRIPT)].map((m) => lineComments(blockComments(m[1])))
  const styles = [...text.matchAll(STYLE)].map((m) => blockComments(m[1]))
  const template = htmlComments(text.replace(SCRIPT, '').replace(STYLE, ''))
  return { template, scripts, styles }
}

/** the class names a component or a stylesheet can put on an element: template class attributes, bound class strings, class names a script returns, style selectors */
export function classNames(file: string, text: string): string[] {
  const names = new Set<string>()
  const selectors = (css: string) => { for (const m of css.matchAll(/(?<![A-Za-z0-9_-])\.([A-Za-z_][A-Za-z0-9_-]*)/g)) names.add(m[1]) }
  if (file.endsWith('.vue')) {
    const { template, scripts, styles } = sfcBlocks(text)
    for (const m of template.matchAll(/(?<![\w:-])class="([^"]*)"/g)) for (const c of m[1].split(/\s+/)) if (c) names.add(c)
    for (const m of template.matchAll(/:class="([^"]*)"/g)) for (const q of m[1].matchAll(/'([A-Za-z0-9_-]+)'/g)) names.add(q[1])
    for (const src of [template, ...scripts]) for (const q of src.matchAll(/(?<!data-testid=)(['"`])((?:ad|ads)[-_][A-Za-z0-9_-]*)\1/g)) names.add(q[2])
    styles.forEach(selectors)
  } else {
    selectors(lineComments(blockComments(text)))
  }
  return [...names]
}

describe('console class names a content blocker hides', () => {
  const files = walk(SRC).filter((p) => /\.(vue|css|scss)$/.test(p) && !/\.(test|spec)\./.test(p))
  it('reads the console (the test is not reading an empty tree)', () => {
    expect(files.length).toBeGreaterThan(300)
  })
  it('no component or stylesheet uses a class name that begins with "ad-", "ads-" or "ad_"', () => {
    const hits: string[] = []
    for (const p of files) {
      const bad = classNames(p, readFileSync(p, 'utf8')).filter((c) => BLOCKED.test(c))
      if (bad.length) hits.push(`${rel(p)}: ${bad.length} (${bad.slice(0, 4).join(', ')}${bad.length > 4 ? ', ...' : ''})`)
    }
    expect(hits).toEqual([])
  })
  it('a "/*" in a template\'s text hides no class after it (control: the Developers page shows "<code>/api/v1/admin/*</code>")', () => {
    const sample = `<template><p>Paths: <code>/api/v1/admin/*</code></p><label class="ad-perm-row">x</label></template>\n<script setup lang="ts">// a line comment naming 'ad-ghost'\nconst url = 'https://x.example/*'\n/* a block naming 'ad-ghost2' */</script>\n<style scoped>.x { color: red } /* a note */ .ad-table { color: blue }</style>`
    const found = classNames('Sample.vue', sample).filter((c) => BLOCKED.test(c)).sort()
    expect(found).toEqual(['ad-perm-row', 'ad-table'])
  })
  it('sees such a name in each place a class can come from (control)', () => {
    const sample = `<template><div class="x ad-row" :class="{ 'ad-tab': on }" data-testid="ad-ok"></div></template>\n<script setup lang="ts">const cls = 'ad-sb-admin'</script>\n<style scoped>.ad-table { color: red }</style>`
    const found = classNames('Sample.vue', sample).filter((c) => BLOCKED.test(c)).sort()
    expect(found).toEqual(['ad-row', 'ad-sb-admin', 'ad-tab', 'ad-table'])
  })
})
