/**
 * V0685 85-OP: the operator page and Frame Commander read at WCAG 2.2 AA (1.4.3) in both built-in themes, fit a 390 px
 * screen, and name nothing the page may not show.
 * - Small text in the frame's primary colour: the neural cyan reads well above 4.5:1 on the page's dark, the sovereign red
 *   (#DC2626) 4.0:1. Each page names its accent text (--accent-text): unset, it is the primary; on the sovereign theme it is
 *   the theme's brighter red, which reads 4.5:1 or more on the page's dark and on its cards. Every rule of the two pages, and
 *   of the switch board Frame Commander draws, that colours text with the primary goes through it. The theme is unchanged.
 * - Text on a primary fill takes the theme's colour for it (--nc-on-primary: the page's dark on the cyan, white on the red).
 * - Labels the pages dimmed below 4.5:1 take the theme's muted or secondary text: the tab numbers, the names of the steps
 *   not reached yet (the dimming stays on the step's number) and the partner cards' host names.
 * - At 390 px the application form's two columns may shrink below the experience select's longest option, the four tabs
 *   fit one row, and the stacked license table's row heading takes the card's width; the Limits column keeps its short
 *   value on one line.
 * - The strings: no "below" for a form a registry that takes no applications does not draw, no unmeasured "sub-second"
 *   figure, and the built-in free operator plan in words in every bundle.
 * The styles are read as the build emits them: each <style> block compiled with compileStyle (scoped where it is), so a
 * selector the compiler rewrites is checked as rewritten. Nothing is laid out here; the order's browser passes measure the
 * pages at 1440 and 390 px in both themes.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { compileStyle, parse } from 'vue/compiler-sfc'
import { decl, styleRules, type StyleRule } from '@/test/sfcStyle'

const SRC = path.resolve(__dirname, '..')
const OP = path.join(__dirname, 'OperatorPage.vue')
const FC = path.join(__dirname, 'FrameCommander.vue')
const SB = path.join(SRC, 'components', 'frameCommander', 'FcSwitchBoard.vue')
const theme = fs.readFileSync(path.join(SRC, 'assets', 'styles', 'neural-command.css'), 'utf8')
const LOCALES = path.join(SRC, 'i18n', 'locales')
const LANGS = fs.readdirSync(LOCALES).filter((f) => f.endsWith('.json')).map((f) => f.slice(0, -5))
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const bundle = (lang: string): any => JSON.parse(fs.readFileSync(path.join(LOCALES, `${lang}.json`), 'utf8'))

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
const themed = (head: string, name: string): string => {
  const v = own(head, name) ?? own(NEURAL, name)
  expect(v, `${head} ${name}`).toBeDefined()
  return v!
}

const SCOPE = 'data-v-op85'
/** A component's styles as the build emits them: every <style> block compiled, scoped where the block is, selectors read without the scope attribute. */
function compiled(file: string): StyleRule[] {
  const { descriptor, errors } = parse(fs.readFileSync(file, 'utf8'), { filename: path.basename(file) })
  expect(errors, file).toEqual([])
  const css = descriptor.styles.map((s) => {
    const out = compileStyle({ source: s.content, filename: path.basename(file), id: SCOPE, scoped: !!s.scoped })
    expect(out.errors, file).toEqual([])
    return out.code
  }).join('\n')
  return styleRules(`<style>${css}</style>`).map((r) => ({ ...r, selectors: r.selectors.map((s) => s.split(`[${SCOPE}]`).join('')) }))
}
const fill = (decls: Record<string, string>) => decls['background-color'] ?? decls.background ?? ''

describe('the operator page and Frame Commander read at AA in both themes', () => {
  it('small text in the primary colour goes through the page accent, on both pages and the switch board', () => {
    for (const file of [OP, FC, SB]) {
      const rules = compiled(file)
      expect(rules.filter((r) => r.decls.color === 'var(--nc-primary)').flatMap((r) => r.selectors), path.basename(file)).toEqual([])
      expect(rules.filter((r) => r.decls.color === 'var(--accent-text, var(--nc-primary))').length, path.basename(file)).toBeGreaterThan(5)
    }
  })

  it("on the sovereign theme the accent is the theme's brighter red, which reads 4.5:1 where the red does not", () => {
    const setters = (file: string) => compiled(file).filter((r) => '--accent-text' in r.decls)
    expect(setters(OP).map((r) => [r.selectors, r.decls['--accent-text']])).toEqual([[['body.theme-sovereign .op'], 'var(--nc-primary-bright)']])
    expect(setters(FC).map((r) => [r.selectors, r.decls['--accent-text']])).toEqual([[['body.theme-sovereign .fc'], 'var(--nc-primary-bright)']])
    expect(setters(SB)).toEqual([])
    // a dimmed accent text is undimmed on the sovereign theme: the eyebrow's 0.85 takes the brighter red to 4.1:1
    const op = compiled(OP)
    expect(decl(op, '.op-eyebrow', 'opacity')).toBe('0.85')
    expect(decl(op, 'body.theme-sovereign .op-eyebrow', 'opacity')).toBe('1')
    for (const file of [OP, FC, SB]) {
      const dimmed = compiled(file).filter((r) => r.decls.color === 'var(--accent-text, var(--nc-primary))' && r.decls.opacity && Number(r.decls.opacity) < 1)
      for (const r of dimmed) for (const s of r.selectors) expect(decl(compiled(file), `body.theme-sovereign ${s}`, 'opacity'), s).toBe('1')
    }
    const red = themed(SOVEREIGN, '--nc-primary')
    const bright = themed(SOVEREIGN, '--nc-primary-bright')
    for (const ground of ['--nc-deep', '--nc-surface']) {
      expect(contrast(red, themed(SOVEREIGN, ground)), ground).toBeLessThan(4.5)
      expect(contrast(bright, themed(SOVEREIGN, ground)), ground).toBeGreaterThanOrEqual(4.5)
      expect(contrast(themed(NEURAL, '--nc-primary'), themed(NEURAL, ground)), ground).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('text on a primary fill takes the theme colour for it', () => {
    const cases: Array<[string, string]> = [
      [OP, '.op-btn-primary'], [OP, '.op-scope-corner--cloud'],
      [FC, '.fc-btn--primary'], [FC, '.fc-step.is-current .fc-step-num'],
      [FC, '.fc-check-input:checked + .fc-check-box'], [FC, '.fc-partner.is-on .fc-partner-check'],
    ]
    for (const [file, sel] of cases) {
      const rules = compiled(file)
      expect(fill(rules.find((r) => r.selectors.includes(sel) && fill(r.decls))?.decls ?? {}), sel).toMatch(/var\(--nc-primary\)/)
      expect(decl(rules, sel, 'color'), sel).toMatch(/^var\(--nc-on-primary, #0[46][0-9a-f]{4}\)$/)
    }
    for (const file of [OP, FC]) {
      const fixed = compiled(file).filter((r) => /^(?:linear-gradient\(90deg, )?var\(--nc-primary\)/.test(fill(r.decls)) && /^#[0-9a-f]{6}$/i.test(r.decls.color ?? ''))
      expect(fixed.flatMap((r) => r.selectors), path.basename(file)).toEqual([])
    }
    expect(contrast(themed(NEURAL, '--nc-on-primary'), themed(NEURAL, '--nc-primary'))).toBeGreaterThanOrEqual(4.5)
    expect(contrast(themed(SOVEREIGN, '--nc-on-primary'), themed(SOVEREIGN, '--nc-primary'))).toBeGreaterThanOrEqual(4.5)
  })

  it("dimmed labels read 4.5:1: the tab numbers, the steps not reached yet, the partner cards' host names", () => {
    const op = compiled(OP)
    const fc = compiled(FC)
    expect(decl(op, '.op-tab-eyebrow', 'opacity')).toBeUndefined()
    expect(decl(op, '.op-tab-eyebrow', 'color')).toBe('var(--nc-text-muted, #8f9399)')
    expect(decl(fc, '.fc-step:disabled', 'opacity')).toBeUndefined()
    expect(decl(fc, '.fc-step:disabled .fc-step-num', 'opacity')).toBe('0.5')
    expect(decl(fc, '.fc-partner-host', 'color')).toBe('var(--nc-text-secondary, #9aa0a6)')
    for (const head of [NEURAL, SOVEREIGN]) {
      for (const text of ['--nc-text-muted', '--nc-text-secondary']) {
        expect(contrast(themed(head, text), themed(head, '--nc-surface')), `${head} ${text}`).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it('at 390 px the form, the tabs and the stacked table fit; the Limits column keeps its value on one line', () => {
    const op = compiled(OP)
    expect(decl(op, '.op-form-row', 'grid-template-columns')).toBe('minmax(0, 1fr) minmax(0, 1fr)')
    expect(decl(op, '.op-form-row', 'grid-template-columns', '(max-width: 640px)')).toBe('minmax(0, 1fr)')
    expect(decl(op, '.op-form-field', 'min-width')).toBe('0')
    expect(decl(op, 'select.op-form-input', 'min-width')).toBe('0')
    expect(decl(op, 'select.op-form-input', 'width')).toBe('100%')
    expect(decl(op, '.op-tab', 'padding', '(max-width: 480px)')).toBe('10px 8px')
    expect(decl(op, '.op-tabs', 'padding', '(max-width: 480px)')).toBe('12px 0.75rem 0')
    expect(decl(op, '.op-model-table tbody th', 'width')).toBe('22%')
    expect(decl(op, '.op-model-table tbody th', 'width', '(max-width: 640px)')).toBe('auto')
    expect(decl(op, '.op-model-table tbody td:nth-of-type(3)', 'white-space')).toBe('nowrap')
  })
})

describe("the strings name nothing the page may not show", () => {
  it('no place on the page for a form that may not be drawn', () => {
    const PLACE: Record<string, RegExp> = { en: /\bbelow\b/i, de: /\bunten\b/i }
    for (const [lang, word] of Object.entries(PLACE)) {
      const b = bundle(lang)
      for (const [group, key] of [['cloud', 'sub'], ['cloud', 'step1'], ['selfHosted', 'sub']]) {
        expect(b.operatorPageView[group][key], `${lang} ${group}.${key}`).not.toMatch(word)
      }
      expect(b.frameCommanderView.hero.sub, `${lang} hero.sub`).not.toMatch(word)
    }
  })

  it('no unmeasured figure for the bridge between frames', () => {
    for (const lang of LANGS) expect(bundle(lang).operatorPageView.frames.asyncSpec1, lang).toBeUndefined()
    expect(fs.readFileSync(OP, 'utf8')).not.toContain('asyncSpec1')
  })

  it('the built-in free operator plan reads in words in every bundle, with its term', () => {
    expect(bundle('en').operatorPageView.model.planFree).toBe('Free, {term}')
    for (const lang of LANGS) {
      const free = bundle(lang).operatorPageView.model.planFree
      expect(typeof free, lang).toBe('string')
      expect(free.match(/\{\w+\}/g), lang).toEqual(['{term}'])
      expect(free, lang).not.toMatch(/operator-free/)
    }
  })
})
