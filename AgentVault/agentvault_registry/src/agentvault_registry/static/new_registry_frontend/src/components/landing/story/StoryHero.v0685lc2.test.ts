import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// V0685 85-LC2: the hero without its colour legend, and the supply drift as a quiet door to the public auditor.
//  1. The legend under the doors is gone (its labels and their locale keys with it); section 6 still reads the classes.
//  2. The drift control says the drift its source read: 'Δ 0' only when the source read exactly zero, the number when it
//     read another (never rounded to a zero), a dash while the source has not answered or answered no number. It opens
//     the public auditor in a new tab (rel noopener) and keeps the time of the check in its title and not in its text.
//  3. It is a fourth figure in the stats row, in the figures' own type: no pill, no border, no glyph; a faint arrow is the
//     only hint that it opens something, and on hover and on keyboard focus it lights up and its label names the public
//     auditor. The focus ring is drawn for the keyboard only.
// RED on 6c4816664: the legend rendered under the doors, and the drift was the fourth stat ('Δ 0.0', no link).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const locale = ref('en')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return {
    useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale }),
    __locale: locale,
  }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }), __config: config }
})
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ onRaw: () => () => {} }), stripHasFrames: () => false }))
// an ES module to the hero's async loader, which takes its default export (the hero loads the globe 800 ms after mount)
vi.mock('@/views/AgentWorldCesium.vue', () => ({ __esModule: true, default: { render: () => null } }))

import * as i18n from '@/composables/useI18n'
import * as registryConfig from '@/composables/useRegistryConfig'
import { STATS_POLL_MS, __resetStoryLive } from '@/composables/landing/useStoryLive'
import * as story from '@/services/landing/story'
import StoryHero from './StoryHero.vue'
import { requireNoMountsLeft } from '@/test/noMountsLeft'

// each test leaves nothing mounted (V0686 86-VF)
requireNoMountsLeft(afterEach)

const config = (registryConfig as unknown as { __config: { value: Record<string, unknown> } }).__config
const locale = (i18n as unknown as { __locale: { value: string } }).__locale

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

type Answer = () => Promise<Response>
let answers: Record<string, Answer>
const PATHS: Record<string, string> = {
  topology: '/api/v1/public/topology',
  supply: '/api/v1/public/supply-invariant',
}
/** A topology with three classes (a frame, a cloud operator, and the sandbox from the config): the base drew all three. */
const TOPOLOGY = {
  frames: [{ trust_domain: 'alpha.example', is_mainframe: true }],
  cloud_operators: [{ trust_domain: 'op.alpha.example', is_mainframe: false }],
}
const SUPPLY_AT = '2026-12-13T02:49:12Z'
const supply = (delta: unknown) => () => json({ delta, status: 'OK', checked_at: SUPPLY_AT })

function route(url: string): Promise<Response> {
  const p = new URL(url).pathname
  for (const [k, at] of Object.entries(PATHS)) if (p === at && answers[k]) return answers[k]!()
  return json({})
}

const mounted = new Set<{ unmount(): void }>()
async function mountHero() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryHero, { global: { plugins: [router] }, attachTo: document.body })
  mounted.add(w)
  await flushPromises()
  return w
}
function leave(w: { unmount(): void }) { mounted.delete(w); w.unmount() }
type W = Awaited<ReturnType<typeof mountHero>>
const door = (w: W) => w.find('[data-testid=story-drift]')
const value = (w: W) => w.find('[data-testid=story-drift-value]').text()
const state = (w: W) => door(w).attributes('data-state')
const labels = (w: W) => [w.find('[data-testid=story-drift-label]').text(), w.find('[data-testid=story-drift-go]').text()]
const title = (w: W) => door(w).attributes('title') ?? ''

beforeEach(() => {
  __resetStoryLive()
  locale.value = 'en'
  config.value = { environment: 'sandbox', peers: [] }
  answers = { topology: () => json(TOPOLOGY), supply: supply(0) }
  vi.stubGlobal('fetch', vi.fn((url: string) => route(String(url))))
})
afterEach(() => {
  // each hero leaves and its polls stop before fetch is the network again
  for (const w of mounted) w.unmount()
  mounted.clear()
  __resetStoryLive()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

const SRC = path.resolve(__dirname, '../../..')
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const bundle = (l: string) => JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'locales', `${l}.json`), 'utf8'))

describe('1. the colour legend under the doors is gone (V0685 85-LC2)', () => {
  it('a topology with three classes draws no legend in the hero', async () => {
    const w = await mountHero()
    // the control: the topology answered with classes the base legend named
    expect(story.legendClasses(TOPOLOGY, config.value as { environment?: string })).toEqual(['frames', 'operators', 'sandbox'])
    expect(w.find('[data-testid=story-legend]').exists()).toBe(false)
    expect(w.findAll('[data-testid^=story-legend-]')).toHaveLength(0)
    expect(w.find('ul').exists()).toBe(false)
    expect(w.text()).not.toMatch(/Cloud operators|Regulator frames|On the globe/)
  })

  it('its labels and their locale keys are gone in all nine languages, and the hero holds no legend rule', () => {
    expect('LEGEND_LABELS' in story).toBe(false)
    for (const l of LOCALES) expect(bundle(l).landingStory?.legend, l).toBeUndefined()
    const src = fs.readFileSync(path.resolve(__dirname, 'StoryHero.vue'), 'utf8')
    expect(src).not.toMatch(/shero-legend|story-legend|landingStory\.legend|LEGEND_LABELS/)
  })

  it('its control: section 6 still reads the classes (the regulator card), from the same helpers', () => {
    expect(typeof story.legendClasses).toBe('function')
    expect(story.legendClasses(TOPOLOGY, { regulator_role_enabled: true })).toContain('regulators')
  })
})

describe('2. the supply drift is a small door to the public auditor (V0685 85-LC2)', () => {
  it('it links the public auditor, in a new tab, with rel noopener', async () => {
    const w = await mountHero()
    const a = door(w)
    expect(a.exists()).toBe(true)
    expect(a.element.tagName).toBe('A')
    expect(a.attributes('href')).toBe('https://auditor.theprotocol.cloud/')
    expect(a.attributes('target')).toBe('_blank')
    expect((a.attributes('rel') ?? '').split(/\s+/)).toContain('noopener')
    expect(story.AUDITOR_URL).toBe('https://auditor.theprotocol.cloud/')
  })

  it('a read zero says Δ 0 over its label, and the time of the check in its title, not in its text', async () => {
    const w = await mountHero()
    expect(value(w)).toBe('Δ 0')
    expect(state(w)).toBe('zero')
    expect(labels(w)).toEqual(['Supply drift', 'Public auditor'])
    expect(title(w)).toBe('Supply drift 0 · checked 02:49 UTC · Opens the public auditor in a new tab')
    expect(door(w).attributes('aria-label')).toBe(title(w))
    expect(door(w).text()).not.toMatch(/UTC|checked|02:49/)
  })

  it('a drift that is not zero shows its number', async () => {
    answers.supply = supply(0.25)
    let w = await mountHero()
    expect([value(w), state(w)]).toEqual(['Δ 0.25', 'drift'])
    expect(title(w)).toContain('Supply drift 0.25 · checked 02:49 UTC')
    leave(w); __resetStoryLive()
    answers.supply = supply(-3)
    w = await mountHero()
    expect([value(w), state(w)]).toEqual(['Δ -3', 'drift'])
  })

  it('a drift too small for six decimals is never shown as a zero', async () => {
    answers.supply = supply(0.0000004)
    let w = await mountHero()
    expect(state(w)).toBe('drift')
    expect(value(w)).toBe('Δ 0.0000004')
    leave(w); __resetStoryLive()
    answers.supply = supply(1e-9)
    w = await mountHero()
    expect(value(w)).not.toBe('Δ 0')
    expect(value(w)).toMatch(/[1-9]/)
  })

  it('while the source has not answered, it shows a dash and no digit', async () => {
    answers.supply = () => new Promise<Response>(() => {})
    const w = await mountHero()
    expect([value(w), state(w)]).toEqual(['Δ –', 'wait'])
    expect(door(w).text()).not.toMatch(/\d/)
    expect(title(w)).toBe('Supply drift: not read yet · Opens the public auditor in a new tab')
    expect(door(w).attributes('href')).toBe('https://auditor.theprotocol.cloud/')
  })

  it('a failed read is a dash too, never a zero', async () => {
    answers.supply = () => json({ detail: 'down' }, 503)
    const w = await mountHero()
    expect(value(w)).toBe('Δ –')
    expect(state(w)).toBe('wait')
  })

  it('the 0 appears only when the source read the number 0: a missing, empty, text or broken delta is a dash', async () => {
    for (const body of [{ status: 'OK', checked_at: SUPPLY_AT }, { delta: null, status: 'OK' }, { delta: '0', status: 'OK' }, { delta: '', status: 'OK' }, { delta: false }, {}]) {
      __resetStoryLive()
      answers.supply = () => json(body)
      const w = await mountHero()
      expect(value(w), JSON.stringify(body)).toBe('Δ –')
      expect(state(w), JSON.stringify(body)).toBe('wait')
      leave(w)
    }
  })

  it('a later read that fails turns a zero back to the dash', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const w = await mountHero()
    expect(value(w)).toBe('Δ 0')
    answers.supply = () => json({ detail: 'down' }, 503)
    vi.advanceTimersByTime(STATS_POLL_MS)
    await flushPromises()
    expect(value(w)).toBe('Δ –')
    expect(title(w)).not.toContain('checked')
  })

  it("the number is in the reader's locale", async () => {
    locale.value = 'de'
    answers.supply = supply(0.25)
    const w = await mountHero()
    expect(value(w)).toBe('Δ 0,25')
  })

  it('no glyph and no box: the door holds the figure, its label and one faint arrow', async () => {
    const w = await mountHero()
    expect(w.find('[data-testid=story-drift-glyph]').exists()).toBe(false)
    const svgs = door(w).findAll('svg')
    expect(svgs).toHaveLength(1)
    expect(svgs[0]!.attributes('data-testid')).toBe('story-drift-hint')
    expect(svgs[0]!.attributes('aria-hidden')).toBe('true')
    expect(door(w).find('.sdrift-label').attributes('aria-hidden')).toBe('true')
  })

  it('the door sits in the fourth cell of the stat list, where the drift stat was, and the old stat is gone', async () => {
    const w = await mountHero()
    const cells = w.findAll('dl.shero-stats > .shero-stat')
    expect(cells).toHaveLength(4)
    expect(cells[3]!.find('[data-testid=story-drift]').exists()).toBe(true)
    expect(w.find('[data-testid=story-stat-drift-value]').exists()).toBe(false)
    expect(w.find('[data-testid=story-stat-drift-checked]').exists()).toBe(false)
  })
})

describe('the drift reading (V0685 85-LC2)', () => {
  const at = '2026-12-13T17:16:00Z'
  it('zero, a drift and unread, each with its value', () => {
    expect(story.driftReading({ delta: 0, checkedAt: at }, 'en', '–')).toEqual({ state: 'zero', number: '0', value: 'Δ 0', checkedAt: '17:16' })
    expect(story.driftReading({ delta: 2, checkedAt: null }, 'en', '–')).toEqual({ state: 'drift', number: '2', value: 'Δ 2', checkedAt: null })
    expect(story.driftReading(null, 'en', '–')).toEqual({ state: 'wait', number: null, value: 'Δ –', checkedAt: null })
  })
  it('a number that is not finite is unread, never a zero', () => {
    for (const d of [Number.NaN, Number.POSITIVE_INFINITY]) expect(story.driftReading({ delta: d, checkedAt: at }, 'en', '–').state).toBe('wait')
  })
  it('a tiny drift keeps its digits', () => {
    expect(story.driftReading({ delta: 0.0000004, checkedAt: null }, 'en', '–').value).toBe('Δ 0.0000004')
    expect(story.driftReading({ delta: 0.123456789, checkedAt: null }, 'en', '–').value).toBe('Δ 0.123457')
  })
})

describe('the drift door markup (V0685 85-LC2)', () => {
  const drift = () => fs.readFileSync(path.resolve(__dirname, 'StoryDrift.vue'), 'utf8')
  it('holds no number of its own: its text comes from the reading', () => {
    const src = drift()
    const tpl = src.slice(src.indexOf('<template>'), src.lastIndexOf('</template>'))
    expect(tpl).toContain('{{ reading.value }}')
    expect(tpl.replace(/<[^>]*>/g, '')).not.toMatch(/\d/)
  })
  it('keeps still for a reader who asks for reduced motion', () => {
    const still = cssRules('StoryDrift.vue').filter((r) => r.media === '(prefers-reduced-motion: reduce)')
    const none = (sel: string, prop: string) => still.some((r) => r.selectors.includes(sel) && r.decls[prop] === 'none')
    for (const sel of ['.sdrift-val', '.sdrift-hint', '.sdrift-label > span']) expect(none(sel, 'transition'), sel).toBe(true)
    expect(none('.sdrift:hover .sdrift-hint', 'transform')).toBe(true)
  })
})

type CssRule = { media: string | null; selectors: string[]; decls: Record<string, string> }
/** Every rule of a component's scoped style block, with the media condition it sits under (null at the top level). */
function cssRules(file: string): CssRule[] {
  const src = fs.readFileSync(path.resolve(__dirname, file), 'utf8')
  const css = (src.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')
  const out: CssRule[] = []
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
function cssDecl(file: string, selector: string, prop: string): string | undefined {
  let v: string | undefined
  for (const r of cssRules(file)) if (r.media === null && r.selectors.includes(selector) && prop in r.decls) v = r.decls[prop]
  return v
}

describe('3. the drift door is a figure in the stats row, not a button (V0685 85-LC2)', () => {
  const D = 'StoryDrift.vue'
  const H = 'StoryHero.vue'
  const lit = ['.sdrift:hover', '.sdrift:focus-visible']

  it('the door itself draws no pill: no border, background, padding, rounding or shadow', () => {
    for (const r of cssRules(D)) {
      if (!r.selectors.some((x) => /^\.sdrift(--\w+)?$/.test(x))) continue
      for (const p of ['border', 'border-color', 'background', 'background-color', 'padding', 'border-radius', 'box-shadow', 'height']) {
        expect(r.decls[p], `${r.selectors.join(', ')} ${p}`).toBeUndefined()
      }
    }
  })

  it("its number is in the stats' number type, its label in the stats' label type", () => {
    for (const p of ['font-family', 'font-size', 'color', 'text-shadow']) expect(cssDecl(D, '.sdrift-val', p), p).toBe(cssDecl(H, '.shero-stat-val', p))
    for (const p of ['font-family', 'font-size', 'letter-spacing', 'text-transform']) expect(cssDecl(D, '.sdrift-label', p), p).toBe(cssDecl(H, '.shero-stat-label', p))
    expect(cssDecl(D, '.sdrift-label-rest', 'color')).toBe(cssDecl(H, '.shero-stat-label', 'color'))
    // the same gap between the number and its label as the other three cells
    expect(cssDecl(D, '.sdrift', 'gap')).toBe(cssDecl(H, '.shero-stat', 'gap'))
  })

  it('a faint arrow is the only hint at rest; hover and keyboard focus show it whole', () => {
    expect(Number(cssDecl(D, '.sdrift-hint', 'opacity'))).toBeLessThanOrEqual(0.35)
    for (const on of lit) expect(cssDecl(D, `${on} .sdrift-hint`, 'opacity'), on).toBe('1')
  })

  it('on hover and keyboard focus the figure lights up and its label names the public auditor, in the same place', () => {
    const rest = cssDecl(D, '.sdrift-val', 'text-shadow')
    expect(cssDecl(D, '.sdrift-label-go', 'opacity')).toBe('0')
    for (const on of lit) {
      const glow = cssDecl(D, `${on} .sdrift-val`, 'text-shadow')
      expect(glow, on).toBeDefined()
      expect(glow, on).not.toBe(rest)
      expect(cssDecl(D, `${on} .sdrift-label-rest`, 'opacity'), on).toBe('0')
      expect(cssDecl(D, `${on} .sdrift-label-go`, 'opacity'), on).toBe('1')
    }
    // both labels share one grid cell, so the cell keeps the wider of the two and nothing moves
    expect(cssDecl(D, '.sdrift-label', 'display')).toBe('grid')
    expect(cssDecl(D, '.sdrift-label > span', 'grid-area')).toBe('1 / 1')
  })

  it('the focus ring is for the keyboard only: none on a mouse focus, a ring on :focus-visible', () => {
    expect(cssDecl(D, '.sdrift:focus', 'outline')).toBe('none')
    const ring = cssDecl(D, '.sdrift:focus-visible', 'outline') ?? ''
    expect(ring).toMatch(/^[1-9]\d*px solid /)
    for (const r of cssRules(D)) if (r.selectors.some((x) => x === '.sdrift:hover')) expect(r.decls.outline, 'a hover draws no ring').toBeUndefined()
  })
})
