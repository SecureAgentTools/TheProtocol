import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { compileStyle, parse } from 'vue/compiler-sfc'
import { parseWhatsNew } from '@/services/landing/whatsNew'
import { decl, styleRules } from '@/test/sfcStyle'

// V0685 85-LC8: the release strip, newly drawn in the image registry page's family, says what it said and links where it
// linked: the latest release and its notes; the image registry with the protocol's mark, and Downloads, which now opens
// the Downloads page; the four public reads. Three numbered parts side by side on a fine grid (the release across the
// top on a tablet, stacked on a phone), the red mark at the release and its version large, the burning rule above and
// corner ticks; nothing repaints on a scroll, nothing moves under reduced motion, and its text keeps 4.5:1 on the page
// and over its glow. RED on df5e76dba (rows on a label column, Downloads opens the chapter).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  return { useRegistryConfig: () => ({ config: ref({}) }) }
})
vi.mock('@/composables/useLedgerStream', () => ({ stripHasFrames: () => false }))
vi.mock('@/components/dashboard/McSection.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/dashboard/McLedger.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/exchange/ExchangeTicker.vue', () => ({ default: { render: () => null } }))
vi.mock('@/components/landing/LandingDiscovery.vue', () => ({ default: { render: () => null } }))

import { __resetStoryLive, loadLatestNews } from '@/composables/landing/useStoryLive'
import { verifyLinks } from '@/services/landing/story'
import { registryBase } from '@/services/frameHost'
import ProtocolMark from '@/components/ProtocolMark.vue'
import { DOWNLOADS_PAGE, IMAGE_REGISTRY_URL } from '@/components/landing/projectLinks'
import StoryLiveProof from './StoryLiveProof.vue'

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
const read = (rel: string) => fs.readFileSync(path.resolve(__dirname, rel), 'utf8')
const NOTES = parseWhatsNew(read('../../../assets/docs/oracle/38_release_notes.md'), 1)
const SRC = read('StoryLiveProof.vue')
const RULES = styleRules(SRC)
let cardRead = true

beforeEach(() => {
  __resetStoryLive()
  cardRead = true
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const p = new URL(String(url)).pathname
    if (p === '/api/v1/stack-health') return json({ services: [], healthy: 12, total: 13, scored_healthy: 11, scored_total: 11 })
    if (p === '/.well-known/registry-card.json') return cardRead ? json({ identity: { software_version: `TheProtocolRelease${NOTES.version}` } }) : new Promise<Response>(() => {})
    return json({})
  }))
})

async function mountIt() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryLiveProof, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  await loadLatestNews()
  await flushPromises()
  return w
}

describe('what the strip says and where it links, unchanged but for Downloads', () => {
  it('Downloads opens the Downloads page, in the same tab, with its drawn glyph', async () => {
    const w = await mountIt()
    const dl = w.find('[data-testid=story-get-downloads]')
    expect(dl.attributes('href')).toBe('/downloads')
    expect(DOWNLOADS_PAGE).toBe('/downloads')
    expect(dl.attributes('target')).toBeUndefined()
    expect(dl.text()).toBe('Downloads')
    expect(dl.find('svg.dlg').attributes('aria-hidden')).toBe('true')
    w.unmount()
  })

  it('the release and its notes, the image registry in a new tab, the four public reads where they were', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid=story-release-version]').text()).toBe(NOTES.version)
    expect(w.find('[data-testid=story-release-door]').attributes('href')).toBe('/docs/38')
    expect(w.find('[data-testid=story-release-door]').text()).toBe('Release notes')
    const img = w.find('[data-testid=story-get-images]')
    expect(img.attributes('href')).toBe(IMAGE_REGISTRY_URL)
    expect(img.attributes('target')).toBe('_blank')
    const want = verifyLinks(registryBase(window.location.origin))
    expect(want).toHaveLength(4)
    for (const v of want) {
      const a = w.find(`[data-testid=story-verify-${v.id}]`)
      expect(a.exists(), v.id).toBe(true)
      expect(a.attributes('href'), v.id).toBe(v.href ?? v.to)
      expect(a.text(), v.id).toBe(v.fallback)
    }
    expect(w.findAll('.sproof-label').map((l) => l.text())).toEqual(['Latest release', 'Run it yourself', 'Verify it yourself'])
    w.unmount()
  })

  it('the protocol\'s red mark stands at the release, silent to a screen reader', async () => {
    const w = await mountIt()
    const mark = w.find('[data-testid=story-release]').findComponent(ProtocolMark)
    expect(mark.exists()).toBe(true)
    expect(mark.attributes('aria-hidden')).toBe('true')
    // the version sits beside it, the title under both
    expect(w.find('.sproof-release-body').element.children[1]?.getAttribute('data-testid')).toBe('story-release-version')
    w.unmount()
  })

  it('before the card is read the other two parts stand alone, numbered from one', async () => {
    cardRead = false
    const w = await mountIt()
    expect(w.find('[data-testid=story-release]').exists()).toBe(false)
    expect(w.findAll('[data-testid=story-strip] > .sproof-row').map((r) => r.attributes('data-testid'))).toEqual(['story-get', 'story-verify'])
    expect(decl(RULES, '.sproof-strip:not(:has(> .sproof-release))', 'grid-template-columns')).toMatch(/^minmax\(0, [\d.]+fr\) minmax\(0, [\d.]+fr\)$/)
    w.unmount()
  })
})

describe('the new design', () => {
  const STRIP = /^\.sproof-(strip|row|label|release|get|verify)/
  const own = RULES.filter((r) => r.selectors.some((s) => STRIP.test(s)))

  it('three parts side by side, the release across the top on a tablet, stacked on a phone', () => {
    expect(decl(RULES, '.sproof-strip', 'display')).toBe('grid')
    expect(decl(RULES, '.sproof-strip', 'grid-template-columns')).toMatch(/^minmax\(0, [\d.]+fr\) minmax\(0, [\d.]+fr\) minmax\(0, [\d.]+fr\)$/)
    expect(decl(RULES, '.sproof-row', 'flex-direction')).toBe('column')
    expect(decl(RULES, '.sproof-row', 'border-left')).toMatch(/^1px solid rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
    expect(decl(RULES, '.sproof-release', 'grid-column', '(max-width: 1099px)')).toBe('1 / -1')
    expect(decl(RULES, '.sproof-strip', 'grid-template-columns', '(max-width: 1099px)')).toBe('minmax(0, 1fr) minmax(0, 1fr)')
    expect(decl(RULES, '.sproof-strip', 'grid-template-columns', '(max-width: 640px)')).toBe('minmax(0, 1fr)')
    // the four reads: two columns on a wide screen, one where two would wrap their names (a 768 px tablet)
    expect(decl(RULES, '.sproof-verify .sproof-verify-list', 'grid-template-columns')).toMatch(/^repeat\(2, /)
    expect(decl(RULES, '.sproof-verify .sproof-verify-list', 'grid-template-columns', '(max-width: 899px)')).toBe('minmax(0, 1fr)')
    expect(decl(RULES, '.sproof-row', 'border-top', '(max-width: 640px)')).toMatch(/^1px solid rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
  })

  it('a fine grid and a faint glow under it, the burning rule and four corner ticks over it, on the strip\'s own layers', () => {
    const before = decl(RULES, '.sproof-strip::before', 'background-image') ?? ''
    expect(before.match(/1px, transparent 1px\)/g)).toHaveLength(2)
    expect(decl(RULES, '.sproof-strip::before', 'background-size')).toContain('24px 24px')
    expect(before).toMatch(/radial-gradient\([^)]*at 0% 0%, rgba\(var\(--nc-primary-rgb\), 0\.0\d\)/)
    expect(decl(RULES, '.sproof-strip::before', 'mask-image')).toMatch(/^linear-gradient\(/)
    const after = decl(RULES, '.sproof-strip::after', 'background') ?? ''
    expect(after).toMatch(/^linear-gradient\(90deg, rgba\(var\(--nc-primary-rgb\), 0\.9\)/)
    expect(after.match(/linear-gradient\(var\(--tick\), var\(--tick\)\)/g)).toHaveLength(6)
    for (const p of ['position', 'z-index', 'pointer-events']) expect(decl(RULES, '.sproof-strip::before', p), p).toBe(decl(RULES, '.sproof-strip::after', p))
    expect(decl(RULES, '.sproof-strip::before', 'pointer-events')).toBe('none')
    // the strip and its parts carry no fill and no box of their own
    for (const sel of ['.sproof-strip', '.sproof-row']) for (const p of ['background', 'background-color', 'box-shadow', 'border-radius', 'border']) expect(decl(RULES, sel, p), `${sel} ${p}`).toBeUndefined()
  })

  it('each part numbered as the image page numbers its parts, the number silent, the glyphs drawn with no text', () => {
    expect(decl(RULES, '.sproof-strip', 'counter-reset')).toBe('sproof-part')
    expect(decl(RULES, '.sproof-row', 'counter-increment')).toBe('sproof-part')
    expect(decl(RULES, '.sproof-label::before', 'content')).toBe('counter(sproof-part, decimal-leading-zero) / ""')
    for (const sel of ['.sproof-label::after', '.sproof-verify-link::after', '.sproof-release-door::after']) expect(decl(RULES, sel, 'content'), sel).toBe("''")
  })

  it('the version is large and light, in the bright step; the release door reads like the strip\'s other links', () => {
    expect(decl(RULES, '.sproof-release strong', 'font-weight')).toBe('300')
    expect(decl(RULES, '.sproof-release strong', 'font-size')).toMatch(/^clamp\(1\.\d+rem,/)
    expect(decl(RULES, '.sproof-release strong', 'color')).toBe('var(--nc-primary-bright, var(--nc-primary))')
    const shared = RULES.find((r) => r.media === null && ['.sproof-release-door', '.sproof-verify-link', '.sproof-get-link'].every((s) => r.selectors.includes(s)))
    expect(shared?.decls['min-height']).toBe('36px')
    expect(decl(RULES, '.sproof-release-door > span', 'border-bottom')).toMatch(/^1px solid rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/)
  })

  it('nothing repaints on a scroll and nothing moves under reduced motion', () => {
    for (const r of own) {
      for (const p of ['backdrop-filter', 'filter', 'animation', 'will-change']) expect(r.decls[p], `${r.selectors.join(',')} ${p}`).toBeUndefined()
      expect(String(r.decls['background-attachment'] ?? ''), r.selectors.join(',')).not.toBe('fixed')
    }
    // every part of the strip that moves stops under reduced motion
    const moving = own.filter((r) => !r.media && r.decls.transition && r.decls.transition !== 'none')
    expect(moving.length).toBeGreaterThan(0)
    const stopped = RULES.filter((r) => r.media?.includes('prefers-reduced-motion: reduce') && r.decls.transition === 'none').flatMap((r) => r.selectors)
    for (const r of moving) for (const sel of r.selectors) expect(stopped, `${sel} stops under reduced motion`).toContain(sel)
  })

  it('its text keeps 4.5:1 on the page and over its glow, in both themes', () => {
    const theme = styleRules(`<style>${fs.readFileSync(path.resolve(__dirname, '../../../assets/styles/neural-command.css'), 'utf8')}</style>`)
    const channel = (c: number) => { const v = c / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
    const lum = (c: number[]) => 0.2126 * channel(c[0]!) + 0.7152 * channel(c[1]!) + 0.0722 * channel(c[2]!)
    const contrast = (a: number[], b: number[]) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x! + 0.05) / (y! + 0.05) }
    const over = (top: number[], alpha: number, under: number[]) => top.map((v, i) => v * alpha + under[i]! * (1 - alpha))
    const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
    const PAGE = [6, 8, 16]
    const glowAlpha = Number((decl(RULES, '.sproof-strip::before', 'background-image') ?? '').match(/rgba\(var\(--nc-primary-rgb\), (0\.\d+)\)/)?.[1])
    expect(glowAlpha).toBeGreaterThan(0)
    // every literal text colour the strip sets, blended over the page (white or ink at an alpha)
    const literal = own.map((r) => r.decls.color).filter((c): c is string => !!c && /^rgba\(\d/.test(c)).map((c) => {
      const m = c.match(/^rgba\((\d+), (\d+), (\d+), ([\d.]+)\)$/)!
      return { rgb: [Number(m[1]), Number(m[2]), Number(m[3])], a: Number(m[4]) }
    })
    expect(literal.length).toBeGreaterThan(2)
    for (const sel of [':root, body.theme-neural', 'body.theme-sovereign']) {
      const r = theme.find((x) => x.selectors.join(', ') === sel)
      const accent = (r?.decls['--nc-primary-rgb'] ?? '').split(',').map((x) => Number(x.trim()))
      const bright = hex(String(r?.decls['--nc-primary-bright']).slice(0, 7))
      expect(accent).toHaveLength(3)
      const ground = over(accent, glowAlpha, PAGE)
      for (const bg of [PAGE, ground]) {
        expect(contrast(bright, bg), `${sel} bright step`).toBeGreaterThanOrEqual(4.5)
        for (const c of literal) expect(contrast(over(c.rgb, c.a, bg), bg), `${sel} ${c.rgb} ${c.a}`).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it('compiles as written: the strip\'s two-column case and its silent numbers survive the scoped build', () => {
    const { descriptor } = parse(SRC)
    const css = descriptor.styles.map((s) => compileStyle({ source: s.content, filename: 'StoryLiveProof.vue', id: 'data-v-lc8', scoped: !!s.scoped }).code).join('\n').replace(/\s+/g, ' ')
    expect(css).toMatch(/\.sproof-strip(\[data-v-lc8\])?:not\(:has\(> ?\.sproof-release(\[data-v-lc8\])?\)\)(\[data-v-lc8\])? ?\{ ?grid-template-columns: ?minmax\(0, 0\.9fr\) minmax\(0, 1\.25fr\)/)
    expect(css).toContain('counter(sproof-part, decimal-leading-zero) / ""')
  })
})
