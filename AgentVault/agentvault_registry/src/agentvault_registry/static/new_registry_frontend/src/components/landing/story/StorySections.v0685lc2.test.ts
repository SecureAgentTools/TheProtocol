// V0685 85-LC2: sections 2 to 7 in the page's own type and lines, read from each component's style block (happy-dom
// computes no layout, so the rule is what a test can hold), and section 6's supply figure read like the hero's.
//  1. The section titles are the hero's light Plex.
//  2. The cards are hairlines, not boxes: a line over each card and no border box, rounding, fill or shadow; the bands
//     (the status line, the fee maths, the blueprint index) sit between two lines; the one featured block has an accent
//     line at its side. No card title is heavier than 500, and a card that is a link lights its line on hover and focus.
//  3. The status dot tells its state by its shape as well as its colour: an open ring while read, half filled, filled.
//  4. Section 6's supply figure is the hero's reading (Δ 0 only for a read 0, a small drift never shown as 0, a dash until
//     read) and its door is the public auditor, in a new tab.
//  5. The last boxes go and nothing reads as cut off: the blueprint figures on one line (two by two on a phone), the install
//     block's longer lines scroll with a soft edge where there is more, section 2's strips and verify links as hairlines,
//     and no second line inside the physical AI block.
//  6. The discovery block in section 2 takes the story's type (the classic page keeps its look): the kicker, the light
//     title and the lead as a section's, its door as the hero's, lit in the frame's own colour.
//  7. The firms and agents there wear the story's dress (the explore page and the classic landing keep their cards): a
//     hairline above each card instead of a box, the marks as words in the page's inks, the frame's one colour for the
//     bond and how far it has matured, the firms' doors as words; each rule outranks the shared card's states it meets.
// RED on 6c4816664.
import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  return { useRegistryConfig: () => ({ config: ref({}) }) }
})
vi.mock('@/composables/landing/useStoryLive', async () => {
  const { ref } = await import('vue')
  const stats = ref<Record<string, unknown>>({ registries: null, agents: null, events: null, drift: null })
  return {
    useHeroStats: () => ({ stats }),
    useLegendClasses: () => ({ classes: ref([]), read: ref('ok') }),
    useRegulatorFacts: () => ({ facts: ref(null) }),
    useBuildFacts: () => ({ mcp: ref(null), proxy: ref(null), iso: ref(null) }),
    __stats: stats,
  }
})

import * as live from '@/composables/landing/useStoryLive'
import { AUDITOR_URL } from '@/services/landing/story'
import StoryCheck from './StoryCheck.vue'

const stats = (live as unknown as { __stats: { value: Record<string, unknown> } }).__stats

type Rule = { media: string | null; selectors: string[]; decls: Record<string, string> }
/** Every rule of a component's scoped style block, with the media condition it sits under (null at the top level). */
function rules(file: string): Rule[] {
  const src = fs.readFileSync(path.resolve(__dirname, file), 'utf8')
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
      while (j < text.length && depth > 0) { if (text[j] === '{') depth++; else if (text[j] === '}') depth--; j++ }
      const body = text.slice(open + 1, j - 1)
      if (head.startsWith('@media')) walk(body, head.replace(/^@media\s*/, '').trim())
      else if (!head.startsWith('@')) {
        const decls: Record<string, string> = {}
        for (const d of body.split(';')) { const k = d.indexOf(':'); if (k > 0) decls[d.slice(0, k).trim()] = d.slice(k + 1).trim() }
        out.push({ media, selectors: head.split(',').map((x) => x.trim()), decls })
      }
      i = j
    }
  }
  walk(css, null)
  return out
}
/** The value a selector declares for a property at the top level (the last rule wins, as in CSS). */
function decl(file: string, selector: string, prop: string): string | undefined {
  let v: string | undefined
  for (const r of rules(file)) if (r.media === null && r.selectors.includes(selector) && prop in r.decls) v = r.decls[prop]
  return v
}
/** Every declaration of every rule whose selector is the given one or one of its states (:hover, :focus-visible). */
function declsOf(file: string, selector: string): Record<string, string>[] {
  const own = (x: string) => x === selector || x.startsWith(`${selector}:`)
  return rules(file).filter((r) => r.selectors.some(own)).map((r) => r.decls)
}

const HAIRLINE = /^1px solid rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/
const BOX = ['border', 'border-radius', 'background', 'background-color', 'box-shadow', 'border-left', 'border-right', 'border-bottom']
const CARDS: Array<[string, string]> = [
  ['StoryCapCard.vue', '.scap'],
  ['StoryConnect.vue', '.scon-card'],
  ['StoryCheck.vue', '.schk-card'],
  ['StoryBlueprints.vue', '.sbp-card'],
  ['StoryRunYourOwn.vue', '.srun-door'],
]
const BANDS: Array<[string, string]> = [
  ['StoryLiveProof.vue', '.sproof-status'],
  ['StoryMath.vue', '.smath'],
  ['StoryBlueprints.vue', '.sbp-index'],
]
const TITLES: Array<[string, string]> = [
  ['StoryCapCard.vue', '.scap-title'], ['StoryConnect.vue', '.scon-title'], ['StoryConnect.vue', '.scon-physical-title'],
  ['StoryCheck.vue', '.schk-title'], ['StoryRunYourOwn.vue', '.srun-door-title'], ['StoryMath.vue', '.smath-title'],
  ['StoryBlueprints.vue', '.sbp-card-name'],
]

describe('1. the section titles are the hero\'s light Plex (V0685 85-LC2)', () => {
  it('a section title has the hero title\'s weight', () => {
    const hero = decl('StoryHero.vue', '.shero-h1', 'font-weight')
    expect(hero, 'its control: the hero title is read').toBe('300')
    expect(decl('StorySection.vue', '.ssec-title', 'font-weight')).toBe(hero)
  })
})

describe('2. the cards are hairlines, not boxes (V0685 85-LC2)', () => {
  it('a line over each card, and no box, rounding, fill or shadow, in any state', () => {
    for (const [file, sel] of CARDS) {
      expect(decl(file, sel, 'border-top'), `${sel} line`).toMatch(HAIRLINE)
      for (const d of declsOf(file, sel)) for (const p of BOX) expect(d[p], `${sel} ${p}`).toBeUndefined()
      // the text starts on the column's edge, under the line
      const pad = (decl(file, sel, 'padding') ?? '').split(/\s+/)
      expect(pad.length === 3 && pad[1] === '0', `${sel} padding ${pad.join(' ')}`).toBe(true)
    }
  })

  it('the bands sit between two lines, with no box', () => {
    for (const [file, sel] of BANDS) {
      expect(decl(file, sel, 'border-top'), `${sel} top`).toMatch(HAIRLINE)
      expect(decl(file, sel, 'border-bottom'), `${sel} bottom`).toMatch(HAIRLINE)
      for (const d of declsOf(file, sel)) for (const p of ['border', 'border-radius', 'background', 'background-color', 'box-shadow']) {
        expect(d[p], `${sel} ${p}`).toBeUndefined()
      }
    }
  })

  it('the one featured block has an accent line at its side and no box', () => {
    expect(decl('StoryConnect.vue', '.scon-physical', 'border-left')).toBe('1px solid var(--nc-primary)')
    for (const d of declsOf('StoryConnect.vue', '.scon-physical')) for (const p of ['border', 'border-radius', 'background', 'box-shadow']) expect(d[p], p).toBeUndefined()
  })

  it('no card title is heavier than 500', () => {
    for (const [file, sel] of TITLES) expect(Number(decl(file, sel, 'font-weight')), sel).toBeLessThanOrEqual(500)
  })

  it('a card that is a link lights its line on hover and on keyboard focus', () => {
    for (const [file, sel] of [['StoryBlueprints.vue', '.sbp-card'], ['StoryRunYourOwn.vue', '.srun-door']] as const) {
      for (const st of [':hover', ':focus-visible']) expect(decl(file, `${sel}${st}`, 'border-top-color'), `${sel}${st}`).toBe('var(--nc-primary)')
    }
  })
})

describe('3. the status dot tells its state by shape as well as colour (V0685 85-LC2)', () => {
  const F = 'StoryLiveProof.vue'
  it('an open ring while the services are read', () => {
    expect(decl(F, '.sproof-dot', 'background')).toBe('transparent')
    expect(decl(F, '.sproof-dot', 'border')).toMatch(/^1(\.\d+)?px solid /)
    expect(decl(F, '.sproof-dot', 'border-radius')).toBe('50%')
  })
  it('filled when all are up, half filled when some are not', () => {
    const up = decl(F, '.sproof-dot--up', 'background')
    expect(up).toBe(decl(F, '.sproof-dot--up', 'border-color'))
    const partial = decl(F, '.sproof-dot--partial', 'background') ?? ''
    const colour = decl(F, '.sproof-dot--partial', 'border-color')
    expect(partial).toBe(`linear-gradient(90deg, ${colour} 50%, transparent 50%)`)
  })
  it('its control: the dot carries its verdict as its class', () => {
    const src = fs.readFileSync(path.resolve(__dirname, F), 'utf8')
    expect(src).toContain(':class="`sproof-dot--${verdict}`"')
  })
})

describe("4. section 6's supply figure is the hero's reading (V0685 85-LC2)", () => {
  async function mountCheck(drift: unknown) {
    stats.value = { registries: null, agents: null, events: null, drift }
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    await router.push('/')
    const w = mount(StoryCheck, { global: { plugins: [router] } })
    await flushPromises()
    return w
  }
  const value = (w: Awaited<ReturnType<typeof mountCheck>>) => w.find('[data-testid=story-check-supply-value]')

  it('a read 0 says Δ 0, with the time of the check', async () => {
    const w = await mountCheck({ delta: 0, checkedAt: '2026-12-13T02:49:12Z' })
    expect(value(w).text()).toBe('Δ 0')
    expect(value(w).attributes('data-state')).toBe('zero')
    expect(w.find('[data-testid=story-check-supply-at]').text()).toBe('checked 02:49 UTC')
  })

  it('a drift too small for six decimals is never shown as a zero', async () => {
    const w = await mountCheck({ delta: 0.0000004, checkedAt: '2026-12-13T02:49:12Z' })
    expect(value(w).attributes('data-state')).toBe('drift')
    expect(value(w).text()).not.toMatch(/^Δ 0([.,]0+)?$/)
    expect(value(w).text()).toMatch(/[1-9]/)
  })

  it('before the source answers it is a dash, with no time', async () => {
    const w = await mountCheck(null)
    expect(value(w).text()).toBe('Δ –')
    expect(w.find('[data-testid=story-check-supply-at]').exists()).toBe(false)
  })

  it('its door is the public auditor, in a new tab', async () => {
    const w = await mountCheck({ delta: 0, checkedAt: null })
    const a = w.find('[data-testid=story-check-supply-door]')
    expect(a.attributes('href')).toBe(AUDITOR_URL)
    expect(a.attributes('target')).toBe('_blank')
    expect(a.attributes('rel')).toBe('noopener')
    expect(a.text()).toContain('Public auditor')
  })
})

/** The top-level comma-separated parts of a value (a background's layers), commas inside parentheses kept. */
function layers(v: string): string[] {
  const out: string[] = []
  let depth = 0
  let cur = ''
  for (const ch of v) {
    if (ch === '(') depth++
    if (ch === ')') depth--
    if (ch === ',' && depth === 0) { out.push(cur.trim()); cur = '' } else cur += ch
  }
  if (cur.trim()) out.push(cur.trim())
  return out
}

describe('5. the last boxes go, and nothing reads as cut off (V0685 85-LC2)', () => {
  it('the blueprint figures sit on one line: each packs to the top of its column, its label under it', () => {
    expect(decl('StoryBlueprints.vue', '.sbp-count', 'flex-direction')).toBe('column-reverse')
    // a reversed column's main end is its top
    expect(decl('StoryBlueprints.vue', '.sbp-count', 'justify-content')).toBe('flex-end')
  })

  it('on a phone the figures make a two by two grid', () => {
    const r = rules('StoryBlueprints.vue').find((x) => x.media !== null && /max-width:\s*\d+px/.test(x.media) && x.selectors.includes('.sbp-counts'))
    expect(r, 'a phone rule for the figures').toBeTruthy()
    expect(Number(r!.media!.match(/max-width:\s*(\d+)px/)![1])).toBeGreaterThanOrEqual(480)
    expect(r!.decls.display).toBe('grid')
    expect(r!.decls['grid-template-columns']).toBe('1fr 1fr')
  })

  it('code never wraps; a longer line scrolls, with a soft edge on the side where there is more', () => {
    const F = 'StoryConnect.vue'
    expect(decl(F, '.scon-code', 'white-space')).toBe('pre')
    expect(decl(F, '.scon-code', 'overflow-x')).toBe('auto')
    const bg = layers(decl(F, '.scon-code', 'background') ?? '')
    expect(bg).toHaveLength(4)
    // the covers scroll with the text, in the terminal's own colour, one per side
    const term = (decl(F, '.scon-term', 'background') ?? '').match(/rgba\((\d+), (\d+), (\d+),/)
    expect(term, "its control: the terminal's colour is read").toBeTruthy()
    const covers = bg.filter((l) => / local$/.test(l))
    expect(covers).toHaveLength(2)
    for (const c of covers) expect(c.startsWith(`linear-gradient(`) && c.includes(`rgb(${term![1]}, ${term![2]}, ${term![3]}) 30%`), c).toBe(true)
    // the edges stay with the block, one per side
    const edges = bg.filter((l) => / scroll$/.test(l))
    expect(edges).toHaveLength(2)
    for (const e of edges) expect(e.startsWith('radial-gradient('), e).toBe(true)
    expect([...covers, ...edges].map((l) => (/ left \//.test(l) ? 'left' : / right \//.test(l) ? 'right' : '?')).sort()).toEqual(['left', 'left', 'right', 'right'])
  })

  it("section 2's strips continue the status line's list: a hairline under each row, no box, the page's Plex", () => {
    const F = 'StoryLiveProof.vue'
    const mcs = ':deep(.mcs)'
    expect(decl(F, `.sproof-strips ${mcs}`, 'border')).toBe('0')
    expect(decl(F, `.sproof-strips ${mcs}`, 'border-bottom')).toMatch(HAIRLINE)
    expect(decl(F, `.sproof-strips ${mcs}`, 'border-radius')).toBe('0')
    expect(decl(F, `.sproof-strips ${mcs}`, 'background')).toBe('none')
    expect(decl(F, '.sproof-strips :deep(.mcs-head:hover)', 'background')).toBe('none')
    expect(decl(F, '.sproof-strips', 'gap')).toBe('0')
    expect(decl(F, '.sproof-status', 'margin-bottom')).toBe('0')
    expect(decl(F, '.sproof-strips :deep(.mcs-title)', 'font-family')).toMatch(/^'IBM Plex Mono'/)
    expect(Number(decl(F, '.sproof-strips :deep(.mcs-title)', 'font-weight'))).toBeLessThanOrEqual(500)
    expect(decl(F, '.sproof-strips :deep(.mcs-head:focus-visible .mcs-title)', 'color')).toBe('var(--nc-primary)')
  })

  it('the verify links are words with a hairline under them, not pills, at a touch height', () => {
    const F = 'StoryLiveProof.vue'
    for (const d of declsOf(F, '.sproof-verify-link')) for (const p of ['border', 'border-radius', 'background', 'background-color', 'box-shadow']) expect(d[p], p).toBeUndefined()
    expect(parseFloat(decl(F, '.sproof-verify-link', 'min-height') ?? '0')).toBeGreaterThanOrEqual(36)
    expect(decl(F, '.sproof-verify-link > span', 'border-bottom')).toMatch(HAIRLINE)
    for (const st of [':hover', ':focus-visible']) expect(decl(F, `.sproof-verify-link${st} > span`, 'color'), st).toBe('var(--nc-primary)')
    const src = fs.readFileSync(path.resolve(__dirname, F), 'utf8')
    expect(src.match(/class="sproof-verify-link" :data-testid="`story-verify-\$\{v\.id\}`"><span>\{\{ t\(v\.labelKey, v\.fallback\) \}\}<\/span><\/(a|RouterLink)>/g)).toHaveLength(2)
  })

  it("the frame's safety words sit inside the physical AI block's one line, with no line of their own", () => {
    expect(decl('StoryConnect.vue', '.scon-physical', 'border-left'), 'its control: the block has its line').toBe('1px solid var(--nc-primary)')
    for (const d of declsOf('StoryConnect.vue', '.scon-quote')) for (const p of ['border', 'border-left']) expect(d[p], p).toBeUndefined()
  })
})

describe("6. the discovery block in section 2 takes the story's type (V0685 85-LC2)", () => {
  const F = 'StoryLiveProof.vue'
  const D = (inner: string) => `.sproof-disc :deep(${inner})`

  it('the block sits in a wrapper of the section, so the story styles it and the classic page keeps its look', () => {
    const src = fs.readFileSync(path.resolve(__dirname, F), 'utf8')
    expect(src).toContain('<div class="sproof-disc"><LandingDiscovery /></div>')
  })

  it("its kicker, title and lead are a section's", () => {
    for (const p of ['font-size', 'letter-spacing', 'color']) expect(decl(F, D('.lp-strips-kicker'), p), `kicker ${p}`).toBe(decl('StorySection.vue', '.ssec-kicker', p))
    for (const p of ['font-weight', 'letter-spacing', 'color']) expect(decl(F, D('.lp-disc-title'), p), `title ${p}`).toBe(decl('StorySection.vue', '.ssec-title', p))
    for (const p of ['font-size', 'line-height', 'color']) expect(decl(F, D('.lp-disc-lead'), p), `lead ${p}`).toBe(decl('StorySection.vue', '.ssec-lead', p))
    expect(decl(F, D('.lp-disc'), 'border-top-color')).toMatch(/^rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
  })

  it("its door is the hero's door, and lights in the frame's own colour, never a fixed one", () => {
    for (const p of ['padding', 'border-radius', 'font-family', 'font-size', 'font-weight', 'letter-spacing', 'text-transform']) {
      expect(decl(F, D('.lp-cta'), p), p).toBe(decl('StoryHero.vue', '.shero-cta', p))
    }
    for (const st of ['.lp-cta:hover', '.lp-cta:focus-visible']) {
      expect(decl(F, D(st), 'background'), st).toBe('var(--nc-primary)')
      expect(decl(F, D(st), 'box-shadow'), st).toBe(decl('StoryHero.vue', '.shero-cta:hover', 'box-shadow'))
    }
    const still = rules(F).find((r) => r.media?.includes('prefers-reduced-motion') && r.selectors.includes(D('.lp-cta:hover')))
    expect(still?.decls.transform, 'it does not move under reduced motion').toBe('none')
  })
})

/** A selector's specificity, [ids, classes, types]: :not(), :is() and :has() weigh as their argument, :where() as nothing. */
function specificity(sel: string): [number, number, number] {
  let a = 0
  let b = 0
  let c = 0
  let s = sel.replace(/\\./g, '_').replace(/:(not|is|has|where)\(([^()]*)\)/g, (_m, fn: string, arg: string) => {
    if (fn !== 'where') { const [x, y, z] = specificity(arg.replace(/^\s*[>+~]\s*/, '')); a += x; b += y; c += z }
    return ' '
  })
  s = s.replace(/::[\w-]+/g, () => { c++; return ' ' })
  s = s.replace(/#[\w-]+/g, () => { a++; return ' ' })
  s = s.replace(/\.[\w-]+|\[[^\]]*\]|:[\w-]+/g, () => { b++; return ' ' })
  s.replace(/(^|[\s>+~])([a-z][\w-]*)/gi, (m) => { c++; return m })
  return [a, b, c]
}
/** What a scoped rule weighs once compiled: one attribute more (on its subject, or for a :deep() rule on the part before). */
function compiled(sel: string): [number, number, number] {
  const [a, b, c] = specificity(sel.replace(/:deep\(([\s\S]*)\)\s*$/, ' $1'))
  return [a, b + 1, c]
}
const outranks = (x: number[], y: number[]) => (x[0] !== y[0] ? x[0] > y[0] : x[1] !== y[1] ? x[1] > y[1] : x[2] > y[2])

describe("7. the firms and agents in section 2 wear the story's dress (V0685 85-LC2)", () => {
  const F = 'StoryLiveProof.vue'
  const D = (inner: string) => `.sproof-disc :deep(${inner})`
  const DISC = '../../../views/Discovery.vue'
  const FIRMS = '../../discovery/FirmsLane.vue'
  const BOND = '../../discovery/BondChip.vue'
  const BMF = '../../discovery/BondMaturityBar.vue'
  const INK = /^rgba\(225, 232, 242, 0\.(\d+)\)$/
  const inked = (v: string | undefined) => { const m = v?.match(INK); return !!m && Number(`0.${m[1]}`) >= 0.6 }

  it("the cards drop their boxes for a hairline above, as the story's other cards do; another home's row keeps its dashed line", () => {
    for (const sel of ['.disc-agent-card', '.fl-card']) {
      expect(decl(F, D(sel), 'border-top'), sel).toMatch(HAIRLINE)
      for (const [p, v] of [['border', '0'], ['border-radius', '0'], ['background', 'none'], ['padding', '1.1rem 0 0']]) expect(decl(F, D(sel), p), `${sel} ${p}`).toBe(v)
    }
    for (const p of ['box-shadow', 'backdrop-filter']) expect(decl(F, D('.disc-agent-card'), p), p).toBe('none')
    expect(decl(F, D('.disc-agent-card::before'), 'display'), 'the glass card\'s top accent').toBe('none')
    expect(decl(F, D('.disc-agent-card:hover'), 'border-top'), 'hover lights the line').toBe('1px solid var(--nc-primary)')
    for (const [p, v] of [['border', '0'], ['border-radius', '0'], ['background', 'none'], ['box-shadow', 'none'], ['transform', 'none']]) {
      expect(decl(F, D('.disc-agent-card:hover'), p), `hover ${p}`).toBe(v)
    }
    for (const sel of ['.disc-agent-card--index', '.disc-agent-card--index:hover', '.fl-card--remote']) expect(decl(F, D(sel), 'border-top-style'), sel).toBe('dashed')
    const gap = decl('StoryAuthority.vue', '.sauth-cards', 'gap')
    for (const sel of ['.grid:has(> .disc-agent-card)', '.fl-grid']) expect(decl(F, D(sel), 'gap'), sel).toBe(gap)
  })

  it('the marks read as words in the page\'s inks: no pill, box or fill behind a badge, a bond, a tag or a record', () => {
    const marks = ['.disc-agent-card .disc-badge-active', '.disc-agent-card .disc-badge-inactive', '.disc-prov-badge', '.disc-bond-chip', '.disc-card-chip',
      '.disc-agent-card:hover .disc-card-chip:not(.disc-card-chip--more)', '.disc-tr-chip', '.disc-tr-band:hover .disc-tr-chip--jobs', '.fl-open']
    for (const sel of marks) {
      expect(decl(F, D(sel), 'border'), `${sel} border`).toBe('0')
      expect(decl(F, D(sel), 'background'), `${sel} background`).toBe('none')
      const pad = decl(F, D(sel), 'padding') ?? `${decl(F, D(sel), 'padding-left')} ${decl(F, D(sel), 'padding-right')}`
      expect(pad, `${sel} padding`).toMatch(/^0( 0)?$/)
    }
    for (const sel of ['.disc-agent-card .disc-badge-inactive', '.disc-prov-badge', '.disc-bond-chip', '.disc-card-chip', '.disc-tr-chip', '.fl-open',
      '.disc-agent-card .text-cyan-400', '.disc-agent-card .text-cyan-300', '.disc-price-hero--free', '.bmf .bmf-label', '.bmf .bmf-pct', '.bmf .bmf-note']) {
      expect(inked(decl(F, D(sel), 'color')), `${sel} in the page's ink, at a readable strength`).toBe(true)
    }
    expect(decl(F, D('.disc-price-hero--paid'), 'color'), 'the price in the titles\' ink').toBe(decl('StorySection.vue', '.ssec-title', 'color'))
    expect(Number(decl(F, D('.disc-price-hero--paid'), 'font-weight'))).toBeLessThanOrEqual(500)
    expect(decl(F, D('.disc-agent-card .disc-badge-active'), 'color'), 'a live agent keeps its green').toBeUndefined()
    expect(decl(F, D('.disc-tr-chip--disputes'), 'color'), 'a dispute keeps its warning colour').toBe(decl(DISC, '.disc-tr-chip--disputes', 'color'))
  })

  it("the bond and how far it has matured are drawn in the frame's colour, in thin lines; the matured bar's flames take it too", () => {
    expect(parseFloat(decl(F, D('.bmf-seg'), 'height') ?? '9')).toBeLessThanOrEqual(3)
    expect(decl(F, D('.bmf-seg'), 'border-radius')).toBe('0')
    expect(decl(F, D('.bmf-seg .bmf-fill'), 'background')).toBe('var(--nc-primary)')
    for (const sel of ['.bmf--burning .bmf-core', '.bmf--embers .bmf-core', '.bmf-flame', '.bmf-spark']) {
      const bg = decl(F, D(sel), 'background') ?? ''
      expect(bg, `${sel} in the frame's colour`).toMatch(/var\(--nc-primary(-rgb)?\)/)
      expect(bg, `${sel} carries no fixed orange or gold`).not.toMatch(/#(?!ffffff)[0-9a-f]{6}/i)
    }
    expect(decl(F, D('.bmf--burning .bmf-core'), 'box-shadow')).toMatch(/rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
  })

  it("the firms' doors are words with a line under them at a touch height, lit on hover and focus; the stock icon goes", () => {
    const door = D('.fl-doors .fl-btn')
    for (const [p, v] of [['border', '0'], ['border-radius', '0'], ['background', 'none'], ['text-decoration', 'underline']]) expect(decl(F, door, p), p).toBe(v)
    expect(parseFloat(decl(F, door, 'min-height') ?? '0')).toBeGreaterThanOrEqual(36)
    expect(decl(F, door, 'text-decoration-color')).toMatch(/^rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
    for (const st of ['.fl-doors .fl-btn:hover:not(:disabled)', '.fl-doors .fl-btn:focus-visible']) {
      expect(decl(F, D(st), 'color'), st).toBe('var(--nc-primary)')
      expect(decl(F, D(st), 'text-decoration-color'), st).toBe('var(--nc-primary)')
    }
    // V0685 85-LC4: small text in the accent takes the theme's bright step (it reads at least 4.5:1 on the page)
    expect(decl(F, D('.fl-doors .fl-btn--primary'), 'color'), 'the engage door in the frame\'s colour').toBe('var(--nc-primary-bright, var(--nc-primary))')
    expect(decl(F, D('.fl-title-ic'), 'display')).toBe('none')
  })

  it("each rule outranks the shared card's state it meets, so the look never rests on the order the stylesheets load in", () => {
    const OUTRANK: Array<[string, string, string, string]> = [
      [DISC, '.disc-agent-card--paid:hover', 'background', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card--paid:hover', 'box-shadow', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card--quantum:hover', 'border', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card--quantum:hover', 'border-radius', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card--physical:hover', 'background', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card--compute:hover', 'border', '.disc-agent-card:hover'],
      [DISC, '.disc-agent-card:hover .disc-card-chip:not(.disc-card-chip--more)', 'background', '.disc-agent-card:hover .disc-card-chip:not(.disc-card-chip--more)'],
      [DISC, '.disc-tr-band:hover .disc-tr-chip--jobs', 'background', '.disc-tr-band:hover .disc-tr-chip--jobs'],
      [BMF, '.bmf--burning .bmf-label', 'color', '.bmf .bmf-label'],
      [BMF, '.bmf--embers .bmf-label', 'color', '.bmf .bmf-label'],
      [BMF, '.bmf--extinguished .bmf-label', 'color', '.bmf .bmf-label'],
      [BMF, '.bmf--unpublished .bmf-label', 'color', '.bmf .bmf-label'],
      [BMF, '.bmf--burning .bmf-pct', 'color', '.bmf .bmf-pct'],
      [BMF, '.bmf--embers .bmf-pct', 'color', '.bmf .bmf-pct'],
      [BMF, '.bmf--extinguished .bmf-pct', 'color', '.bmf .bmf-pct'],
      [BMF, '.bmf-seg--met .bmf-fill', 'background', '.bmf-seg .bmf-fill'],
      [BMF, '.bmf--burning .bmf-core', 'background', '.bmf--burning .bmf-core'],
      [BMF, '.bmf--embers .bmf-core', 'background', '.bmf--embers .bmf-core'],
      [FIRMS, '.fl-btn--primary:hover:not(:disabled)', 'background', '.fl-doors .fl-btn:hover:not(:disabled)'],
    ]
    for (const [file, theirs, prop, mine] of OUTRANK) {
      expect(decl(file, theirs, prop), `${theirs} still sets ${prop}`).toBeDefined()
      expect(decl(F, D(mine), prop), `${mine} sets ${prop}`).toBeDefined()
      expect(outranks(compiled(D(mine)), compiled(theirs)), `${mine} outranks ${theirs} on ${prop}`).toBe(true)
    }
  })

  it('the dress reaches only classes the shared cards still carry', () => {
    // V0685 85-LC4: the cards' avatar (UserAvatar, which the grid renders) is read too: the dress lifts its initials
    const src = [DISC, FIRMS, BOND, BMF, '../LandingDiscovery.vue', '../../common/UserAvatar.vue'].map((f) => fs.readFileSync(path.resolve(__dirname, f), 'utf8')).join('\n')
    const dress = rules(F).flatMap((r) => r.selectors).filter((x) => x.startsWith('.sproof-disc :deep('))
    expect(dress.length, 'the dress is there').toBeGreaterThan(40)
    const names = new Set(dress.flatMap((x) => [...x.slice('.sproof-disc '.length).matchAll(/\.([\w-]+)/g)].map((m) => m[1])))
    for (const n of names) expect(new RegExp(`(^|[^\\w-])${n}([^\\w-]|$)`).test(src), `.${n} is still a shared card's class`).toBe(true)
  })

  it('its control: the explore page and the classic landing keep their own cards', () => {
    expect(decl(DISC, '.disc-agent-card', 'border-radius')).toBe('14px')
    expect(decl(FIRMS, '.fl-card', 'border-radius')).toBe('10px')
    expect(decl(BOND, '.disc-bond-chip', 'border-radius')).toBe('999px')
    for (const f of ['../LandingDiscovery.vue', '../../../views/LandingPage.vue']) {
      expect(fs.readFileSync(path.resolve(__dirname, f), 'utf8'), f).not.toContain('sproof-disc')
    }
  })
})
