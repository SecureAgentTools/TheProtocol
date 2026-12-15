import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { parseWhatsNew } from '@/services/landing/whatsNew'

// V0685 85-LC6: the story page's release strip says where to get the software: the image registry, behind a quiet link
// that carries the protocol's mark (the header's), opened in a new tab through safeExternalUrl, and the Downloads
// chapter of the docs beside it; the chapter is in the docs' declared order and lists the frame kit, the release images,
// the MCP bridges, the SDK and the operator tool, each with where it comes from and how to check it. The strip's rows
// share one label column between hairlines, and the band under it is shorter. RED on 16257aaae (no link, no chapter, no
// shared column).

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
import { chapters } from '@/services/oracleChapters'
import { resolveChapter } from '@/services/oracleOrder'
import oracleOrder from '@/assets/docs/oracle/_order.json'
import ProtocolMark from '@/components/ProtocolMark.vue'
import { DOWNLOADS_DOC, IMAGE_REGISTRY_URL } from '@/components/landing/projectLinks'
import { safeExternalUrl } from '@/utils/safeUrl'
import StoryLiveProof from './StoryLiveProof.vue'

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

const HERE = __dirname
const read = (rel: string) => fs.readFileSync(path.resolve(HERE, rel), 'utf8')
const NOTES = parseWhatsNew(read('../../../assets/docs/oracle/38_release_notes.md'), 1)
const CARD = '/.well-known/registry-card.json'
let cardAnswer: () => Promise<Response>

async function mountIt() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryLiveProof, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  await flushPromises()
  return w
}

beforeEach(() => {
  __resetStoryLive()
  cardAnswer = () => json({ identity: { software_version: `TheProtocolRelease${NOTES.version}` } })
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const p = new URL(String(url)).pathname
    if (p === '/api/v1/stack-health') return json({ services: [], healthy: 12, total: 13, scored_healthy: 11, scored_total: 11 })
    if (p === CARD) return cardAnswer()
    return json({})
  }))
})

// the chevrons of the protocol's mark, as the header draws them (ProtocolMark.vue)
const CHEVRON = 'M 100 20 L 25 110 L 65 110 L 100 65 L 135 110 L 175 110 Z'

describe('the image registry, from the release strip (V0685 85-LC6)', () => {
  it('a link to the image registry with the protocol\'s mark, in a new tab, its opener cut', async () => {
    const w = await mountIt()
    await loadLatestNews()
    await flushPromises()
    const a = w.find('[data-testid=story-get-images]')
    expect(a.exists()).toBe(true)
    expect(a.element.tagName).toBe('A')
    expect(a.attributes('href')).toBe('https://images.theprotocol.cloud/')
    expect(a.attributes('target')).toBe('_blank')
    expect((a.attributes('rel') ?? '').split(/\s+/)).toContain('noopener')
    expect(a.text()).toBe('Image registry')
    // the mark is the header's own component, drawn inside the link, and a screen reader reads only the words
    const mark = a.findComponent(ProtocolMark)
    expect(mark.exists()).toBe(true)
    expect(mark.attributes('aria-hidden')).toBe('true')
    expect(a.findAll('svg path').map((p) => p.attributes('d'))).toContain(CHEVRON)
    expect(mark.classes()).not.toContain('pmark-alive')     // quiet: the header's mark breathes, this one does not
    w.unmount()
  })

  it('the address goes through safeExternalUrl and survives it', () => {
    const src = read('StoryLiveProof.vue')
    expect(src).toContain(':href="safeExternalUrl(IMAGE_REGISTRY_URL)" target="_blank" rel="noopener"')
    expect(IMAGE_REGISTRY_URL).toBe('https://images.theprotocol.cloud/')
    expect(safeExternalUrl(IMAGE_REGISTRY_URL)).toBe(IMAGE_REGISTRY_URL)
  })

  it('the mark is the one the header carries', () => {
    const imp = "import ProtocolMark from '@/components/ProtocolMark.vue'"
    expect(read('StoryHeader.vue')).toContain(imp)
    expect(read('StoryLiveProof.vue')).toContain(imp)
    expect(read('../../ProtocolMark.vue')).toContain(`d="${CHEVRON}"`)
  })

  it('Downloads beside it, in the same list, and both stand while the card is not read', async () => {
    cardAnswer = () => new Promise<Response>(() => {})
    const w = await mountIt()
    await flushPromises()
    expect(w.find('[data-testid=story-release]').exists(), 'no release line yet').toBe(false)
    const img = w.find('[data-testid=story-get-images]')
    const dl = w.find('[data-testid=story-get-downloads]')
    expect(img.exists()).toBe(true)
    expect(dl.exists()).toBe(true)
    // V0685 85-LC8: the link opens the Downloads page; the chapter stays where the page sends a reader for how each check works
    expect(dl.attributes('href')).toBe('/downloads')
    expect(DOWNLOADS_DOC).toBe('/docs/46')
    expect(dl.text()).toBe('Downloads')
    expect(dl.attributes('target'), 'a page of the console, in the same tab').toBeUndefined()
    const items = w.findAll('[data-testid=story-get] li')
    expect(items).toHaveLength(2)
    expect(items[0]!.find('[data-testid=story-get-images]').exists()).toBe(true)
    expect(items[1]!.find('[data-testid=story-get-downloads]').exists()).toBe(true)
    w.unmount()
  })

  it('one strip, in order: the release, where to get it, what to check', async () => {
    const w = await mountIt()
    await loadLatestNews()
    await flushPromises()
    const strip = w.find('[data-testid=story-strip]')
    expect(strip.exists()).toBe(true)
    const rows = strip.findAll(':scope > .sproof-row').map((r) => r.attributes('data-testid'))
    expect(rows).toEqual(['story-release', 'story-get', 'story-verify'])
    for (const r of strip.findAll(':scope > .sproof-row')) expect(r.element.firstElementChild?.classList.contains('sproof-label'), String(r.attributes('data-testid'))).toBe(true)
    expect(w.find('[data-testid=story-get] .sproof-label').text()).toBe('Run it yourself')
    w.unmount()
  })
})

describe('the strip\'s three labels are in every language (V0685 85-LC6)', () => {
  const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
  it('landingStory.get.{label, images, downloads} in each bundle, the English ones the template\'s', () => {
    const src = read('StoryLiveProof.vue')
    for (const l of LOCALES) {
      const b = JSON.parse(read(`../../../i18n/locales/${l}.json`)) as { landingStory?: { get?: Record<string, string> } }
      for (const k of ['label', 'images', 'downloads']) expect((b.landingStory?.get?.[k] ?? '').trim(), `${l} ${k}`).not.toBe('')
      if (l === 'en') {
        for (const [k, v] of Object.entries(b.landingStory!.get!)) expect(src, k).toContain(`t('landingStory.get.${k}', '${v}')`)
      }
    }
  })
})

describe('the Downloads chapter is in the docs (V0685 85-LC6)', () => {
  // read in each test, so a missing page fails each test with its own message (not the whole file at collection)
  const PAGE = '../../../assets/docs/oracle/46_downloads.md'
  const page = () => (fs.existsSync(path.resolve(HERE, PAGE)) ? read(PAGE) : '')

  it('chapter 46, Downloads, in the Reference section of the declared order, and /docs/46 opens it', () => {
    const ref = (oracleOrder as { sections: Array<{ name: string; ids: string[] }> }).sections.find((s) => s.name === 'Reference')
    expect(ref?.ids).toContain('46')
    const c = chapters.find((x) => x.id === '46')
    expect(c?.title).toBe('Downloads')
    expect(fs.existsSync(path.resolve(HERE, PAGE)), PAGE).toBe(true)
    expect(c?.content).toBe(page())
    const hit = resolveChapter(chapters, '46')
    expect(hit.unknown).toBe(false)
    expect(hit.chapter.id).toBe('46')
  })

  it('it names each download, where it comes from and how to check it', () => {
    const sections = page().split(/\n## /).slice(1)
    const want: Array<[RegExp, RegExp]> = [
      [/^The frame kit and its signed release document/, /\*\*Check the document\.\*\*[\s\S]*\*\*Check the kit\.\*\*/],
      [/^The release images/, /\*\*Check an image\*\*/],
      [/^The MCP bridges/, /\*\*Check a bridge\.\*\*/],
      [/^The Python SDK/, /\*\*Check a release\.\*\*/],
      [/^The operator command-line tool/, /tp-operator version/],
    ]
    for (const [head, check] of want) {
      const s = sections.find((x) => head.test(x))
      expect(s, String(head)).toBeDefined()
      expect(s, `${head} says how to check it`).toMatch(check)
      expect(s, `${head} shows a command`).toMatch(/```(bash|python|text)\n/)
    }
  })

  it('the release key on the page is the one the registry checks releases with', () => {
    const py = read('../../../../../../core/release_channel.py')
    const key = py.match(/^RELEASE_PUBKEY_B64\s*=\s*"([A-Za-z0-9+/=]{44})"/m)?.[1]
    expect(key, 'the key is read from core/release_channel.py').toBeTruthy()
    expect(page()).toContain(`KEY = "${key}"`)
    expect(page()).toContain(`\n${key}\n`)
    expect(page()).toContain('https://theprotocol.cloud/downloads/frame-kit/latest.json')
  })

  it('it points to the image registry the strip links, and every chapter it links exists', () => {
    expect(page()).toContain(`(${IMAGE_REGISTRY_URL})`)
    const ids = new Set(chapters.map((c) => c.id))
    const links = [...page().matchAll(/\]\(\/docs\/(\d{2})\)/g)].map((m) => m[1]!)
    expect(links.length).toBeGreaterThan(0)
    for (const id of links) expect(ids.has(id), `/docs/${id}`).toBe(true)
  })
})

type Rule = { media: string | null; selectors: string[]; decls: Record<string, string> }
/** Every rule of the section's scoped style block, with the media condition it sits under (null at the top level). */
function rules(file: string): Rule[] {
  const css = (read(file).match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? '').replace(/\/\*[\s\S]*?\*\//g, '')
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
const F = 'StoryLiveProof.vue'
const decl = (sel: string, prop: string, media: string | null = null) => {
  let v: string | undefined
  for (const r of rules(F)) if (r.media === media && r.selectors.includes(sel) && prop in r.decls) v = r.decls[prop]
  return v
}
const HAIRLINE = /^1px solid rgba\(var\(--nc-primary-rgb\), 0\.\d+\)$/
const rem = (v: string | undefined) => { const m = String(v ?? '').match(/^([\d.]+)rem$/); return m ? Number(m[1]) : NaN }

describe('the strip\'s polish (V0685 85-LC6)', () => {
  // V0685 85-LC8 draws the strip anew (three numbered parts side by side; StoryLiveProof.v0685lc8.test.ts pins that layout):
  // the label column and the hairline under each row gave way to it. What stays from here: no box, the shared links.
  it('no box: neither the strip nor a part carries a fill, a radius or a shadow', () => {
    for (const sel of ['.sproof-strip', '.sproof-row']) {
      for (const p of ['border', 'border-radius', 'background', 'background-color', 'box-shadow']) {
        expect(decl(sel, p), `${sel} ${p}`).toBeUndefined()
      }
    }
  })

  it('the new links read like the strip\'s other links: the same rule, a hairline under the words, the touch height', () => {
    const shared = rules(F).filter((r) => r.media === null && r.selectors.includes('.sproof-get-link') && r.selectors.includes('.sproof-verify-link'))
    expect(shared.length, 'one rule for both').toBeGreaterThanOrEqual(1)
    expect(parseFloat(decl('.sproof-get-link', 'min-height') ?? '0')).toBeGreaterThanOrEqual(36)
    expect(decl('.sproof-get-link', 'font-size')).toBe(decl('.sproof-verify-link', 'font-size'))
    expect(decl('.sproof-get-link', 'color')).toBe(decl('.sproof-verify-link', 'color'))
    expect(decl('.sproof-get-link > span', 'border-bottom')).toMatch(HAIRLINE)
    for (const st of [':hover', ':focus-visible']) expect(decl(`.sproof-get-link${st} > span`, 'color'), st).toBe('var(--nc-primary)')
    for (const r of rules(F).filter((x) => x.selectors.some((s) => s.startsWith('.sproof-get-link')))) {
      for (const p of ['border', 'border-radius', 'background', 'background-color', 'box-shadow']) expect(r.decls[p], p).toBeUndefined()
    }
  })

  it('the band under the strip is shorter than a section\'s own', () => {
    expect(read(F)).toContain('<StorySection :def="def" class="sproof-sec">')
    const own = read('StorySection.vue').match(/\.ssec \{[^}]*padding: [\d.]+rem 0 ([\d.]+)rem;/)?.[1]
    expect(Number(own), 'a section\'s own bottom space is read').toBeGreaterThan(0)
    const here = rem(decl('.ssec.sproof-sec', 'padding-bottom'))
    expect(here).toBeLessThan(Number(own) / 2)
  })

  it('a phone stacks the parts, each label above what it names', () => {
    const media = rules(F).find((r) => r.media !== null && /max-width:\s*\d+px/.test(r.media) && r.selectors.includes('.sproof-strip') && 'grid-template-columns' in r.decls && /640/.test(r.media))
    expect(media?.decls['grid-template-columns']).toBe('minmax(0, 1fr)')
  })
})
