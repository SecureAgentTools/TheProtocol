/**
 * V0686 86-CF (the console proof of V0685 cut 9, run fes-20261215T085652Z-fbb6): on /pocket/claude the link to the Assistant, inside the sentence
 * "Assistant has instant voice commands ...", was told apart from the words around it by colour alone (axe `link-in-text-block`, serious, WCAG 1.4.1;
 * the run kept the count, one node, not its address: the page has exactly one link in running text, the one in `.pc-alt p`). A link inside text needs
 * a cue that is not its colour. The same class sat in four more places Pocket reaches (the Agents hint, the room's roster door, the chat notify sheet
 * and the room settings sheet), so the rule is kept for the whole tree: every link in running text in a Pocket view, and in each component a Pocket
 * view imports, has an underline (or a border under it) in the file's own rules.
 * BASE: the five colour-only links fail on 168dcc734; the links that already carried a cue (the membership panel's, the vote notice's, the quick
 * agent modal's dashed rule) are the controls.
 * The rules are read as text where nothing is laid out: the browser walk of the stage runs axe on the rendered pages.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { parse } from '@vue/compiler-sfc'
import { decl, styleRules, type StyleRule } from '@/test/sfcStyle'

const SRC = path.resolve(__dirname, '../..')
const POCKET = path.join(SRC, 'views/pocket')

function resolveImport(from: string, spec: string): string | null {
  const base = spec.startsWith('@/') ? path.join(SRC, spec.slice(2)) : spec.startsWith('.') ? path.resolve(path.dirname(from), spec) : null
  if (!base) return null
  for (const c of [base, `${base}.vue`, path.join(base, 'index.vue')]) {
    if (c.endsWith('.vue') && fs.existsSync(c) && fs.statSync(c).isFile()) return c
  }
  return null
}

/** The Pocket views and every single-file component they import, directly or through another. */
function reached(): string[] {
  const seen = new Set<string>()
  const queue = fs.readdirSync(POCKET).filter((f) => f.endsWith('.vue')).map((f) => path.join(POCKET, f))
  while (queue.length) {
    const f = queue.pop()!
    if (seen.has(f)) continue
    seen.add(f)
    const text = fs.readFileSync(f, 'utf8')
    for (const m of text.matchAll(/from\s+['"]([^'"]+\.vue)['"]|import\(\s*['"]([^'"]+\.vue)['"]\s*\)/g)) {
      const r = resolveImport(f, m[1] || m[2])
      if (r && !seen.has(r)) queue.push(r)
    }
  }
  return [...seen].sort()
}

/** `own` is the link's own classes; `above` the classes of the elements it sits in. */
interface InText { at: string; own: string[]; above: string[] }

function inTextLinks(sfc: string): InText[] {
  const tpl = parse(sfc).descriptor.template?.ast
  if (!tpl) return []
  const out: InText[] = []
  const classOf = (n: any): string[] => {
    const p = (n.props || []).find((x: any) => x.name === 'class' && x.value)
    return p ? String(p.value.content).split(/\s+/).filter(Boolean) : []
  }
  const textual = (n: any) => (n.type === 2 && String(n.content).trim() !== '') || n.type === 5
  const walk = (n: any, chain: string[]) => {
    const here = n.type === 1 ? [...chain, ...classOf(n)] : chain
    for (const c of n.children || []) {
      if (!c || typeof c !== 'object') continue
      if (c.type === 1 && (c.tag === 'a' || c.tag === 'router-link' || c.tag === 'RouterLink') && (n.children || []).some((s: any) => s !== c && textual(s))) {
        out.push({ at: `${c.tag} at line ${c.loc.start.line}`, own: classOf(c), above: here })
      }
      walk(c, here)
    }
  }
  walk(tpl, [])
  return out
}

/**
 * The link has an underline, or a border under it: from a rule on its own class, or a rule for the anchors under one of the classes above it.
 * A rule on an element ABOVE the link (a divider's border, say) is not a cue for the link, so only its `a` and `:deep(a)` rules count.
 */
function hasCue(rules: StyleRule[], l: InText): boolean {
  const cue = (sel: string) => {
    const td = decl(rules, sel, 'text-decoration') ?? ''
    const bb = decl(rules, sel, 'border-bottom') ?? ''
    return /\bunderline\b/.test(td) || (bb !== '' && !/^(none|0)\b/.test(bb))
  }
  return l.own.some((c) => c === 'underline' || cue(`.${c}`)) || l.above.some((c) => cue(`.${c} a`) || cue(`.${c} :deep(a)`))
}

describe('Pocket: a link in running text is told apart by more than its colour', () => {
  const files = reached()
  it('reaches the Pocket views and the components they use', () => {
    expect(files.length).toBeGreaterThan(60)
    expect(files.some((f) => f.endsWith('PocketConnectClaude.vue'))).toBe(true)
    expect(files.some((f) => f.endsWith(path.join('common', 'QuickAgentModal.vue')))).toBe(true)
  })

  it('every link in running text has an underline or a border under it', () => {
    const bare: string[] = []
    let seen = 0
    for (const f of files) {
      const sfc = fs.readFileSync(f, 'utf8')
      const links = inTextLinks(sfc)
      seen += links.length
      const rules = styleRules(sfc)
      for (const l of links) if (!hasCue(rules, l)) bare.push(`${path.relative(SRC, f)}: ${l.at} (${[...l.above, ...l.own].join(' ') || 'no class'})`)
    }
    expect(seen, 'the tree draws links in text').toBeGreaterThanOrEqual(10)
    expect(bare, 'a link in text with no cue but its colour: underline it in the file\'s own rules').toEqual([])
  })

  it('/pocket/claude: the Assistant link in .pc-alt p is underlined', () => {
    const rules = styleRules(fs.readFileSync(path.join(POCKET, 'PocketConnectClaude.vue'), 'utf8'))
    expect(decl(rules, '.pc-alt a', 'text-decoration')).toMatch(/\bunderline\b/)
  })

  it('the controls: the links that already had a cue still have it', () => {
    const q = styleRules(fs.readFileSync(path.join(SRC, 'components/common/QuickAgentModal.vue'), 'utf8'))
    expect(decl(q, '.qa-subtitle a', 'border-bottom')).toMatch(/dashed/)
    const m = styleRules(fs.readFileSync(path.join(SRC, 'components/membership/MembershipPanel.vue'), 'utf8'))
    expect(decl(m, '.mbp-board-link', 'text-decoration')).toMatch(/\bunderline\b/)
  })
})
