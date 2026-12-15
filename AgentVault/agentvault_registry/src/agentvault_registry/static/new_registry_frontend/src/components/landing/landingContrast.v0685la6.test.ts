import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0685 85-LA6: the landing's muted caption colours reach WCAG AA (4.5:1) on the dark surface.
 *
 * The page keeps its muted greys, greens and white tints for captions, labels and notes. Three tokens now carry them
 * (--lp-caption, --lp-caption-dim, --lp-caption-ok, defined on the .lp root) and this test computes their contrast
 * ratio, then reads every text colour the landing's styles write and fails on a muted one that is below 4.5:1.
 *
 * "The dark surface" is every ground a caption sits on: the page root (#060810), the card token (--nc-surface, the
 * lightest dark ground), and the root under the two soft tints the page draws behind text (12 % of the primary colour,
 * in the neural cyan and in the sovereign red, and 4 % white). Text colours that are NOT muted captions are measured and
 * named, not hidden: the three dark inks that sit on bright fills, one decorative separator glyph, and the tinted
 * accent and status colours (the enforcement ladder, the purple links, the error line), listed in TINTED below.
 */

const SRC = path.resolve(__dirname, '..', '..')
const LANDING_FILES = [
  'views/LandingPage.vue',
  'components/landing/LandingDiscovery.vue',
  'components/landing/LandingSurfaces.vue',
  'components/landing/LandingSdkLine.vue',
  'components/landing/LandingWhatsNew.vue',
  'components/landing/ShowcaseChat.vue',
]

type RGBA = [number, number, number, number]

function lin(c: number): number {
  const s = c / 255
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
}
function lum(rgb: number[]): number {
  return 0.2126 * lin(rgb[0]!) + 0.7152 * lin(rgb[1]!) + 0.0722 * lin(rgb[2]!)
}
function ratio(a: number[], b: number[]): number {
  const x = lum(a) + 0.05
  const y = lum(b) + 0.05
  return Math.max(x, y) / Math.min(x, y)
}
function parse(v: string): RGBA | null {
  const t = v.trim().toLowerCase()
  let m = /^#([0-9a-f]{3})$/.exec(t)
  if (m) return [...m[1]!.split('').map((c) => parseInt(c + c, 16)), 1] as RGBA
  m = /^#([0-9a-f]{6})$/.exec(t)
  if (m) { const h = m[1]!; return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), 1] }
  m = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/.exec(t)
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])]
  return null
}
function blend(fg: RGBA, bg: number[]): number[] {
  return [0, 1, 2].map((i) => Math.round(fg[3] * fg[i]! + (1 - fg[3]) * bg[i]!))
}
function tint(alpha: number, rgb: number[], root: number[]): number[] {
  return blend([rgb[0]!, rgb[1]!, rgb[2]!, alpha], root)
}

function read(rel: string): string {
  return fs.readFileSync(path.join(SRC, rel), 'utf8')
}
/** Every style block of a file, as the rules inside it: [selector, body]. */
function rules(file: string): Array<[string, string]> {
  const css = [...read(file).matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]!).join('\n').replace(/\/\*[\s\S]*?\*\//g, '')
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1]!.trim(), m[2]!] as [string, string])
}

const ROOT_RULE = rules('views/LandingPage.vue').find(([sel, body]) => sel.endsWith('.lp') && /background\s*:/.test(body))!
const ROOT = parse(/background\s*:\s*([^;]+);/.exec(ROOT_RULE[1])![1]!)!.slice(0, 3)
const CARD = parse(/--nc-surface\s*:\s*(#[0-9a-fA-F]{6})/.exec(fs.readFileSync(path.join(SRC, 'assets/styles/neural-command.css'), 'utf8'))![1]!)!.slice(0, 3)
const SURFACES: Array<[string, number[]]> = [
  ['the page root', ROOT],
  ['the card token', CARD],
  ['root under 12 % neural cyan', tint(0.12, [0, 210, 210], ROOT)],
  ['root under 12 % sovereign red', tint(0.12, [220, 38, 38], ROOT)],
  ['root under 4 % white', tint(0.04, [255, 255, 255], ROOT)],
]

/** The three dark inks on bright fills, and the one decorative glyph. Named by class; each is checked below. */
const INK_ON_FILL = ['mcp-announce-badge', 'pt-cta', 'fg-cta']
const DECORATIVE = ['lsd-sep']
/** Accent and status colours with a hue (not muted greys or greens), measured below 4.5:1 and left as designed. */
const TINTED = [
  '#a02020', '#cc1020', '#a05020', '#a07a20', '#dc003c', '#ff1744', '#8b5cf6',
  'rgba(245,180,30,0.4)', 'rgba(139,92,246,0.7)', 'rgba(139,92,246,0.85)', 'rgba(139,92,246,1)',
  'rgba(240,70,70,0.8)', 'rgba(199,154,74,0.7)', 'rgba(198,120,221,0.8)',
]

function worst(p: RGBA): number {
  return Math.min(...SURFACES.map(([, s]) => ratio(blend(p, s), s)))
}
/** neutral = a grey or a low-saturation tint; ok = a green; tinted = anything with a hue. */
function klass(p: RGBA): 'neutral' | 'ok' | 'tinted' {
  const [r, g, b] = p
  if (g - r >= 12 && g - b >= 12) return 'ok'
  return Math.max(r, g, b) - Math.min(r, g, b) <= 48 ? 'neutral' : 'tinted'
}

interface Decl { file: string; sel: string; value: string }
/** Every literal (not var()) `color:` declaration of the landing's styles. */
function colorDecls(): Decl[] {
  const out: Decl[] = []
  for (const f of LANDING_FILES) {
    for (const [sel, body] of rules(f)) {
      for (const m of body.matchAll(/(?<![-a-z])color\s*:\s*([^;}]+)/g)) {
        if (parse(m[1]!)) out.push({ file: f, sel: sel.split('\n').pop()!.trim(), value: m[1]!.trim() })
      }
    }
  }
  return out
}
const hasClass = (sel: string, names: string[]) => names.some((n) => new RegExp(`\\.${n}(?![-\\w])`).test(sel))

describe('85-LA6: the contrast arithmetic', () => {
  it('matches the WCAG examples (a positive control for everything below)', () => {
    expect(ratio([255, 255, 255], [0, 0, 0])).toBeCloseTo(21, 5)
    expect(ratio([119, 119, 119], [255, 255, 255])).toBeCloseTo(4.48, 2) // #777 on white: the classic just-below-AA grey
    expect(ratio([118, 118, 118], [255, 255, 255])).toBeGreaterThanOrEqual(4.5) // #767676: the lightest AA grey on white
  })
  it('reads the page root and the card token from the sources', () => {
    expect(ROOT).toEqual([6, 8, 16])
    expect(CARD).toEqual([19, 24, 37])
  })
})

describe('85-LA6: the three caption tokens', () => {
  const rootTokens = (() => {
    const out: Record<string, string> = {}
    for (const [sel, body] of rules('views/LandingPage.vue')) {
      if (sel !== '.lp') continue
      for (const m of body.matchAll(/(--lp-caption[a-z-]*)\s*:\s*([^;]+);/g)) out[m[1]!] = m[2]!.trim()
    }
    return out
  })()

  it('are defined on the .lp root: caption, caption-dim and caption-ok', () => {
    expect(Object.keys(rootTokens).sort()).toEqual(['--lp-caption', '--lp-caption-dim', '--lp-caption-ok'])
  })
  for (const name of ['--lp-caption', '--lp-caption-dim', '--lp-caption-ok']) {
    for (const [what, surface] of SURFACES) {
      it(`${name} reads at least 4.5:1 on ${what}`, () => {
        const p = parse(rootTokens[name]!)!
        expect(ratio(p, surface)).toBeGreaterThanOrEqual(4.5)
      })
    }
  }
  it('every var() use of a token carries a fallback equal to the token (a component rendered outside .lp reads the same)', () => {
    let n = 0
    for (const f of LANDING_FILES) {
      for (const m of read(f).matchAll(/var\((--lp-caption[a-z-]*)\s*(?:,\s*([^)]*))?\)/g)) {
        n++
        expect(m[2]?.trim(), `${f} ${m[1]}`).toBe(rootTokens[m[1]!])
      }
    }
    expect(n).toBeGreaterThan(100)
  })
  it('each of the three is used by the landing', () => {
    const text = LANDING_FILES.map(read).join('\n')
    expect(Object.keys(rootTokens)).toHaveLength(3)
    for (const name of Object.keys(rootTokens)) expect(text.split(`var(${name},`).length - 1, name).toBeGreaterThan(0)
  })
})

describe('85-LA6: no muted caption colour on the landing is below 4.5:1', () => {
  it('every literal grey, low-saturation tint and green text colour passes on every surface', () => {
    const bad = colorDecls()
      .filter((d) => !hasClass(d.sel, [...INK_ON_FILL, ...DECORATIVE]))
      .filter((d) => {
        const p = parse(d.value)!
        return lum(p.slice(0, 3)) > lum(CARD) && klass(p) !== 'tinted' && worst(p) < 4.5
      })
      .map((d) => `${d.file} ${d.sel}: ${d.value} (${worst(parse(d.value)!).toFixed(2)})`)
    expect(bad).toEqual([])
  })

  it('the tinted accent and status colours are exactly the named list, and none of them is a grey or a green', () => {
    const failing = new Set(
      colorDecls()
        .filter((d) => !hasClass(d.sel, [...INK_ON_FILL, ...DECORATIVE]))
        .filter((d) => { const p = parse(d.value)!; return lum(p.slice(0, 3)) > lum(CARD) && worst(p) < 4.5 })
        .map((d) => d.value.toLowerCase()),
    )
    expect([...failing].sort()).toEqual([...TINTED].map((v) => v.toLowerCase()).sort())
    for (const v of TINTED) expect(klass(parse(v)!), v).toBe('tinted')
  })

  it('a dark ink on a bright fill reads at least 4.5:1 on its own fill', () => {
    for (const cls of INK_ON_FILL) {
      const [sel, body] = rules('views/LandingPage.vue').find(([s]) => new RegExp(`^\\.${cls}$`).test(s))!
      const ink = parse(/(?<![-a-z])color\s*:\s*([^;]+);/.exec(body)![1]!)!
      const bg = /background\s*:\s*([^;]+);/.exec(body)![1]!
      const stops = [...bg.matchAll(/#[0-9a-fA-F]{6}\b/g)].map((m) => parse(m[0])!.slice(0, 3))
      const cy = /rgba\(var\(--nc-primary-rgb\),\s*([\d.]+)\)/.exec(bg)
      if (cy) stops.push(tint(Number(cy[1]), [0, 210, 210], ROOT))
      expect(stops.length, `${sel} fill`).toBeGreaterThan(0)
      for (const s of stops) expect(ratio(ink, s), `${sel} on ${s}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('the decorative separator glyph is hidden from assistive technology', () => {
    expect(read('components/landing/LandingSdkLine.vue')).toMatch(/<span class="lsd-sep" aria-hidden="true">/)
  })

  it('no separator rule is left without markup (three were dead CSS at 1.2 to 1.9:1 and are gone)', () => {
    const css = rules('views/LandingPage.vue').map(([s]) => s).join('\n')
    expect(css).not.toMatch(/\.(?:as|bm|pt)-stat-sep\b/)
  })
})
