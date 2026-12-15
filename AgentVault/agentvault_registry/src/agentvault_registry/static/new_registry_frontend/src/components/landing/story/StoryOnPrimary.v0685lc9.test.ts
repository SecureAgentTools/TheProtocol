/**
 * V0685 85-LC9: on the new landing page, text drawn on the frame's primary colour reads at least 4.5:1 in both built-in
 * themes (WCAG 2.2 AA, 1.4.3; every such text here is small, under 18.66 px bold). On the neural theme the primary is cyan
 * and the page's dark text reads 10.6:1 on it; on a frame wearing the sovereign theme it is red, and the same dark text
 * reads 4.14:1. Each theme now names the colour of text on its primary (--nc-on-primary: the page's dark on the cyan,
 * white on the red, 4.83:1), and every story element that draws text on the primary takes it: the header's Register
 * link, the hero's Get started and the live proof's discovery door (a shared button the story styles). Two shared
 * surfaces the page shows take it on the sovereign theme: the skip link (every page's first keyboard stop) and the
 * primary button of the agent card the landing's discovery opens. The brand red stays, and on the neural theme nothing
 * changes.
 * The styles are read as the build emits them: each <style> block compiled with compileStyle (scoped where it is), so a
 * selector the compiler rewrites is checked as rewritten (a scoped `:global(a) b`, for one, compiles to `a` alone). Rule
 * selectors are compared without the scope attribute; nothing is laid out here, the browser sweep of / measures the page.
 * RED on 9f8fa3996: the theme named no colour for text on its primary, the three doors drew #060810 on the red, and the
 * skip link and the card's button kept their dark text there.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { compileStyle, parse } from 'vue/compiler-sfc'
import { decl, styleRules, type StyleRule } from '@/test/sfcStyle'

const STORY = __dirname
const SRC = path.resolve(__dirname, '..', '..', '..')
const read = (file: string) => fs.readFileSync(path.isAbsolute(file) ? file : path.join(STORY, file), 'utf8')
const theme = fs.readFileSync(path.join(SRC, 'assets', 'styles', 'neural-command.css'), 'utf8')
const APP = path.join(SRC, 'App.vue')
const CARD = path.join(SRC, 'components', 'AgentDetailModal.vue')
const SHARED_DOOR = path.join(SRC, 'components', 'landing', 'LandingDiscovery.vue')

const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
const lum = (hex: string) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
  return 0.2126 * lin(c[0]!) + 0.7152 * lin(c[1]!) + 0.0722 * lin(c[2]!)
}
const contrast = (a: string, b: string) => { const x = lum(a); const y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05) }

const NEURAL = ':root, body.theme-neural {'
const SOVEREIGN = 'body.theme-sovereign {'
/** A custom property's hex value in one block of the theme sheet, or undefined when that block does not set it. */
function own(head: string, name: string): string | undefined {
  const at = theme.indexOf(head)
  expect(at, head).toBeGreaterThanOrEqual(0)
  return new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})\\b`).exec(theme.slice(at, theme.indexOf('}', at)))?.[1]
}
/** What a theme gives a property: its own block's value, else the root's (body.theme-sovereign inherits from :root). */
const themed = (head: string, name: string) => own(head, name) ?? own(NEURAL, name)

const SCOPE = 'data-v-lc9'
/** Compiled CSS read as rules, each selector without the scope attribute (so `.a[data-v-lc9] .b` reads `.a .b`). */
const rulesOf = (css: string): StyleRule[] =>
  styleRules(`<style>${css}</style>`).map((r) => ({ ...r, selectors: r.selectors.map((s) => s.split(`[${SCOPE}]`).join('')) }))
/** A component's styles as the build emits them: every <style> block compiled, scoped where the block is. */
function compiled(file: string): StyleRule[] {
  const { descriptor, errors } = parse(read(file), { filename: path.basename(file) })
  expect(errors, file).toEqual([])
  return rulesOf(descriptor.styles.map((s) => {
    const out = compileStyle({ source: s.content, filename: path.basename(file), id: SCOPE, scoped: !!s.scoped })
    expect(out.errors, file).toEqual([])
    return out.code
  }).join('\n'))
}
/** The compound a selector styles: the part after its last combinator outside parentheses and brackets. */
function subject(selector: string): string {
  let depth = 0
  let start = 0
  for (let i = 0; i < selector.length; i++) {
    const c = selector[i]!
    if (c === '(' || c === '[') depth++
    else if (c === ')' || c === ']') depth--
    else if (depth === 0 && /[\s>+~]/.test(c)) start = i + 1
  }
  return selector.slice(start).trim()
}
/** Selectors whose rule sets a text colour on the page itself (body, html or :root as the subject). */
const pageColour = (rules: StyleRule[]) =>
  rules.flatMap((r) => ('color' in r.decls ? r.selectors.filter((s) => /^(?:body|html|:root)(?![\w-])/.test(subject(s))) : []))

/** The story's own components and the page that holds them. */
const STORY_FILES = fs.readdirSync(STORY).filter((f) => f.endsWith('.vue')).map((f) => path.join(STORY, f))
  .concat([path.join(SRC, 'views', 'landing', 'LandingStory.vue')])
/** Every compiled rule of the story, with the file it is in. */
const storyRules = () => STORY_FILES.flatMap((file) => compiled(file).map((r) => ({ file: path.basename(file), ...r })))
const SOLID_PRIMARY = /^(?:var\(--nc-primary\)|rgba?\(var\(--nc-primary-rgb\)(?:,\s*1)?\))(?:\s*!important)?$/
const fill = (decls: Record<string, string>) => decls['background-color'] ?? decls.background
const STATE = /:(hover|focus|focus-visible|active)\b/

/** The doors: story rules that fill a box with the primary and put text in it (selectors as compiled). */
const DOORS: Array<[string, string, string]> = [
  ['StoryHeader.vue', '.sh-register', "the header's Register link"],
  ['StoryHero.vue', '.shero-cta', "the hero's Get started"],
  ['StoryLiveProof.vue', '.sproof-disc .lp-cta', "the live proof's discovery door"],
]
/** Story rules that fill a box with the primary and carry no text: dots and bar fills, decoration only. */
const NO_TEXT: Record<string, string> = {
  'StoryHero.vue .shero-badge-dot': 'the live dot in the badge',
  'StoryRunYourOwn.vue .srun-dot': 'the dot before the release line',
  'StoryLiveProof.vue .sproof-disc .bmf-seg .bmf-fill': "a bond bar's segment fill",
  'StoryLiveProof.vue .sproof-disc .bmf-spark': "a bond bar's spark",
}

describe('text on the primary colour, in both built-in themes (V0685 85-LC9)', () => {
  it('each theme names the colour of text on its primary, and it reads at least 4.5:1 on that primary', () => {
    for (const head of [NEURAL, SOVEREIGN]) {
      const primary = themed(head, '--nc-primary')
      const on = themed(head, '--nc-on-primary')
      expect(primary, `${head} --nc-primary`).toBeTruthy()
      expect(on, `${head} --nc-on-primary`).toBeTruthy()
      expect(contrast(primary!, on!), `${head} ${on} on ${primary}`).toBeGreaterThanOrEqual(4.5)
    }
    // the neural theme keeps the page's dark text on its cyan (nothing changes there); the sovereign theme sets its own
    expect(own(NEURAL, '--nc-on-primary')?.toLowerCase()).toBe('#060810')
    expect(own(SOVEREIGN, '--nc-on-primary'), 'the sovereign theme sets its own').toBeTruthy()
    // and keeps its brand red: the fix is the text, not the fill
    expect(own(SOVEREIGN, '--nc-primary')?.toLowerCase()).toBe('#dc2626')
  })

  it("the control: the page's dark text reads 10.6:1 on the cyan and under 4.5:1 on the red, which is why the red needs its own", () => {
    expect(contrast(themed(NEURAL, '--nc-primary')!, '#060810')).toBeGreaterThan(10)
    expect(contrast(themed(SOVEREIGN, '--nc-primary')!, '#060810')).toBeLessThan(4.5)
  })

  it.each(DOORS)('%s %s (%s) draws its text in the on-primary colour, in every state', (file, selector) => {
    const rules = compiled(file)
    expect(decl(rules, selector, 'color')).toBe('var(--nc-on-primary)')
    // no state of the door (hover, focus) paints its text in another colour
    const states = rules.filter((r) => r.selectors.some((s) => s.startsWith(`${selector}:`) && STATE.test(s)))
    for (const r of states) if ('color' in r.decls) expect(r.decls.color, `${r.selectors.join(', ')}`).toBe('var(--nc-on-primary)')
  })

  it("the discovery door is a shared button that fills itself with the primary: the story's rule gives its text the on-primary colour", () => {
    expect(decl(compiled(SHARED_DOOR), '.lp-cta', 'background')).toBe('var(--nc-primary)')
    // the story's hover and focus keep the fill the primary (the shared hover is a fixed cyan)
    const story = compiled('StoryLiveProof.vue')
    for (const s of ['.sproof-disc .lp-cta:hover', '.sproof-disc .lp-cta:focus-visible']) expect(decl(story, s, 'background'), s).toBe('var(--nc-primary)')
  })

  it('every story rule that fills a box with the primary is a door above or decoration without text, and no door sets another text colour', () => {
    const filled = storyRules().filter((r) => SOLID_PRIMARY.test((fill(r.decls) ?? '').trim()))
    // the control: the scan finds the fills (the guard is not an empty loop)
    expect(filled.length).toBeGreaterThanOrEqual(DOORS.length + Object.keys(NO_TEXT).length - 1)
    const doorOf = (file: string, s: string) => DOORS.some(([f, d]) => f === file && (s === d || s.startsWith(`${d}:`)))
    const unknown = filled.flatMap((r) => r.selectors.filter((s) => !doorOf(r.file, s) && !(`${r.file} ${s}` in NO_TEXT)).map((s) => `${r.file} ${s}`))
    expect(unknown, 'a new fill in the primary: a door takes var(--nc-on-primary) and joins DOORS; decoration joins NO_TEXT').toEqual([])
    const wrong = filled.filter((r) => 'color' in r.decls && r.decls.color !== 'var(--nc-on-primary)').map((r) => `${r.file} ${r.selectors.join(', ')}: ${r.decls.color}`)
    expect(wrong).toEqual([])
  })
})

describe('the shared surfaces the landing page shows with text on the primary, on the sovereign theme (V0685 85-LC9)', () => {
  /** A colour value (hex, rgb or rgba) as drawn over a ground, as a hex. */
  const over = (value: string, ground: string) => {
    const g = [1, 3, 5].map((i) => parseInt(ground.slice(i, i + 2), 16))
    const h = /^#([0-9a-f]{6})$/i.exec(value.trim())
    const m = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/.exec(value.trim())
    const c = h ? [0, 2, 4].map((i) => parseInt(h[1]!.slice(i, i + 2), 16)) : m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null
    expect(c, value).not.toBeNull()
    const a = m?.[4] === undefined ? 1 : Number(m[4])
    return '#' + c!.map((x, i) => Math.round(x * a + g[i]! * (1 - a)).toString(16).padStart(2, '0')).join('')
  }
  const cyan = () => themed(NEURAL, '--nc-primary')!
  const red = () => themed(SOVEREIGN, '--nc-primary')!

  it("the skip link fills with the primary; its dark text reads on the cyan, not on the red, where the theme's colour takes over", () => {
    const rules = compiled(APP)
    expect(decl(rules, '.skip-to-content', 'background')).toBe('var(--nc-primary, #00d2d2)')
    const dark = decl(rules, '.skip-to-content', 'color')!
    expect(contrast(over(dark, cyan()), cyan())).toBeGreaterThanOrEqual(4.5)
    expect(contrast(over(dark, red()), red()), 'the control: the dark text on the red').toBeLessThan(4.5)
    expect(decl(rules, 'body.theme-sovereign .skip-to-content', 'color')).toBe('var(--nc-on-primary)')
  })

  it("the agent card's primary button (the landing's discovery opens the same card) does the same in every state, and a locked one keeps its muted colours", () => {
    const rules = compiled(CARD)
    expect(decl(rules, '.adm-btn--primary', 'background')).toMatch(/^linear-gradient\(135deg, rgba\(var\(--nc-primary-rgb\), 1\)/)
    const dark = decl(rules, '.adm-btn--primary', 'color')!
    expect(contrast(over(dark, cyan()), cyan())).toBeGreaterThanOrEqual(4.5)
    expect(contrast(over(dark, red()), red()), 'the control: the dark text on the red').toBeLessThan(4.5)
    // the rule's subject is the button itself, under the sovereign theme, and not a locked one
    expect(decl(rules, 'body.theme-sovereign .adm-btn--primary:not(.adm-btn--fx-locked)', 'color')).toBe('var(--nc-on-primary)')
    expect(decl(rules, '.adm-btn--fx-locked', 'color')).toBe('rgba(203, 213, 225, 0.8)')
    // hover and focus change neither the button's fill nor its text colour, so the figures hold in every state
    const states = rules.filter((r) => r.selectors.some((s) => /^\.adm-btn(?:--primary)?:(?:hover|focus|focus-visible|active)$/.test(s)))
    expect(states.length, 'the control: the button has state rules to read').toBeGreaterThan(0)
    for (const r of states) for (const p of ['color', 'background', 'background-color']) expect(r.decls[p], `${r.selectors.join(', ')} ${p}`).toBeUndefined()
  })

  it("no compiled rule in these files sets the text colour of the page itself (body, html or :root as the rule's subject)", () => {
    // the control: a scoped `:global(a) b` compiles to `a` alone, which would colour the whole page's text, not the button
    const scopedGlobal = compileStyle({ source: ':global(body.theme-sovereign) .adm-btn--primary { color: var(--nc-on-primary); }', filename: 'X.vue', id: SCOPE, scoped: true })
    expect(pageColour(rulesOf(scopedGlobal.code))).toEqual(['body.theme-sovereign'])
    const offenders = [...STORY_FILES, APP, CARD, SHARED_DOOR].flatMap((f) => pageColour(compiled(f)).map((s) => `${path.basename(f)}: ${s}`))
    expect(offenders).toEqual([])
  })
})
