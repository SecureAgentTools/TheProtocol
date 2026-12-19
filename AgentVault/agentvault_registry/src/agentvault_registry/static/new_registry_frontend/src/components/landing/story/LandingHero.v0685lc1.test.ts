/**
 * V0685 85-LC1 (order gwo_34228b5bb1468cfbe7ec0b68): the story landing's hero, from the Maintainer's screenshot ("this is not
 * aligned ... i also dont like the font"). Four causes, each pinned so the old rule fails:
 *  1. FONTS: the story names IBM Plex Sans and Mono but never loaded them (index.html loads Inter and Plex Serif only), so a visitor
 *     who opened the story first saw a fallback. LandingStory.vue's style block now imports /fonts/fonts-extra.css, FIRST (CSS drops an
 *     @import that follows a rule), and the hero title is Plex Sans 300 like the classic .lp-h1 with an accent part at 400.
 *  2. STATS: a column-reverse cell packed each number+label pair at the bottom of the tallest cell, so a number sat higher when its label
 *     wrapped. The number is first, at the top of its cell.
 *  3. DOORS: the third door wrapped alone; from 1280 px up the three share one row.
 *  4. NAV: Docs and Journal read the classic page's capital-letter keys beside Title-case Explore, Blueprints and Compliance.
 * A layout engine is not available here, so the layout rules are read as CSS (a small rule reader, with its own control); the Maintainer's
 * look and the browser shots in the hand-in are the layout proof.
 */
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { build } from 'vite'
import { parse } from 'vue/compiler-sfc'

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const bundles: Record<string, any> = {
    en: (await import('@/i18n/locales/en.json')).default, de: (await import('@/i18n/locales/de.json')).default,
    es: (await import('@/i18n/locales/es.json')).default, fr: (await import('@/i18n/locales/fr.json')).default,
    ja: (await import('@/i18n/locales/ja.json')).default, ko: (await import('@/i18n/locales/ko.json')).default,
    pt: (await import('@/i18n/locales/pt.json')).default, ru: (await import('@/i18n/locales/ru.json')).default,
    zh: (await import('@/i18n/locales/zh.json')).default,
  }
  const get = (o: any, k: string) => k.split('.').reduce((a, p) => (a && typeof a === 'object' ? a[p] : undefined), o)
  const locale = ref('en')
  // the app's order: the locale's own bundle, then the English bundle, then the call's fallback
  const t = (k: string, f?: string) => get(bundles[locale.value], k) ?? get(bundles.en, k) ?? f ?? k
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t, tp: (k: string, f: string, p: Record<string, unknown>) => fill(String(t(k, f)), p), locale }), __locale: locale }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  return { useRegistryConfig: () => ({ config: ref({}) }) }
})
vi.mock('@/composables/landing/useStoryLive', async () => {
  const { ref, computed } = await import('vue')
  return {
    useCardRelease: () => ({ release: ref('V0685') }),
    useLegendClasses: () => ({ classes: ref([]) }),
    useHeroStats: () => ({ stats: computed(() => ({ registries: 11, agents: 4711, events: 1_843_354, drift: { delta: 0, checkedAt: '2026-12-13T14:00:00Z' } })) }),
  }
})
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ onRaw: () => () => {} }), stripHasFrames: () => false }))
// an ES module to the hero's async loader, which takes its default export (the hero loads the globe 800 ms after mount)
vi.mock('@/views/AgentWorldCesium.vue', () => ({ __esModule: true, default: { render: () => null } }))

import * as i18n from '@/composables/useI18n'
import StoryHero from './StoryHero.vue'
import { HEADER_LINKS, STORY_SECTIONS } from '@/services/landing/story'
import { requireNoMountsLeft } from '@/test/noMountsLeft'

// each test leaves nothing mounted (V0686 86-VF)
requireNoMountsLeft(afterEach)

const locale = (i18n as unknown as { __locale: { value: string } }).__locale
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'] as const

const FE = path.resolve(__dirname, '../../../..') // new_registry_frontend
const SRC = path.join(FE, 'src')
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8')
const bundle = (l: string): any => JSON.parse(read(`i18n/locales/${l}.json`))
const dig = (o: any, k: string) => k.split('.').reduce((a, p) => (a && typeof a === 'object' ? a[p] : undefined), o)

// ---- a small CSS reader: the rules of a style block, with the @media each sits in ------------------------------------------------
interface Rule { at: string; sel: string[]; decls: Record<string, string> }
function styleOf(file: string): string {
  const { descriptor } = parse(read(file))
  return descriptor.styles.map((s) => s.content).join('\n')
}
function declsOf(body: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const d of body.split(';')) {
    const i = d.indexOf(':')
    if (i > 0) out[d.slice(0, i).trim().toLowerCase()] = d.slice(i + 1).trim()
  }
  return out
}
function rulesOf(css: string, at = ''): Rule[] {
  const src = css.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@import[^;]*;/g, '')
  const out: Rule[] = []
  let i = 0
  while (i < src.length) {
    const open = src.indexOf('{', i)
    if (open < 0) break
    const head = src.slice(i, open).trim()
    let depth = 1
    let j = open + 1
    while (j < src.length && depth) { if (src[j] === '{') depth++; else if (src[j] === '}') depth--; j++ }
    const body = src.slice(open + 1, j - 1)
    if (/^@(media|supports)/.test(head)) out.push(...rulesOf(body, head.replace(/\s+/g, ' ')))
    else if (!head.startsWith('@')) out.push({ at, sel: head.split(',').map((s) => s.trim()), decls: declsOf(body) })
    i = j
  }
  return out
}
/** the declarations every rule for exactly this selector sets in this @media context, later rules winning */
function declsFor(rules: Rule[], selector: string, at = ''): Record<string, string> {
  return Object.assign({}, ...rules.filter((r) => r.at === at && r.sel.includes(selector)).map((r) => r.decls))
}
/** the style block's first statement once comments are gone */
const firstStatement = (css: string): string => css.replace(/\/\*[\s\S]*?\*\//g, '').trim().split(';')[0]!.trim()

const STORY_CSS = () => styleOf('views/landing/LandingStory.vue')
const HERO_RULES = () => rulesOf(styleOf('components/landing/story/StoryHero.vue'))
const HEADER_RULES = () => rulesOf(styleOf('components/landing/story/StoryHeader.vue'))

describe('the CSS reader (its control: it reads what the rules say)', () => {
  const css = `/* c */ @import url('/x.css'); .a, .b { color: red; order: -1 } @media (min-width: 1280px) { .a { width: max-content } } .a { color: blue }`
  it('reads rules, selectors, the @media context and the later rule winning', () => {
    const r = rulesOf(css)
    expect(r.map((x) => x.at)).toEqual(['', '@media (min-width: 1280px)', ''])
    expect(declsFor(r, '.a')).toEqual({ color: 'blue', order: '-1' })
    expect(declsFor(r, '.b')).toEqual({ color: 'red', order: '-1' })
    expect(declsFor(r, '.a', '@media (min-width: 1280px)')).toEqual({ width: 'max-content' })
    expect(firstStatement(css)).toBe("@import url('/x.css')")
  })
  it('reads the real hero and classic style blocks (the guard is not an empty loop)', () => {
    expect(HERO_RULES().length).toBeGreaterThan(25)
    expect(rulesOf(styleOf('views/LandingPage.vue')).length).toBeGreaterThan(400)
  })
})

describe('1. fonts: the story page loads the Plex it names', () => {
  it('its style block imports /fonts/fonts-extra.css, as its FIRST statement (an @import after a rule is dropped)', () => {
    expect(firstStatement(STORY_CSS())).toBe("@import url('/fonts/fonts-extra.css')")
  })

  it('its control: the classic page still imports it, first', () => {
    expect(firstStatement(styleOf('views/LandingPage.vue'))).toBe("@import url('/fonts/fonts-extra.css')")
  })

  /** The style block through Vite's own CSS pipeline (the one the build runs): the @font-face rules that come out. */
  async function builtFaces(css: string): Promise<string[]> {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'lc1-'))
    try {
      fs.writeFileSync(path.join(tmp, 'story.css'), css)
      fs.writeFileSync(path.join(tmp, 'entry.js'), "import './story.css'\nexport default 1\n")
      const out = await build({
        root: FE, configFile: false, logLevel: 'silent', publicDir: path.join(FE, 'public'),
        build: { write: false, minify: false, cssCodeSplit: false, lib: { entry: path.join(tmp, 'entry.js'), formats: ['es'], fileName: 'x' } },
      })
      const outputs = (Array.isArray(out) ? out : [out]).flatMap((o: any) => o.output) as Array<{ fileName: string; source?: string | Uint8Array }>
      const text = outputs.filter((o) => o.fileName.endsWith('.css')).map((o) => String(o.source)).join('\n')
      return [...text.matchAll(/@font-face\s*\{[^}]*\}/g)].map((m) => m[0])
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true })
    }
  }
  const has = (faces: string[], family: string, weight: number) =>
    faces.some((f) => f.includes(`font-family: "${family}"`) || f.includes(`font-family: '${family}'`) || f.includes(`font-family:${family}`) ? new RegExp(`font-weight:\\s*${weight}\\b`).test(f) : false)

  it('the built CSS of the story page carries the IBM Plex Sans and Mono @font-face rules its sections use', async () => {
    const faces = await builtFaces(STORY_CSS())
    expect(faces.length, 'the fonts-extra.css faces were inlined').toBeGreaterThan(50)
    for (const w of [300, 400, 500, 600]) expect(has(faces, 'IBM Plex Sans', w), `Plex Sans ${w}`).toBe(true)
    for (const w of [400, 500, 600]) expect(has(faces, 'IBM Plex Mono', w), `Plex Mono ${w}`).toBe(true)
    expect(faces.every((f) => /url\(\/static\/fonts\/[0-9a-f]+\.woff2\)/.test(f)), 'each face points at /static/fonts/').toBe(true)
  }, 60_000)

  it('its controls: the classic page builds the same faces; an @import placed after a rule builds none', async () => {
    const classic = await builtFaces(styleOf('views/LandingPage.vue'))
    expect(has(classic, 'IBM Plex Sans', 300)).toBe(true)
    const dropped = await builtFaces(`.ls { color: red; }\n@import url('/fonts/fonts-extra.css');`)
    expect(dropped, 'the way the classic page once lost its fonts').toEqual([])
  }, 60_000)
})

describe('1b. the hero title: Plex Sans 300 as the classic .lp-h1, an accent part in the primary colour at 400', () => {
  it('the rules say the same as the classic page\'s (weight, line height, letter spacing), and the accent as .lp-accent', () => {
    const classic = rulesOf(styleOf('views/LandingPage.vue'))
    const lp = declsFor(classic, '.lp-h1')
    expect(lp['font-weight'], 'its control: the classic title is read').toBe('300')
    const h1 = declsFor(HERO_RULES(), '.shero-h1')
    expect(h1['font-family']).toMatch(/^'IBM Plex Sans'/)
    for (const p of ['font-weight', 'line-height', 'letter-spacing']) expect(h1[p], p).toBe(lp[p])
    const accent = declsFor(HERO_RULES(), '.shero-accent')
    const lpAccent = declsFor(classic, '.lp-accent')
    expect(accent.color).toBe('var(--nc-primary)')
    expect(accent['font-weight']).toBe(lpAccent['font-weight'])
    expect(lpAccent['font-weight'], 'its control').toBe('400')
  })

  async function mountHero() {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    await router.push('/')
    const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    return w
  }
  afterEach(() => { locale.value = 'en'; document.body.innerHTML = '' })

  it('the title renders its plain part and its accent span, and both read the locale bundle, in all nine languages', async () => {
    const s = STORY_SECTIONS[0]!
    expect(s.accentKey).toBe('landingStory.s1.titleAccent')
    const w = await mountHero()
    for (const l of LOCALES) {
      locale.value = l
      await flushPromises()
      const b = bundle(l)
      const plain = dig(b, s.titleKey)
      const accent = dig(b, s.accentKey!)
      expect(typeof plain === 'string' && plain.length > 3, `${l}: the plain part is in the bundle`).toBe(true)
      expect(typeof accent === 'string' && accent.length > 3, `${l}: the accent is in the bundle`).toBe(true)
      const span = w.find('[data-testid="story-title-accent"]')
      expect(span.exists(), l).toBe(true)
      expect(span.classes()).toContain('shero-accent')
      expect(span.text()).toBe(accent)
      const h1 = w.find('[data-testid="story-title"]')
      expect(h1.element.firstChild?.textContent?.trim(), `${l}: the plain part is the h1's own text`).toBe(plain)
      if (l !== 'en') expect(accent, `${l}: not the English fallback`).not.toBe(dig(bundle('en'), s.accentKey!))
    }
    w.unmount()
  })

  it('its control: a locale whose bundle lacks the accent reads the English bundle, and the call\'s fallback is the source text', async () => {
    const s = STORY_SECTIONS[0]!
    expect(s.accent).toBe(dig(bundle('en'), s.accentKey!))
    expect(s.title).toBe(dig(bundle('en'), s.titleKey))
    expect(`${s.title} ${s.accent}`).toBe('The operating system for autonomous compute')
  })
})

describe('2. stats: each number sits at the top of its cell, whatever its label does', () => {
  it('the cell is a column that packs from the top, and the number is shown first (order), the label below it', () => {
    const cell = declsFor(HERO_RULES(), '.shero-stat')
    expect(cell.display).toBe('flex')
    expect(cell['flex-direction'], 'a column-reverse cell packs the pair at the bottom of the tallest cell').toBe('column')
    expect(['flex-start', 'start', undefined, 'normal']).toContain(cell['justify-content'])
    const val = declsFor(HERO_RULES(), '.shero-stat-val')
    const label = declsFor(HERO_RULES(), '.shero-stat-label')
    expect(Number(val.order), 'the number is first').toBeLessThan(Number(label.order ?? 0))
  })

  it('the four columns are never narrower than their number: auto tracks, not equal 1fr ones (a nine-digit count overflowed its cell)', () => {
    const grid = declsFor(HERO_RULES(), '.shero-stats')['grid-template-columns']
    expect(grid).toBe('repeat(4, auto)')
    expect(grid).not.toMatch(/fr|minmax/)
    // the phone keeps its two columns (two numbers a row), where a column is wide enough for any count
    expect(declsFor(HERO_RULES(), '.shero-stats', '@media (max-width: 900px)')['grid-template-columns']).toMatch(/^repeat\(2,/)
  })

  it('no stat rule or media rule reverses the column or packs it to the end', () => {
    for (const r of HERO_RULES().filter((x) => x.sel.some((s) => s.startsWith('.shero-stat')))) {
      expect(r.decls['flex-direction'] ?? '', r.sel.join(',')).not.toMatch(/reverse/)
      expect(r.decls['justify-content'] ?? '', r.sel.join(',')).not.toMatch(/end|center|space/)
      expect(r.decls['align-content'] ?? '', r.sel.join(',')).not.toMatch(/end|center/)
    }
  })

  it('the markup keeps the dl: each stat is a dt (label) then a dd (number), four of them', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    await router.push('/')
    const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    const cells = w.findAll('.shero-stat')
    expect(cells.length).toBe(4)
    for (const c of cells) {
      const kids = Array.from(c.element.children).map((e) => e.tagName)
      expect(kids).toEqual(['DT', 'DD'])
    }
    expect(w.find('dl.shero-stats').exists()).toBe(true)
    w.unmount()
  })
})

describe('3. doors: the three share one row from 1280 px up', () => {
  const AT = '@media (min-width: 1280px)'
  it('from 1280 px the row does not wrap and takes the width its doors need, and the doors do not break inside', () => {
    const row = declsFor(HERO_RULES(), '.shero-actions', AT)
    expect(row['flex-wrap']).toBe('nowrap')
    expect(row.width).toBe('max-content')
    expect(declsFor(HERO_RULES(), '.shero-cta', AT)['white-space']).toBe('nowrap')
  })

  it('below that the row may still wrap (phones stack as before), and the rule at 1280 is the only place it does not', () => {
    expect(declsFor(HERO_RULES(), '.shero-actions')['flex-wrap']).toBe('wrap')
    const nowrap = HERO_RULES().filter((r) => r.sel.includes('.shero-actions') && r.decls['flex-wrap'] === 'nowrap')
    expect(nowrap.map((r) => r.at)).toEqual([AT])
  })

  it('all three doors are still there, and nothing at 1280 hides or disables one', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    await router.push('/')
    const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
    await flushPromises()
    for (const id of ['start', 'explore', 'run']) expect(w.find(`[data-testid="story-cta-${id}"]`).exists(), id).toBe(true)
    for (const r of HERO_RULES().filter((x) => x.at === AT)) {
      expect(r.decls.display ?? '', r.sel.join(',')).not.toBe('none')
      expect(r.decls['pointer-events'] ?? '', r.sel.join(',')).not.toBe('none')
      expect(r.decls.overflow ?? '', r.sel.join(',')).not.toMatch(/hidden|clip/)
    }
    w.unmount()
  })
})

describe('4. nav: one case for the five links, in every locale', () => {
  /** the label the header shows for a link in a locale: the bundle's, else the English bundle's, else the source's fallback */
  const label = (l: string, k: string, fallback: string): string => dig(bundle(l), k) ?? dig(bundle('en'), k) ?? fallback
  const letters = (s: string) => s.replace(/[^\p{L}]/gu, '')
  const isCased = (s: string) => letters(s).toLowerCase() !== letters(s).toUpperCase()

  it('there are five links, all reading the story\'s own header keys (the classic keys hold capitals)', () => {
    expect(HEADER_LINKS.map((x) => x.id)).toEqual(['explore', 'blueprints', 'compliance', 'docs', 'journal'])
    for (const k of HEADER_LINKS) expect(k.labelKey, k.id).toMatch(/^landingStory\.header\./)
  })

  for (const l of LOCALES) {
    it(`${l}: no link is all capitals, and each cased word starts with a capital and goes on in lower case`, () => {
      for (const k of HEADER_LINKS) {
        const s = label(l, k.labelKey, k.fallback)
        expect(s.length, `${l} ${k.id}`).toBeGreaterThan(0)
        if (!isCased(s)) continue // ja, ko, zh have no case
        expect(letters(s), `${l} ${k.id}: ${s}`).not.toBe(letters(s).toUpperCase())
        for (const word of s.split(/\s+/)) {
          expect(word[0], `${l} ${k.id}: ${s}`).toBe(word[0]!.toUpperCase())
          expect(word.slice(1), `${l} ${k.id}: ${s}`).toBe(word.slice(1).toLowerCase())
        }
      }
    })
  }

  it('its control: the old key (landingPage.nav.docs) holds capitals, and the case check sees them', () => {
    const old = dig(bundle('en'), 'landingPage.nav.docs')
    expect(old).toBe('DOCS')
    expect(letters(old)).toBe(letters(old).toUpperCase())
    expect(isCased('日志')).toBe(false)
    expect(isCased('Журнал')).toBe(true)
  })

  it('the bar does not change case: no rule on a link or the nav sets text-transform', () => {
    for (const r of HEADER_RULES().filter((x) => x.sel.some((s) => /\.sh-link|\.sh-centre/.test(s)))) {
      expect(r.decls['text-transform'] ?? 'none', r.sel.join(',')).toBe('none')
    }
  })

  it('every language has the two keys the story now reads (and a real word for them)', () => {
    for (const l of LOCALES) for (const id of ['docs', 'journal']) expect(typeof dig(bundle(l), `landingStory.header.${id}`), `${l} ${id}`).toBe('string')
    expect(dig(bundle('en'), 'landingStory.header.docs')).toBe('Docs')
    expect(dig(bundle('en'), 'landingStory.header.journal')).toBe('Journal')
  })
})
