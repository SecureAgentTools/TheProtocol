// V0685 85-LC2: the story page's layout rules, read from each component's own style block (happy-dom computes no layout,
// so the rule is what a test can hold): one content edge for the header, the hero, every section and the footer; the
// globe beside the text on a wide screen and in its own band under the doors on a phone; the header in one row on a phone,
// down to 360 px; the headline on even lines. RED on 6c4816664.
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const DIR = path.resolve(__dirname)
type Rule = { media: string | null; selectors: string[]; decls: Record<string, string> }

/** Every rule of a component's scoped style block, with the media condition it sits under (null at the top level). */
function rules(file: string): Rule[] {
  const src = fs.readFileSync(path.join(DIR, file), 'utf8')
  const css = (src.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')
  const out: Rule[] = []
  const walk = (text: string, media: string | null) => {
    let i = 0
    while (i < text.length) {
      const open = text.indexOf('{', i)
      if (open < 0) break
      const head = text.slice(i, open).trim()
      let depth = 1
      let j = open + 1
      while (j < text.length && depth > 0) {
        if (text[j] === '{') depth++
        else if (text[j] === '}') depth--
        j++
      }
      const body = text.slice(open + 1, j - 1)
      if (head.startsWith('@media')) walk(body, head.replace(/^@media\s*/, '').trim())
      else if (!head.startsWith('@')) {
        const decls: Record<string, string> = {}
        for (const d of body.split(';')) {
          const k = d.indexOf(':')
          if (k > 0) decls[d.slice(0, k).trim()] = d.slice(k + 1).trim()
        }
        out.push({ media, selectors: head.split(',').map((s) => s.trim()), decls })
      }
      i = j
    }
  }
  walk(css, null)
  return out
}

/** The value a selector declares for a property under one media condition (the last rule wins, as in CSS). */
function decl(file: string, selector: string, prop: string, media: string | null = null): string | undefined {
  let v: string | undefined
  for (const r of rules(file)) if (r.media === media && r.selectors.includes(selector) && prop in r.decls) v = r.decls[prop]
  return v
}

/** [left, right] padding a selector declares under one media condition, from the shorthand and the longhands. */
function padX(file: string, selector: string, media: string | null = null): [string, string] | undefined {
  const p = decl(file, selector, 'padding', media)
  let lr: [string, string] | undefined
  if (p) {
    const v = p.split(/\s+/)
    lr = v.length === 1 ? [v[0], v[0]] : v.length === 4 ? [v[3], v[1]] : [v[1], v[1]]
  }
  const l = decl(file, selector, 'padding-left', media)
  const r = decl(file, selector, 'padding-right', media)
  if (l || r) lr = [l ?? lr?.[0] ?? '0', r ?? lr?.[1] ?? '0']
  return lr
}

const isZero = (v: string) => /^0(px|rem)?$/.test(v)
const EDGE = [
  { name: 'header', file: 'StoryHeader.vue', inner: '.sh-inner', outer: '.sh' },
  { name: 'hero', file: 'StoryHero.vue', inner: '.shero-inner', outer: '.shero' },
  { name: 'section', file: 'StorySection.vue', inner: '.ssec-inner', outer: '.ssec' },
  { name: 'footer', file: 'StoryFooter.vue', inner: '.sfoot-inner', outer: '.sfoot' },
]

describe('V0685 85-LC2 one content edge', () => {
  it('the header, the hero, every section and the footer share the 1180 px container and its 2rem gutter', () => {
    for (const e of EDGE) {
      // V0685 85-LC4: the edge is the page's --story-edge (1180 px, and wider from a 1600 px screen)
      expect(decl(e.file, e.inner, 'max-width'), e.name).toBe('var(--story-edge, 1180px)')
      expect(padX(e.file, e.inner), e.name).toEqual(['2rem', '2rem'])
      // a gutter on the wrapper as well would move the edge again
      const outer = padX(e.file, e.outer)
      expect(outer === undefined || (isZero(outer[0]) && isZero(outer[1])), `${e.name} wrapper`).toBe(true)
    }
  })

  it('at 900 px and below they share the 1.25rem gutter', () => {
    for (const e of EDGE) {
      expect(padX(e.file, e.inner, '(max-width: 900px)'), e.name).toEqual(['1.25rem', '1.25rem'])
      const outer = padX(e.file, e.outer, '(max-width: 900px)')
      expect(outer === undefined || (isZero(outer[0]) && isZero(outer[1])), `${e.name} wrapper`).toBe(true)
    }
  })
})

describe('V0685 85-LC2 the globe placed beside the text, and on a phone under the doors, never behind them', () => {
  const pct = (v: string | undefined, fn: 'translateX' | 'translateY') => {
    const m = v?.match(new RegExp(`^${fn}\\(\\s*(\\d+(?:\\.\\d+)?)%\\s*\\)$`))
    return m ? Number(m[1]) : null
  }

  it('from 1024 px it moves right of the text column, its stars fading toward the text', () => {
    expect(pct(decl('StoryHero.vue', '.shero-globe', 'transform', '(min-width: 1024px)'), 'translateX')).toBeGreaterThan(0)
    expect(decl('StoryHero.vue', '.shero-globe', 'mask-image', '(min-width: 1024px)')).toMatch(/^linear-gradient\(90deg, transparent 0,/)
  })

  it('on a phone it is its own band after the text: the hero a column, the band in the flow after the doors', () => {
    const P = '(max-width: 640px)'
    expect(decl('StoryHero.vue', '.shero', 'flex-direction', P)).toBe('column')
    expect(decl('StoryHero.vue', '.shero-globe', 'position', P)).toBe('relative')
    expect(decl('StoryHero.vue', '.shero-globe', 'inset', P)).toBe('auto')
    expect(Number(decl('StoryHero.vue', '.shero-globe', 'order', P))).toBeGreaterThan(0)
    // no transform: the band is placed by the flow, not pushed down behind the doors
    expect(decl('StoryHero.vue', '.shero-globe', 'transform', P)).toBeUndefined()
  })

  it("the band's height and its offsets are all in vh, so the globe's edge keeps the same gap under the last door on every phone", () => {
    const P = '(max-width: 640px)'
    const vh = (v: string | undefined) => Number(v?.match(/^(-?\d+(?:\.\d+)?)vh$/)?.[1] ?? Number.NaN)
    const height = vh(decl('StoryHero.vue', '.shero-globe', 'height', P))
    const [top, , bottom] = (decl('StoryHero.vue', '.shero-globe', 'margin', P) ?? '').split(/\s+/)
    expect(height).toBeGreaterThan(0)
    // the band's upper half lies under the text (and is transparent there); the hero cuts part of its lower half
    expect(vh(top)).toBeLessThan(0)
    expect(-vh(top)).toBeLessThanOrEqual(height / 2)
    expect(vh(bottom)).toBeLessThan(0)
    // transparent wherever a door is: the doors end the text's bottom padding above the text's bottom edge, and on any phone
    // from 640 to 1000 px tall the band stays transparent until below them
    const mask = decl('StoryHero.vue', '.shero-globe', 'mask-image', P) ?? ''
    const m = mask.match(/^linear-gradient\(180deg, transparent 0, transparent (\d+)%, #000 (\d+)%\)$/)
    expect(m, mask).not.toBeNull()
    const pad = (decl('StoryHero.vue', '.shero-inner', 'padding', '(max-width: 900px)') ?? '').split(/\s+/)[2] ?? ''
    expect(pad).toMatch(/^\d+(\.\d+)?rem$/)
    const doorsAbove = parseFloat(pad) * 16
    for (const vhPx of [6.4, 6.67, 8.44, 9.15, 10]) {
      const clear = Number(m![1]) / 100 * height * vhPx
      const doorsEnd = -vh(top) * vhPx - doorsAbove
      expect(clear, `${Math.round(vhPx * 100)} px tall`).toBeGreaterThan(doorsEnd)
    }
    expect(Number(m![2])).toBeGreaterThan(Number(m![1]))
  })

  it("on a phone the globe's explore chip and its map credit stay above the hero's cut", () => {
    const P = '(max-width: 640px)'
    const [, , bottom] = (decl('StoryHero.vue', '.shero-globe', 'margin', P) ?? '').split(/\s+/)
    const cut = (bottom ?? '').replace(/^-/, '')
    expect(cut).toMatch(/vh$/)
    expect(decl('StoryHero.vue', '.shero-globe :deep(.aw-explore-overlay)', 'align-items', P)).toBe('flex-end')
    expect(decl('StoryHero.vue', '.shero-globe :deep(.aw-explore-overlay)', 'padding-bottom', P)).toMatch(new RegExp(`^calc\\(${cut} \\+ `))
    expect(decl('StoryHero.vue', '.shero-globe :deep(.aw-attribution)', 'bottom', P)).toMatch(new RegExp(`^calc\\(${cut} \\+ `))
  })

  it('between the two it keeps its place behind the hero, and the globe itself is untouched (no size or opacity change)', () => {
    expect(decl('StoryHero.vue', '.shero-globe', 'transform')).toBeUndefined()
    expect(decl('StoryHero.vue', '.shero-globe', 'inset')).toBe('0')
    expect(decl('StoryHero.vue', '.shero-globe', 'opacity')).toBe('0.85')
  })
})

describe('V0685 85-LC2 the phone header and the headline', () => {
  it('on a phone the header keeps one row: the word Live and its separator give way, the dot and the release stay', () => {
    const phone = rules('StoryHeader.vue').filter((r) => r.media === '(max-width: 560px)')
    const hidden = phone.filter((r) => r.decls.display === 'none').flatMap((r) => r.selectors)
    expect(hidden).toEqual(expect.arrayContaining(['.sh-pill-live', '.sh-pill-sep']))
    for (const keep of ['.sh-pill-release', '.sh-dot', '.sh-register', '.sh-burger']) {
      expect(hidden.includes(keep), keep).toBe(false)
    }
    // the menu button shows from 1023 px down, so the five links stay reachable from the one row
    expect(decl('StoryHeader.vue', '.sh-burger', 'display', '(max-width: 1023px)')).toBe('inline-flex')
  })

  it('the header keeps one row down to a 360 px phone: tighter gaps and paddings under 400 px, nothing more hidden', () => {
    const N = '(max-width: 400px)'
    const rem = (v: string | undefined) => Number(v?.match(/^(\d+(?:\.\d+)?)rem$/)?.[1] ?? Number.NaN)
    expect(rem(decl('StoryHeader.vue', '.sh-left', 'gap', N))).toBeLessThan(rem(decl('StoryHeader.vue', '.sh-left', 'gap')))
    expect(rem(padX('StoryHeader.vue', '.sh-register', N)?.[0])).toBeLessThan(rem(padX('StoryHeader.vue', '.sh-register')?.[0]))
    expect(rem(padX('StoryHeader.vue', '.sh-pill', N)?.[0])).toBeLessThan(rem(padX('StoryHeader.vue', '.sh-pill')?.[0]))
    expect(rem(decl('StoryHeader.vue', '.sh-pill-release', 'min-width', N))).toBeLessThan(rem(decl('StoryHeader.vue', '.sh-pill-release', 'min-width')))
    // the release keeps room for "V0685" (five mono glyphs at 0.66rem, 0.6em each plus 0.08em tracking: 2.24rem)
    expect(rem(decl('StoryHeader.vue', '.sh-pill-release', 'min-width', N))).toBeGreaterThanOrEqual(2.24)
    const hidden = rules('StoryHeader.vue').filter((r) => r.media === N && r.decls.display === 'none')
    expect(hidden, 'nothing else gives way').toHaveLength(0)
  })

  it('the headline sits on even lines in a measure wider than the lead, and the lead avoids a lone last word', () => {
    expect(decl('StoryHero.vue', '.shero-h1', 'text-wrap')).toBe('balance')
    expect(decl('StoryHero.vue', '.shero-h1', 'max-width')).toBe('39rem')
    expect(decl('StoryHero.vue', '.shero-lead', 'max-width')).toBe('33rem')
    expect(decl('StoryHero.vue', '.shero-lead', 'text-wrap')).toBe('pretty')
  })
})
