import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

type Rule = { media: string | null; selectors: string[]; decls: Record<string, string> }
const STORY = path.resolve(__dirname)

/** Every rule of a component's scoped style block, with the media condition it sits under (null at the top level). */
function rules(file: string): Rule[] {
  const src = fs.readFileSync(path.isAbsolute(file) ? file : path.join(STORY, file), 'utf8')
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

const HERO = 'StoryHero.vue'
const WIDE = '(min-width: 1024px)'
const TABLET = '(min-width: 641px) and (max-width: 1023px)'
const PHONE = '(max-width: 640px)'
const XWIDE = '(min-width: 1600px)'

// V0688 G1: the treaty-network switch the globe shows to a visitor once it is open. The story hero moves the globe's layer to the
// right of a desktop screen (a quarter of the width, more on a wide one) and puts the close button back by the same amount, and
// puts the close button elsewhere on a tablet and a phone: the switch has to follow the close button at every width, or it
// stands off the page where nobody can reach it (measured on the branch's console against sbx-alpha: 1634 to 1784 px on a 1440 px
// screen). The switch takes the pointer like the close button does, and the older landing page gives it the pointer too.
const LEGACY = path.resolve(__dirname, '../../../views/LandingPage.vue')
const SW = '.shero-globe :deep(.aw-treaty-embedded)'
const CLOSE = '.shero-globe :deep(.aw-explore-close)'
const LEGEND = '.shero-globe :deep(.aw-treaty-embedded .aw-legend-row)'

describe('the globe\'s treaty-network switch follows the close button at every width (G1)', () => {
  it('a desktop screen brings the switch back by the same amount as the close button', () => {
    expect(decl(HERO, CLOSE, 'right', WIDE)).toBe('calc(var(--shero-shift) + 16px)')
    expect(decl(HERO, SW, 'right', WIDE)).toBe(decl(HERO, CLOSE, 'right', WIDE))
    // the shift itself is a variable, so a wide screen's own value reaches the switch with no rule of its own
    expect(decl(HERO, '.shero-globe', '--shero-shift', XWIDE)).toBeTruthy()
    expect(decl(HERO, SW, 'right', XWIDE)).toBeUndefined()
  })

  it('a tablet puts the switch on the close button\'s row, to its left, with no legend line', () => {
    // the close button's row lies below the doors; a box above it covered the third door on a 768 to 820 px screen
    expect(decl(HERO, SW, 'top', TABLET)).toBe('auto')
    expect(decl(HERO, SW, 'bottom', TABLET)).toBe(decl(HERO, CLOSE, 'bottom', TABLET))
    expect(decl(HERO, CLOSE, 'bottom', TABLET)).toBe('calc(160px + 2.5rem)')
    expect(decl(HERO, CLOSE, 'right', TABLET)).toBe('1.5rem')
    const right = decl(HERO, SW, 'right', TABLET) ?? ''
    expect(right).toMatch(/^calc\(1\.5rem \+ (\d+(\.\d+)?)rem\)$/)
    // clear of the longest close-button text of the nine languages (about 11 rem with its padding)
    expect(Number(right.match(/\+ (\d+(\.\d+)?)rem/)![1])).toBeGreaterThanOrEqual(12)
    expect(decl(HERO, LEGEND, 'display', TABLET)).toBe('none')
    // and nowhere else is the legend line hidden
    expect(decl(HERO, LEGEND, 'display', WIDE)).toBeUndefined()
    expect(decl(HERO, LEGEND, 'display', PHONE)).toBeUndefined()
  })

  it('a phone puts the switch in the middle of the band, above the close button', () => {
    expect(decl(HERO, CLOSE, 'left', PHONE)).toBe('50%')
    expect(decl(HERO, SW, 'left', PHONE)).toBe('50%')
    expect(decl(HERO, SW, 'transform', PHONE)).toBe('translateX(-50%)')
    expect(decl(HERO, SW, 'top', PHONE)).toBe('auto')
    expect(decl(HERO, SW, 'right', PHONE)).toBe('auto')
    const close = decl(HERO, CLOSE, 'bottom', PHONE) ?? ''
    const sw = decl(HERO, SW, 'bottom', PHONE) ?? ''
    expect(close).toBe('calc(8vh + 3rem)')
    expect(sw).toMatch(/^calc\(8vh \+ (\d+(\.\d+)?)rem\)$/)
    expect(Number(sw.match(/(\d+(\.\d+)?)rem/)![1])).toBeGreaterThan(3 + 1.75)
  })

  it('the switch takes the pointer wherever the globe lets the close button take it', () => {
    const rule = rules(HERO).find((r) => r.media === null && r.selectors.includes(SW))
    expect(rule?.decls['pointer-events']).toBe('auto !important')
    const legacy = fs.readFileSync(LEGACY, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
    expect(legacy).toMatch(/\.lp-globe-bg :deep\(\.aw-treaty-embedded\)\s*\{\s*pointer-events: auto !important/)
  })

  it('the base rule of the switch stays right 16px in the globe\'s own file: it is the value the hero overrides', () => {
    const globe = fs.readFileSync(path.resolve(__dirname, '../../../views/AgentWorldCesium.vue'), 'utf8')
    expect(globe).toMatch(/\.aw-treaty-embedded \{\s*position: absolute; top: 118px; right: 16px;/)
  })
})
