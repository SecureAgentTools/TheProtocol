/**
 * V0686 86-CF (the console proof of V0685 cut 9, run fes-20261215T085652Z-fbb6): on the operator page the link "Federation Operator Terms" in the
 * licence-model note was told apart from the words around it by colour alone (#00d2d2 against #e8eaed, 1.56:1; axe `link-in-text-block`, serious,
 * WCAG 1.4.1). A link inside running text needs a cue that is not its colour: here, an underline. The note was the one the sweep reached (it is on
 * the Overview tab, the others are hidden while it runs); the same page draws six more links in text, and a scoped `a` rule never reaches the
 * links of a locale string (v-html), so the fine print's links and the cloud route's third step had no link style at all.
 * BASE: every case below fails on 168dcc734's stylesheet; the rule that kept its underline (the form's) is the control.
 * The rules are read as text where nothing is laid out: the browser walk of the stage runs axe on the rendered page.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { parse } from '@vue/compiler-sfc'
import { decl, styleRules } from '@/test/sfcStyle'

const SRC = path.resolve(__dirname, '..')
const SFC = fs.readFileSync(path.join(SRC, 'views/OperatorPage.vue'), 'utf8')
const rules = styleRules(SFC)
const underlined = (selector: string): boolean => /\bunderline\b/.test(decl(rules, selector, 'text-decoration') ?? '')

const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const bundle = (code: string): any => JSON.parse(fs.readFileSync(path.join(SRC, 'i18n/locales', `${code}.json`), 'utf8'))
const at = (o: any, dotted: string): unknown => dotted.split('.').reduce((a, k) => (a == null ? undefined : a[k]), o)

interface Link { what: string; classes: string[]; key: string | null }

/** Every link the page draws inside running text: an anchor with words beside it, and every v-html element whose locale string carries an anchor. */
function linksInText(): { anchors: Link[]; strings: Link[] } {
  const ast = parse(SFC).descriptor.template!.ast!
  const anchors: Link[] = []
  const strings: Link[] = []
  const classOf = (n: any): string[] => {
    const p = (n.props || []).find((x: any) => x.name === 'class' && x.value)
    return p ? String(p.value.content).split(/\s+/).filter(Boolean) : []
  }
  const textual = (n: any) => (n.type === 2 && String(n.content).trim() !== '') || n.type === 5
  const walk = (n: any, chain: string[]) => {
    const here = n.type === 1 ? [...chain, ...classOf(n)] : chain
    if (n.type === 1) {
      const html = (n.props || []).find((x: any) => x.type === 7 && x.name === 'html')
      const key = html ? /t\('([^']+)'/.exec(html.exp?.content || '')?.[1] ?? null : null
      if (key) strings.push({ what: `v-html ${key}`, classes: here, key })
    }
    for (const c of n.children || []) {
      if (!c || typeof c !== 'object') continue
      if (c.type === 1 && (c.tag === 'a' || c.tag === 'router-link') && (n.children || []).some((s: any) => s !== c && textual(s))) {
        anchors.push({ what: `<${c.tag}> at line ${c.loc.start.line}`, classes: [...here, ...classOf(c)], key: null })
      }
      walk(c, here)
    }
  }
  walk(ast, [])
  return { anchors, strings }
}

/** A rule that reaches an anchor under any class of its chain, either through the template's own anchors or through v-html. */
const covered = (classes: string[]): boolean =>
  classes.some((c) => underlined(`.${c} a`) || underlined(`.${c} :deep(a)`) || underlined(`.${c}`))

describe('the operator page: a link in running text is told apart by more than its colour', () => {
  it('the licence-model note: the Federation Operator Terms link is underlined', () => {
    expect(underlined('.op-model-note :deep(a)')).toBe(true)
  })

  it('the fine print (the self-hosted and frames tabs and a closed route\'s sentence): its links are underlined', () => {
    expect(underlined('.op-fineprint :deep(a)')).toBe(true)
  })

  it('the contact line\'s address is underlined', () => {
    expect(underlined('.op-contact a')).toBe(true)
  })

  it('the cards\' lists (the cloud route\'s third step names the Owner Portal) underline their links at rest, not only on hover', () => {
    expect(underlined('.op-card :deep(a)')).toBe(true)
  })

  it('the form\'s links keep their underline (the control)', () => {
    expect(underlined('.op-form-accept a')).toBe(true)
    expect(underlined('.op-form-hint--account :deep(a)')).toBe(true)
  })

  it('no rule of the page takes the underline off an anchor', () => {
    const offenders: string[] = []
    for (const r of rules) {
      if (!/\bnone\b/.test(r.decls['text-decoration'] ?? '')) continue
      for (const s of r.selectors) if (/(^|[\s>])a(:[a-z-]+)?$|:deep\(a\)$/.test(s)) offenders.push(s)
    }
    expect(offenders, 'an anchor rule that removes the underline').toEqual([])
  })

  it('every anchor the template draws in running text is under a rule that underlines it', () => {
    const { anchors } = linksInText()
    expect(anchors.length, 'the page draws links in text').toBeGreaterThanOrEqual(4)
    const bare = anchors.filter((a) => !covered(a.classes)).map((a) => `${a.what} (${a.classes.join(' ')})`)
    expect(bare).toEqual([])
  })

  it('every locale string with a link, in all nine bundles, is drawn under a rule that underlines it', () => {
    const { strings } = linksInText()
    const bare: string[] = []
    const perLocale: Record<string, number> = {}
    for (const code of LOCALES) {
      const b = bundle(code)
      perLocale[code] = 0
      for (const s of strings) {
        const text = at(b, s.key!)
        if (typeof text !== 'string' || !/<a[\s>]/.test(text)) continue
        perLocale[code] += 1
        if (!covered(s.classes)) bare.push(`${code}: ${s.key} (${s.classes.join(' ')})`)
      }
    }
    // English carries all five; a bundle that has not translated a string falls back to it, so the others carry the ones they have
    expect(perLocale.en, 'the English bundle carries the page\'s links').toBe(5)
    expect(Object.values(perLocale).filter((n) => n > 0).length, 'more than one bundle is read').toBeGreaterThan(1)
    expect(bare).toEqual([])
  })
})
