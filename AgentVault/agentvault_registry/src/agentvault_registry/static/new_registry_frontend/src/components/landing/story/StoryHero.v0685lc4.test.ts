import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LC4: the hero's globe can be explored again, and a wide screen keeps no band of empty margin.
//  1. The Explore button: on a desktop it lies inside the hero's content box, which sits above the globe; the box lets
//     the pointer through (only the text takes it), the button takes the pointer and shows at rest, and the hero's empty
//     space does not open the globe (only the button does). The globe is not hidden from a screen reader any more, and it
//     comes after the text in the page's order, so a keyboard meets the headline, the figures and the doors first. Once
//     open, the close button sits on the screen at every width, and the map credit can be read above the hero's fade.
//  2. The page's one content edge is a variable on the page's root: 1180 px, and three quarters of the screen (up to
//     1600 px) from a 1600 px screen; there the globe keeps 75 px right of the text column's widest line, and its far edge
//     stays on the page. The live preview keeps the section's edge (its own container stopped at 1200 px).
// RED on 2b5f44619: the content box took every pointer over the button, the hint hid at rest, the globe was aria-hidden
// and first in the hero, and the edge was a fixed 1180 px.

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const locale = ref('en')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return {
    useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale }),
  }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({ environment: 'sandbox', peers: [] })
  return { useRegistryConfig: () => ({ config }) }
})
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ onRaw: () => () => {} }), stripHasFrames: () => false }))
// the globe stands in as its Explore button, so the hero's order and attributes around it can be read
vi.mock('@/views/AgentWorldCesium.vue', async () => {
  const { h } = await import('vue')
  // an ES module to the hero's async loader, which takes its default export
  return {
    __esModule: true,
    default: {
      props: ['embedded', 'externalEvents', 'onReady'],
      setup: () => () => h('div', { class: 'agentworld-container' }, [h('button', { type: 'button', class: 'aw-explore-hint', 'data-testid': 'aw-explore' }, 'Explore')]),
    },
  }
})

import { __resetStoryLive } from '@/composables/landing/useStoryLive'
import StoryHero from './StoryHero.vue'
import { requireNoMountsLeft } from '@/test/noMountsLeft'

// each test leaves nothing mounted (V0686 86-VF)
requireNoMountsLeft(afterEach)

type Rule = { media: string | null; selectors: string[]; decls: Record<string, string> }
const STORY = path.resolve(__dirname)
const LANDING_STORY = path.resolve(__dirname, '../../../views/landing/LandingStory.vue')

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

async function mountHero() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}

beforeEach(() => {
  __resetStoryLive()
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }))))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('1. the globe opens from its Explore button (V0685 85-LC4)', () => {
  it('the globe comes after the text and the doors in the page order, and nothing hides it from a screen reader', async () => {
    const w = await mountHero()
    // the globe is mounted 800 ms after the hero, so the first paint is the text's; then its chunk loads
    for (let i = 0; i < 40 && !document.querySelector('[data-testid=aw-explore]'); i++) {
      await new Promise((r) => setTimeout(r, 100))
      await flushPromises()
    }
    const hint = document.querySelector('[data-testid=aw-explore]')
    expect(hint, 'the control: the globe stand-in rendered its Explore button').not.toBeNull()
    const doors = document.querySelectorAll('.shero-actions a, .shero-actions button')
    expect(doors.length, 'the control: the three doors rendered').toBe(3)
    const last = doors[doors.length - 1]!
    expect(last.compareDocumentPosition(hint!) & Node.DOCUMENT_POSITION_FOLLOWING, 'the Explore button follows the last door').toBeTruthy()
    expect(hint!.closest('[aria-hidden="true"]')).toBeNull()
    expect(w.find('.shero-globe').attributes('aria-hidden')).toBeUndefined()
    w.unmount()
  })

  it("the content box lets the pointer through to the globe, and only the text takes it", () => {
    expect(decl(HERO, '.shero-inner', 'pointer-events')).toBe('none')
    expect(decl(HERO, '.shero-inner > *', 'pointer-events')).toBe('auto')
    // the box still sits above the globe, so the text stays on top
    expect(Number(decl(HERO, '.shero-inner', 'z-index'))).toBeGreaterThan(Number(decl(HERO, '.shero-globe', 'z-index')))
  })

  it('the Explore button takes the pointer and shows at rest, and the empty space around it does not open the globe', () => {
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-hint)', 'pointer-events')).toBe('auto !important')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-hint)', 'opacity')).toBe('1')
    // no blur over the turning globe behind it
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-hint)', 'backdrop-filter')).toBe('none')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-overlay)', 'pointer-events')).toBe('none !important')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'pointer-events')).toBe('auto !important')
  })

  it('once open, the close button comes back by the globe\'s shift on a desktop, and the map credit sits above the fade', () => {
    expect(decl(HERO, '.shero-globe', '--shero-shift', WIDE)).toBe('25%')
    expect(decl(HERO, '.shero-globe', 'transform', WIDE)).toBe('translateX(25%)')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'right', WIDE)).toBe('calc(var(--shero-shift) + 16px)')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'right', WIDE)).toBe('calc(var(--shero-shift) + 12px)')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'left', WIDE)).toBe('auto')
    const fade = decl(HERO, '.shero-fade', 'height')
    expect(fade).toBe('160px')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'bottom', WIDE)).toBe(`calc(${fade} + 8px)`)
    // two lines at the right: on one line, a 1024 x 768 screen put the credit into the third door
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'max-width', WIDE)).toBe('15rem')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'text-align', WIDE)).toBe('right')
  })

  it('on a tablet the globe lies behind the text: the button, the close and the credit wait at its lower right, above the fade', () => {
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-overlay)', 'align-items', TABLET)).toBe('flex-end')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-overlay)', 'justify-content', TABLET)).toBe('flex-end')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-overlay)', 'padding', TABLET)).toBe('0 1.5rem calc(160px + 2.5rem) 0')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'top', TABLET)).toBe('auto')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'bottom', TABLET)).toBe('calc(160px + 2.5rem)')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'bottom', TABLET)).toBe('calc(160px + 8px)')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'max-width', TABLET)).toBe('15rem')
    expect(decl(HERO, '.shero-globe :deep(.aw-attribution)', 'text-align', TABLET)).toBe('right')
  })

  it('on a tablet the globe stays faint behind the text until it is opened', () => {
    // only while the Explore overlay is there: opening the globe removes the overlay, and the globe comes back at full strength
    const FAINT = '.shero-globe :deep(.agentworld-container:has(> .aw-explore-overlay) > .agentworld-canvas)'
    const o = Number(decl(HERO, FAINT, 'opacity', TABLET))
    expect(o).toBeGreaterThan(0)
    expect(o).toBeLessThanOrEqual(0.5)
    // beside the text on a desktop and under the doors on a phone, the globe keeps its strength
    for (const media of [null, WIDE, XWIDE, PHONE]) expect(decl(HERO, FAINT, 'opacity', media)).toBeUndefined()
    // the selector names the globe's own parts: its canvas and its Explore overlay, children of its root
    const globe = fs.readFileSync(path.join(STORY, '../../../views/AgentWorldCesium.vue'), 'utf8')
    const root = globe.indexOf('<div class="agentworld-container">')
    expect(root).toBeGreaterThan(-1)
    expect(globe.indexOf('class="agentworld-canvas"', root)).toBeGreaterThan(root)
    expect(globe.indexOf('class="aw-explore-overlay"', root)).toBeGreaterThan(root)
  })

  it("on a phone the close button takes the Explore button's place, out of the band's transparent top", () => {
    const pad = decl(HERO, '.shero-globe :deep(.aw-explore-overlay)', 'padding-bottom', PHONE)
    expect(pad).toBe('calc(8vh + 3rem)')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'top', PHONE)).toBe('auto')
    expect(decl(HERO, '.shero-globe :deep(.aw-explore-close)', 'bottom', PHONE)).toBe(pad)
  })
})

describe('2. a wide screen keeps no band of empty margin (V0685 85-LC4)', () => {
  const EDGE = [
    { name: 'header', file: 'StoryHeader.vue', inner: '.sh-inner' },
    { name: 'hero', file: HERO, inner: '.shero-inner' },
    { name: 'section', file: 'StorySection.vue', inner: '.ssec-inner' },
    { name: 'footer', file: 'StoryFooter.vue', inner: '.sfoot-inner' },
  ]

  it("the page's root holds the edge: 1180 px, and three quarters of the screen up to 1600 px from a 1600 px screen", () => {
    expect(decl(LANDING_STORY, '.ls', '--story-edge')).toBe('1180px')
    expect(decl(LANDING_STORY, '.ls', '--story-edge', XWIDE)).toBe('min(75vw, 1600px)')
  })

  it('the header, the hero, every section and the footer start on it', () => {
    for (const e of EDGE) expect(decl(e.file, e.inner, 'max-width'), e.name).toBe('var(--story-edge, 1180px)')
  })

  it('the live preview keeps the section edge instead of its own 1200 px container', () => {
    expect(decl('StoryLiveProof.vue', '.sproof-disc :deep(.lp-container)', 'max-width')).toBe('none')
  })

  /** The globe's shift at a screen width, from the rule as written (rem at 16 px, % of the hero's width). */
  function shiftAt(width: number): { near: number; far: number; textRight: number } {
    const rule = decl(HERO, '.shero-globe', '--shero-shift', XWIDE) ?? ''
    const edge = Math.min(0.75 * width, 1600)
    const expr = rule.replace(/^calc\(|\)$/g, '')
      .replace('var(--story-edge, 1180px)', String(edge))
      .replace(/([\d.]+)rem/g, (_m, n) => String(Number(n) * 16))
      .replace(/([\d.]+)px/g, '$1')
      .replace(/([\d.]+)%/g, (_m, n) => String((Number(n) / 100) * width))
    expect(expr, `the rule reads as arithmetic: ${rule}`).toMatch(/^[\d.\s+\-*/()]+$/)
    const shift = Function(`return (${expr})`)() as number
    // the globe's radius is 18% of the hero's width: the camera's height and the 60 degree view across the wider side
    const r = 0.18 * width
    const textLeft = (width - edge) / 2 + 32
    return { near: width / 2 - r + shift, far: width / 2 + r + shift, textRight: textLeft + 39 * 16 }
  }

  it("from 1600 px the globe keeps 75 px right of the headline's widest line, and its far edge stays on the page", () => {
    // the rule's 41rem is the headline's measure and the gutter: tie them
    expect(decl(HERO, '.shero-h1', 'max-width')).toBe('39rem')
    expect(decl(HERO, '.shero-inner', 'padding')).toBe('7.5rem 2rem 4rem')
    expect(decl(HERO, '.shero-globe', 'transform', XWIDE)).toBe('translateX(var(--shero-shift))')
    for (const width of [1600, 1920, 2560, 3840]) {
      const g = shiftAt(width)
      expect(Math.round(g.near - g.textRight), `gap at ${width}`).toBe(75)
      expect(g.far, `far edge at ${width}`).toBeLessThanOrEqual(width)
    }
  })
})
