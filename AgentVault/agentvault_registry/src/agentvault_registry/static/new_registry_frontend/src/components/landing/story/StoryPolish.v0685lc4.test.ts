import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LC4: the story page's small polish.
//  a. Every text colour the story's styles set reads at least 4.5:1 on the page's #060810 (no box or fill behind it), and
//     text in the frame's accent is drawn at its full strength. The exceptions say why: a separator a screen reader
//     never reads, and dark text on an accent-filled door (its ground is the fill). Small text in the accent takes the
//     theme's bright step. The parts section 2 borrows from the shared views, and the install tabs, keep the same floor.
//  b. The footer's Roadmap link reads in the same case as its siblings, in every language.
//  c. The install block has a copy button (it copies the tab on show and says so only once the clipboard took it), and
//     the block is as wide as its widest line over all its tabs, not the section.
//  d. Section 5 shows three blueprints chosen for range (finance, trade, machines at work), not the first three by number.
// RED on 2b5f44619: captions down to 2.8:1, accent text at 0.85, a faded preview note and a filled tab, ROADMAP in
// capitals, no copy button and a block as wide as the section, and the blueprints 01, 02 and 03.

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
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }) }
})
vi.mock('@/composables/useSdkVersion', async () => {
  const { ref } = await import('vue')
  return { useSdkVersion: () => ({ sdkVersion: ref('0.12.0'), load: async () => {} }) }
})

import atlas from '@/data/landingAtlas.generated.json'
import { TERMINAL_TABS, terminalText } from '@/services/landing/capabilities'
import StoryBlueprints from './StoryBlueprints.vue'
import StoryConnect from './StoryConnect.vue'

const STORY = path.resolve(__dirname)
const SRC = path.resolve(__dirname, '../../..')
const read = (file: string) => fs.readFileSync(path.isAbsolute(file) ? file : path.join(STORY, file), 'utf8')

async function mountIt(component: unknown) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(component as never, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('a. every story caption reads at least 4.5:1 on the page (V0685 85-LC4)', () => {
  const PAGE: [number, number, number] = [6, 8, 16]
  const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
  const lum = (c: number[]) => 0.2126 * lin(c[0]!) + 0.7152 * lin(c[1]!) + 0.0722 * lin(c[2]!)
  /** A literal colour (hex or rgb/rgba with numbers), blended over the page; null for anything else (a variable, a keyword). */
  function onPage(value: string): number[] | null {
    const v = value.replace('!important', '').trim()
    let c: number[] | null = null
    let a = 1
    const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v)
    if (hex) {
      const h = hex[1]!.length === 3 ? [...hex[1]!].map((x) => x + x).join('') : hex[1]!
      c = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16))
    }
    const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)$/.exec(v)
    if (rgb) { c = [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])]; a = rgb[4] === undefined ? 1 : Number(rgb[4]) }
    return c ? c.map((x, i) => x * a + PAGE[i]! * (1 - a)) : null
  }
  const ratio = (c: number[]) => { const l1 = lum(c); const l2 = lum(PAGE); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05) }

  /** Every `color:` a story component's scoped style sets, with its selector. */
  function colours(): Array<{ file: string; selector: string; value: string }> {
    const files = fs.readdirSync(STORY).filter((f) => f.endsWith('.vue')).concat([path.join(SRC, 'views', 'landing', 'LandingStory.vue')])
    const out: Array<{ file: string; selector: string; value: string }> = []
    for (const file of files) {
      const css = (read(file).match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')
      for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        for (const d of m[2]!.split(';')) {
          const k = d.indexOf(':')
          if (k > 0 && d.slice(0, k).trim() === 'color') {
            for (const selector of m[1]!.split(',').map((s) => s.trim().replace(/\s+/g, ' '))) out.push({ file: path.basename(file), selector, value: d.slice(k + 1).trim() })
          }
        }
      }
    }
    return out
  }

  /** Why a colour may read under 4.5:1 on the page: each reason is checked below. */
  const NOT_ON_THE_PAGE: Record<string, string> = {
    'StoryFooter.vue .sfoot-sep': 'the dot between the copyright and the hosting line, aria-hidden',
    'StoryHeader.vue .sh-register': 'dark text on the accent-filled Register door',
    'StoryHero.vue .shero-cta': 'dark text on the accent-filled first door',
  }

  it('every literal text colour reads at least 4.5:1 on #060810, apart from the named exceptions', () => {
    // the control: the scan reads the colours (the guard is not an empty loop)
    expect(colours().filter((c) => onPage(c.value)).length).toBeGreaterThan(40)
    const low = colours()
      .map((c) => ({ ...c, on: onPage(c.value) }))
      .filter((c) => c.on && ratio(c.on) < 4.5 && !(`${c.file} ${c.selector}` in NOT_ON_THE_PAGE))
      .map((c) => `${c.file} ${c.selector}: ${c.value} (${ratio(c.on!).toFixed(2)}:1)`)
    expect(low).toEqual([])
  })

  it("text in the frame's accent is drawn at its full strength, never thinned, and small text takes the theme's bright step", () => {
    const thin = colours().filter((c) => /rgba\(var\(--nc-primary-rgb\),\s*0?\.\d+\)/.test(c.value)).map((c) => `${c.file} ${c.selector}: ${c.value}`)
    expect(thin).toEqual([])
    // at rest only large text and glyphs use the accent itself (the red one reads about 4.1:1 on the page); every other
    // text in the accent is drawn in the theme's bright step. Hover and focus states may use the accent.
    const STATE = /:(hover|focus|focus-visible|active)\b/
    const ACCENT_AT_REST: Record<string, string> = {
      'StoryHero.vue .shero-accent': 'the headline, large text',
      'StoryBlueprints.vue .sbp-count dd': 'the counts, 2rem',
      'StoryMath.vue .smath-summary::before': 'the disclosure marker, a glyph',
      'StoryDrift.vue .sdrift-hint': "the drift's arrow, a glyph",
      'StoryHeader.vue .sh-lang-item--active': "the header's language menu, on its own ground",
    }
    const plain = colours()
      .filter((c) => c.value === 'var(--nc-primary)' && !STATE.test(c.selector) && !(`${c.file} ${c.selector}` in ACCENT_AT_REST))
      .map((c) => `${c.file} ${c.selector}`)
    expect(plain).toEqual([])
    expect(colours().filter((c) => c.value === 'var(--nc-primary-bright, var(--nc-primary))').length, 'the bright step is in use').toBeGreaterThan(20)
    // the bright step reads at least 4.5:1 on the page in both built-in themes; the red accent itself does not (the reason)
    const theme = fs.readFileSync(path.join(SRC, 'assets', 'styles', 'neural-command.css'), 'utf8')
    const token = (head: string, name: string) => {
      const at = theme.indexOf(head)
      expect(at, head).toBeGreaterThanOrEqual(0)
      const hex = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`).exec(theme.slice(at, theme.indexOf('}', at)))?.[1]
      expect(hex, `${head} ${name}`).toBeTruthy()
      return ratio(onPage(hex!)!)
    }
    for (const head of [':root, body.theme-neural {', 'body.theme-sovereign {']) expect(token(head, '--nc-primary-bright'), head).toBeGreaterThanOrEqual(4.5)
    expect(token('body.theme-sovereign {', '--nc-primary')).toBeLessThan(4.5)
  })

  it('each exception is what it says (the separator is aria-hidden, the two doors sit on the accent fill), and the faintest captions now read above the floor', () => {
    expect(read('StoryFooter.vue')).toMatch(/<span class="sfoot-sep" aria-hidden="true">/)
    for (const [file, sel] of [['StoryHeader.vue', '.sh-register'], ['StoryHero.vue', '.shero-cta']] as const) {
      const css = (read(file).match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '')
      const block = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1]!.split(',').map((s) => s.trim()).includes(sel))?.[2] ?? ''
      expect(block, sel).toMatch(/background:\s*var\(--nc-primary\)/)
    }
    // the faintest before: the section numbers, the blueprint ranks and the footer lines (down to 2.8:1)
    const find = (file: string, selector: string) => colours().filter((c) => c.file === file && c.selector === selector).map((c) => ratio(onPage(c.value)!))
    for (const [file, selector] of [['StorySection.vue', '.ssec-index'], ['StoryBlueprints.vue', '.sbp-index-rank'], ['StoryBlueprints.vue', '.sbp-card-rank'],
      ['StoryFooter.vue', '.sfoot-tagline'], ['StoryFooter.vue', '.sfoot-links a'], ['StoryFooter.vue', '.sfoot-bottom']] as const) {
      const r = find(file, selector)
      expect(r.length, `${file} ${selector}`).toBeGreaterThan(0)
      for (const x of r) expect(x, `${file} ${selector}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('the parts section 2 borrows and the install tabs keep the same floor: the preview note reads like the other notes, accent text is whole, and the tab on show has no fill', () => {
    const rules = (file: string) => [...((read(file).match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')).matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .map((m) => ({ selectors: m[1]!.split(',').map((s) => s.trim().replace(/\s+/g, ' ')), body: m[2]! }))
    const block = (file: string, selector: string) => rules(file).filter((r) => r.selectors.includes(selector)).map((r) => r.body).join(';')
    // the shared preview fades its note (opacity .55, about 3.7:1): the story draws it whole, in a colour above the floor
    const note = block('StoryLiveProof.vue', '.sproof-disc :deep(.lp-disc-note)')
    expect(note).toMatch(/opacity:\s*1\b/)
    const colour = /(?:^|;)\s*color:\s*([^;]+)/.exec(note)?.[1] ?? ''
    const on = onPage(colour)
    expect(on, 'the note has a literal colour').not.toBeNull()
    expect(ratio(on!)).toBeGreaterThanOrEqual(4.5)
    // the strips' titles, the firms' figures and the cards' initials, thinned in the shared components, take the bright step
    expect(block('StoryLiveProof.vue', '.sproof-strips :deep(.mcs-title)')).toMatch(/color:\s*var\(--nc-primary-bright, var\(--nc-primary\)\)/)
    expect(block('StoryLiveProof.vue', '.sproof-disc :deep(.fl-stat strong)')).toMatch(/color:\s*var\(--nc-primary-bright, var\(--nc-primary\)\)/)
    expect(block('StoryLiveProof.vue', '.sproof-disc :deep(.ua-initials)'), "the cards' initials").toMatch(/color:\s*var\(--nc-primary-bright, var\(--nc-primary\)\)/)
    // the install tab on show: no fill under its label, a line under it marks it
    const tab = block('StoryConnect.vue', '.scon-tab--on')
    expect(tab).toMatch(/background:\s*none/)
    expect(tab).toMatch(/box-shadow:\s*inset 0 -2px 0 var\(--nc-primary\)/)
    expect(tab).not.toMatch(/rgba\(var\(--nc-primary-rgb\)/)
  })
})

describe("b. the footer's Roadmap reads like its siblings (V0685 85-LC4)", () => {
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
  const bundle = (l: string) => JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'locales', `${l}.json`), 'utf8'))
  const get = (o: Record<string, any>, key: string) => key.split('.').reduce<any>((v, k) => v?.[k], o)
  const keys = [...read('StoryFooter.vue').matchAll(/\{ id: '(\w+)', to: '[^']+', key: '([\w.]+)', fallback: '([^']+)' \}/g)].map((m) => ({ id: m[1]!, key: m[2]!, fallback: m[3]! }))

  it('in every language no footer link of more than three letters is set in capitals, and the roadmap has its own string', () => {
    // the control: the footer lists its links (the guard is not an empty loop)
    expect(keys.map((k) => k.id)).toContain('roadmap')
    expect(keys.length).toBeGreaterThan(10)
    for (const l of LOCALES) {
      const b = bundle(l)
      const shouted = keys
        .map((k) => ({ id: k.id, text: String(get(b, k.key) ?? k.fallback) }))
        .filter((x) => x.text.replace(/[^\p{L}]/gu, '').length > 3 && x.text === x.text.toUpperCase() && x.text !== x.text.toLowerCase())
      expect(shouted, l).toEqual([])
    }
    expect(keys.find((k) => k.id === 'roadmap')?.key).toBe('landingPage.footer.roadmap')
    expect(get(bundle('en'), 'landingPage.footer.roadmap')).toBe('Roadmap')
    // the classic page's header keeps its own capitals
    expect(get(bundle('en'), 'landingPage.nav.roadmap')).toBe('ROADMAP')
  })
})

describe('c. the install block: a copy button, and no wider than its content (V0685 85-LC4)', () => {
  let writes: string[]
  let refuse: boolean
  beforeEach(() => {
    writes = []
    refuse = false
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }))))
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: (s: string) => (refuse ? Promise.reject(new Error('denied')) : (writes.push(s), Promise.resolve())) },
    })
  })

  it('it copies the tab on show, says Copied once the clipboard took it, and goes back to Copy', async () => {
    const w = await mountIt(StoryConnect)
    const btn = w.find('[data-testid=story-connect-copy]')
    expect(btn.exists()).toBe(true)
    expect(btn.element.tagName).toBe('BUTTON')
    // beside the tabs, not inside the tab list
    expect(w.find('[role=tablist] [data-testid=story-connect-copy]').exists()).toBe(false)
    expect(w.findAll('[role=tablist] [role=tab]').length).toBe(TERMINAL_TABS.length)
    expect(btn.attributes('type')).toBe('button')
    expect(btn.text()).toBe('Copy')
    await w.find('[data-testid=story-connect-tab-python]').trigger('click')
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await btn.trigger('click')
    await flushPromises()
    expect(writes).toEqual([w.find('[data-testid=story-connect-code]').text()])
    expect(writes[0]).toContain('class EchoAgent(BaseA2AAgent):')
    expect(btn.text()).toBe('Copied')
    expect(w.find('[data-testid=story-connect-copy-status]').text()).toBe('Copied')
    vi.advanceTimersByTime(2100)
    await nextTick()
    expect(btn.text()).toBe('Copy')
    expect(w.find('[data-testid=story-connect-copy-status]').text()).toBe('')
    w.unmount()
  })

  it('a refused clipboard says so instead of Copied', async () => {
    refuse = true
    document.execCommand = (() => false) as typeof document.execCommand
    const w = await mountIt(StoryConnect)
    await w.find('[data-testid=story-connect-copy]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid=story-connect-copy]').text()).toBe('Copy failed')
    w.unmount()
  })

  it('the block is as wide as the widest line of all its tabs, whichever tab shows', async () => {
    const w = await mountIt(StoryConnect)
    const base = (await import('@/services/frameHost')).registryBase(window.location.origin)
    const widest = Math.max(...TERMINAL_TABS.flatMap((tab) => terminalText(tab, base).split('\n').map((l) => l.length)))
    const term = w.find('[data-testid=story-connect-terminal]')
    expect(widest, 'the control: the widest line is longer than the pip tab\'s').toBeGreaterThan(Math.max(...terminalText('pip', base).split('\n').map((l) => l.length)))
    expect(term.attributes('style')).toContain(`--scon-cols: ${widest}`)
    await w.find('[data-testid=story-connect-tab-pip]').trigger('click')
    expect(term.attributes('style')).toContain(`--scon-cols: ${widest}`)
    const css = read('StoryConnect.vue')
    expect(css).toMatch(/\.scon-term \{ width: fit-content; max-width: 100%; \}/)
    expect(css).toMatch(/\.scon-code \{ box-sizing: border-box; width: calc\(var\(--scon-cols, 80\) \* 1ch \+ 2\.2rem\); max-width: 100%; \}/)
    w.unmount()
  })
})

describe('d. section 5 shows three blueprints chosen for range (V0685 85-LC4)', () => {
  it('finance, trade and machines at work: MERIDIAN, HANSA and FOUNDRY LINE, each opening its blueprint', async () => {
    const w = await mountIt(StoryBlueprints)
    const cards = w.findAll('[data-testid^=story-bp-featured-]')
    expect(cards.map((c) => c.attributes('href'))).toEqual(['/blueprints/meridian', '/blueprints/hansa', '/blueprints/foundry'])
    expect(cards.map((c) => c.find('.sbp-card-industry').text())).toEqual([
      'Autonomous Treasury and Financial Operations',
      'Supply Chain, Trade and Cross-Border Settlement',
      'Manufacturing and Robotics Fleets',
    ])
    // each card carries its blueprint's own one-line promise
    for (const c of cards) expect(c.find('.sbp-card-promise').text().length).toBeGreaterThan(20)
    w.unmount()
  })

  it('not simply the first three by number', () => {
    expect(atlas.range.map((r) => r.rank)).not.toEqual([1, 2, 3])
  })
})
