import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// V0685 85-LC7: the story page's architecture for organizations (section 7, before run your own) and the page's
// background in the image registry page's family. Every part the drawing shows stands for a rail the registry serves
// (a public route of its API or a tool of its MCP server, held here against the reference the release generates), the
// drawing is clean in every language the page speaks, and the background moves by transform alone and stops under
// reduced motion. RED on b5548840d: no section (services/landing/architecture.ts and the component do not exist), and the
// background's glows were blurred and still.
// The trace tells one act across the whole drawing: each part and line lights when the story reaches it, and when it ends
// every part, zone and line is lit (at rest under reduced motion); the blueprints' canvas keeps its own trace. RED on
// df5e76dba: the trace drew nine of the thirteen lines and left fourteen of the twenty-three parts dark.

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k }) }))

import StoryArchitecture from './StoryArchitecture.vue'
import ArchLoom from '@/components/blueprints/ArchLoom.vue'
import type { BlueprintArch } from '@/data/blueprints/types'
import { ARCH_LAYERS, ARCH_LINKS, ARCH_TRACE, archList, archParts, orgArchitecture, type ArchRail, type Translate } from '@/services/landing/architecture'
import { STORY_SECTIONS } from '@/services/landing/story'
import { ARCH, drawingFindings, edgeCurve, edgeLabelBox, type Drawable } from '@/test/loomGeometry'
import { decl, styleRules, type StyleRule } from '@/test/sfcStyle'
import { compileStyle, parse } from 'vue/compiler-sfc'

const FE = path.resolve(__dirname, '../../../..')
const read = (rel: string) => fs.readFileSync(path.join(FE, rel), 'utf8')
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const bundle = (l: string) => JSON.parse(read(`src/i18n/locales/${l}.json`)) as Record<string, unknown>
const lookup = (b: Record<string, unknown>, key: string): unknown => key.split('.').reduce<unknown>((o, k) => (o && typeof o === 'object' ? (o as Record<string, unknown>)[k] : undefined), b)
const translator = (b: Record<string, unknown>): Translate => (key, fallback) => {
  const v = lookup(b, key)
  return typeof v === 'string' ? v : fallback
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('the architecture section renders what an organization runs (V0685 85-LC7)', () => {
  it('sits between how you check us and run your own, as section 7 of 8', () => {
    expect(STORY_SECTIONS.map((s) => s.id)).toEqual(['what-it-is', 'it-runs', 'who-answers', 'connect', 'blueprints', 'check', 'architecture', 'run-your-own'])
    expect(STORY_SECTIONS.map((s) => s.index)).toEqual([1, 2, 3, 4, 5, 6, 7, 8])
    const tpl = read('src/views/landing/LandingStory.vue').split('<script')[0]
    const at = (tag: string) => tpl.indexOf(`<${tag} />`)
    expect(at('StoryCheck')).toBeGreaterThan(0)
    expect(at('StoryArchitecture')).toBeGreaterThan(at('StoryCheck'))
    expect(at('StoryRunYourOwn')).toBeGreaterThan(at('StoryArchitecture'))
  })

  it('draws every group and every part on the canvas, and lists the same in the page', async () => {
    const w = mount(StoryArchitecture, { attachTo: document.body })
    await flushPromises()
    expect(w.find('[data-testid=story-section-architecture]').exists()).toBe(true)
    expect(w.find('.ssec-kicker').text()).toContain('For organizations')
    const parts = archParts()
    expect(parts.length).toBeGreaterThanOrEqual(20)
    // the canvas: the frame and the six groups, one shape per part, one link per line of the drawing
    const svg = w.find('[data-testid=story-arch-diagram] svg')
    expect(svg.exists()).toBe(true)
    expect(svg.findAll('.arch-zone').map((z) => z.find('.arch-zone-label').text())).toEqual(
      ["YOUR ORGANIZATION'S FRAME", ...ARCH_LAYERS.map((l) => l.label)])
    expect(svg.findAll('.arch-node .arch-node-label').map((n) => n.text())).toEqual(parts.map((p) => p.label))
    expect(svg.findAll('.arch-edge')).toHaveLength(ARCH_LINKS.length)
    // the trace replays one act; its steps are also a list for a screen reader
    expect(w.findAll('.arch-legend li')).toHaveLength(ARCH_TRACE.length)
    expect(w.find('.arch-trace-btn').exists()).toBe(true)
    expect(w.find('.arch-caption-text').text()).toBe('One act, audited across organizations')
    // the list: one group per layer, each part with its line
    for (const l of ARCH_LAYERS) {
      const g = w.find(`[data-testid=story-arch-group-${l.id}]`)
      expect(g.find('h3').text(), l.id).toBe(l.label)
      for (const p of l.parts) {
        const li = g.find(`[data-testid=story-arch-part-${p.id}]`)
        expect(li.text(), p.id).toContain(p.label)
        expect(li.text(), p.id).toContain(p.sub)
      }
    }
    expect(w.findAll('[data-testid^=story-arch-part-]')).toHaveLength(parts.length)
    // the four layers of the organization's own frame, the audit between organizations and the network between them
    expect(ARCH_LAYERS.map((l) => l.id)).toEqual(['compute', 'identity', 'governance', 'ledger', 'audit', 'network'])
  })

  it('keeps one list of parts for the canvas and the page', () => {
    const t: Translate = (_k, f) => f
    const drawn = orgArchitecture(t).nodes.map((n) => n.id)
    const listed = archList(t).flatMap((g) => g.parts.map((p) => p.id))
    expect(drawn).toEqual(archParts().map((p) => p.id))
    expect(listed).toEqual(drawn)
    expect(new Set(drawn).size).toBe(drawn.length)
    const ids = new Set(drawn)
    for (const e of ARCH_LINKS) expect(ids.has(e.from) && ids.has(e.to), e.id).toBe(true)
    const links = new Set(ARCH_LINKS.map((e) => e.id))
    for (const s of ARCH_TRACE) for (const l of s.links || []) expect(links.has(l), `${s.id}: ${l}`).toBe(true)
    for (const s of ARCH_TRACE) for (const p of s.parts || []) expect(ids.has(p), `${s.id}: ${p}`).toBe(true)
  })
})

describe('the trace tells the whole drawing and leaves it lit (V0685 85-LC7)', () => {
  const ends = Object.fromEntries(ARCH_LINKS.map((e) => [e.id, [e.from, e.to]]))
  /** What a step lights: the two ends of each line it draws, and the parts it names. */
  const reach = (s: (typeof ARCH_TRACE)[number]) => [...(s.links || []).flatMap((l) => ends[l]!), ...(s.parts || [])]
  const partIds = archParts().map((p) => p.id)
  const linkIds = ARCH_LINKS.map((e) => e.id)
  const zoneIds = ['frame', ...ARCH_LAYERS.map((l) => l.id)]
  // the canvas draws parts, lines and zones in the order of the lists, so a shape's place names it
  const litParts = (w: VueWrapper) => w.findAll('.arch-node').flatMap((n, i) => (n.classes('is-lit') ? [partIds[i]] : []))
  const drawnLinks = (w: VueWrapper) => w.findAll('.arch-edge').flatMap((e, i) => (e.attributes('data-state') === 'settled' ? [linkIds[i]] : []))
  const litZones = (w: VueWrapper) => w.findAll('.arch-zone').flatMap((z, i) => (z.classes('is-lit') ? [zoneIds[i]] : []))

  it('reaches every part and every line, and each step brings something new', () => {
    const lit = new Set<string>(), drawn = new Set<string>()
    for (const s of ARCH_TRACE) {
      const fresh = reach(s).filter((id) => !lit.has(id)).length + (s.links || []).filter((l) => !drawn.has(l)).length
      expect(fresh, `${s.id} lights nothing new`).toBeGreaterThan(0)
      for (const id of reach(s)) lit.add(id)
      for (const l of s.links || []) drawn.add(l)
    }
    expect([...lit].sort()).toEqual([...partIds].sort())
    expect([...drawn].sort()).toEqual([...linkIds].sort())
    expect(new Set(ARCH_TRACE.map((s) => s.id)).size).toBe(ARCH_TRACE.length)
  })

  it('names each step in every language the page speaks, the English bundle saying what the fallback says', () => {
    for (const l of LOCALES) for (const s of ARCH_TRACE) expect(typeof lookup(bundle(l), s.captionKey), `${l}: ${s.captionKey}`).toBe('string')
    for (const s of ARCH_TRACE) expect(lookup(bundle('en'), s.captionKey), s.id).toBe(s.caption)
  })

  it('calls the units by their name: no text of the drawing speaks of money, currencies or FX, in any language', () => {
    // the platform's units are never exchanged back into money, so the page does not call them money
    const words: Record<string, RegExp> = {
      en: /\bmoney\b|currenc/i, de: /Geld|Währung/, fr: /argent|devise/i, es: /dinero|moneda/i, pt: /dinheiro|moeda/i,
      ru: /деньг|валют|эмисси/i, ja: /お金|通貨/, ko: /돈|통화/, zh: /资金|币种|货币/,
    }
    const texts = (a: BlueprintArch) => [
      ...a.zones.flatMap((z) => [z.label, z.sub]), ...a.nodes.flatMap((n) => [n.label, n.sub]),
      ...a.edges.map((e) => e.label), ...(a.script || []).map((s) => s.caption), a.traceLabel,
    ].filter((v): v is string => typeof v === 'string' && v.length > 0)
    const cases: Array<[string, string, BlueprintArch]> = [
      ['en', 'the source', orgArchitecture((_k, f) => f)],
      ...LOCALES.map((l): [string, string, BlueprintArch] => [l, l, orgArchitecture(translator(bundle(l)))]),
    ]
    for (const [lang, name, a] of cases) {
      const all = texts(a)
      expect(all.length, name).toBeGreaterThan(60)
      for (const v of all) {
        expect(v, `${name}: ${v}`).not.toMatch(words[lang]!)
        expect(v, `${name}: ${v}`).not.toMatch(/\bFX\b/)
      }
    }
  })

  describe('on the canvas', () => {
    beforeEach(() => { vi.useFakeTimers() })
    afterEach(() => { vi.useRealTimers() })

    it('lights each part and line when the story reaches it, and ends with every part, zone and line lit', async () => {
      // the step that first reaches each part and each line
      const partStep: Record<string, number> = {}, linkStep: Record<string, number> = {}
      ARCH_TRACE.forEach((s, i) => {
        for (const id of reach(s)) partStep[id] ??= i + 1
        for (const l of s.links || []) linkStep[l] ??= i + 1
      })
      const w = mount(StoryArchitecture, { attachTo: document.body })
      await flushPromises()
      expect(litParts(w)).toEqual([])
      expect(litZones(w)).toEqual([])
      await w.find('.arch-trace-btn').trigger('click')
      // watch the story every 50 ms: the step on show when each part lights and each line lands, and each step's caption
      const partSeen: Record<string, number> = {}, linkSeen: Record<string, number> = {}, captions: string[] = []
      for (let ms = 0; ms < 40000 && !w.find('.arch-caption-done').exists(); ms += 50) {
        await vi.advanceTimersByTimeAsync(50)
        const step = w.find('.arch-caption-step')
        if (!step.exists()) continue
        const [i, n] = step.text().split('/').map(Number)
        expect(n).toBe(ARCH_TRACE.length)
        captions[i - 1] = w.find('.arch-caption-text').text()
        for (const id of litParts(w)) partSeen[id] ??= i
        for (const l of drawnLinks(w)) linkSeen[l] ??= i
      }
      expect(partSeen).toEqual(partStep)
      expect(linkSeen).toEqual(linkStep)
      expect(captions).toEqual(ARCH_TRACE.map((s) => s.caption))
      expect(litParts(w)).toEqual(partIds)
      expect(drawnLinks(w)).toEqual(linkIds)
      expect(litZones(w)).toEqual(zoneIds)
      expect(w.find('.arch').classes()).toContain('arch--complete')
      expect(w.find('.arch-caption-done').text()).toBe('TRACED')
      expect(w.find('.arch-caption-text').text()).toBe('One act, audited across organizations')
      expect(w.find('.arch-progress-fill').attributes('style')).toContain('scaleX(1)')
      expect(w.find('.arch-trace-btn').attributes('disabled')).toBeUndefined()
      // a reset puts the drawing back at rest
      await w.find('.arch-trace-reset').trigger('click')
      expect(litParts(w)).toEqual([])
      expect(drawnLinks(w)).toEqual([])
      expect(litZones(w)).toEqual([])
      expect(w.find('.arch').classes()).not.toContain('arch--complete')
      w.unmount()
    })

    it('a reset in the middle stops the story: nothing lights after it', async () => {
      const w = mount(StoryArchitecture, { attachTo: document.body })
      await flushPromises()
      await w.find('.arch-trace-btn').trigger('click')
      // into the step that lights compute's three parts one after another: the first is lit, the other two are still to come
      const start = ARCH_TRACE.findIndex((s) => s.id === 'start') + 1
      for (let ms = 0; ms < 20000 && w.find('.arch-caption-step').text() !== `${start}/${ARCH_TRACE.length}`; ms += 50) await vi.advanceTimersByTimeAsync(50)
      expect(litParts(w)).toContain('mcp')
      expect(litParts(w)).not.toContain('agents')
      await w.find('.arch-trace-reset').trigger('click')
      await vi.advanceTimersByTimeAsync(30000)
      expect(litParts(w)).toEqual([])
      expect(drawnLinks(w)).toEqual([])
      expect(w.find('.arch-caption-done').exists()).toBe(false)
      w.unmount()
    })
  })

  it('under reduced motion stands lit at rest: every part, zone and line, and the steps as a list', async () => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('prefers-reduced-motion'), media: q, addEventListener() {}, removeEventListener() {} }))
    const w = mount(StoryArchitecture, { attachTo: document.body })
    await flushPromises()
    expect(w.find('.arch').classes()).toEqual(expect.arrayContaining(['arch--static', 'arch--complete']))
    expect(litParts(w)).toEqual(partIds)
    expect(drawnLinks(w)).toEqual(linkIds)
    expect(litZones(w)).toEqual(zoneIds)
    expect(w.find('.arch-trace-btn').exists()).toBe(false)
    expect(w.find('.arch-progress').exists()).toBe(false)
    expect(w.find('.arch-legend').classes()).not.toContain('sr-only-legend')
    expect(w.findAll('.arch-legend li').map((li) => li.text())).toEqual(ARCH_TRACE.map((s) => s.caption))
  })

  it("under reduced motion the list of steps reads like the caption: the caption's face, size and contrast", () => {
    const story = styleRules(read('src/components/landing/story/StoryArchitecture.vue'))
    const loom = styleRules(read('src/components/blueprints/ArchLoom.vue'))
    const decls = (rules: StyleRule[], sel: string) => rules.find((r) => r.media === null && r.selectors.includes(sel))?.decls || {}
    const caption = { ...decls(loom, '.arch-caption-text'), ...decls(story, '.sarch :deep(.arch-caption-text)') }
    const item = { ...decls(loom, '.arch-legend li'), ...decls(story, '.sarch :deep(.arch-legend li)') }
    for (const p of ['font-family', 'font-size', 'color']) expect(item[p], p).toBe(caption[p])
    expect(caption.color, 'the caption itself').toBeTruthy()
  })

  it('moves only while it tells: every animation stops at rest and under reduced motion', () => {
    const rules = styleRules(read('src/components/blueprints/ArchLoom.vue'))
    const targets = ['.arch-node-flare', '.arch-node-wave', '.arch-node-box', '.arch-caption-text', '.arch-caption-done']
    const animated = rules.filter((r) => r.decls.animation && !/^none\b/.test(r.decls.animation))
    expect(animated.length).toBeGreaterThanOrEqual(targets.length)
    for (const r of animated) expect(targets.some((t) => r.selectors.every((sel) => sel.endsWith(t))), r.selectors.join(', ')).toBe(true)
    for (const t of targets) {
      expect(rules.some((r) => r.media === null && r.selectors.includes(`.arch--static ${t}`) && /^none\b/.test(r.decls.animation || '')), `at rest: ${t}`).toBe(true)
      expect(rules.some((r) => (r.media || '').includes('prefers-reduced-motion: reduce') && r.selectors.some((sel) => sel.endsWith(t))
        && /^none\b/.test(r.decls.animation || '')), `reduced motion: ${t}`).toBe(true)
    }
  })
})

describe('the blueprints keep their canvas (V0685 85-LC7)', () => {
  const mini: BlueprintArch = {
    zones: [{ id: 'z', label: 'Z', kind: 'frame', x: 20, y: 20, w: 960, h: 200 }],
    nodes: [{ id: 'a', label: 'a', kind: 'agent', x: 150, y: 120 }, { id: 'b', label: 'b', kind: 'registry', x: 500, y: 120 },
      { id: 'c', label: 'c', kind: 'ledger', x: 850, y: 120 }],
    edges: [{ id: 'ab', from: 'a', to: 'b' }, { id: 'bc', from: 'b', to: 'c' }],
    script: [{ edge: 'ab', dwellMs: 200, caption: 'a to b' }],
    traceLabel: 'done',
  }

  it('draws no trail, flare, mask or progress rail by default, and its trace lights only the lines it sweeps', async () => {
    const w = mount(ArchLoom, { props: { arch: mini } })
    await flushPromises()
    for (const sel of ['.arch-trail', '.arch-node-flare', '.arch-node-wave', 'mask', '.arch-progress']) expect(w.find(sel).exists(), sel).toBe(false)
    expect(w.find('.arch').classes()).not.toContain('arch--story')
    await w.find('.arch-trace-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 400))   // the blueprints' sweep ends with its animation (at least 200 ms)
    await flushPromises()
    expect(w.findAll('.arch-node').map((n) => n.classes('is-lit'))).toEqual([true, true, false])
    expect(w.findAll('.arch-edge').map((e) => e.attributes('data-state'))).toEqual(['settled', 'idle'])
    expect(w.findAll('.arch-zone.is-lit')).toHaveLength(0)
    expect(w.find('.arch-caption-done').text()).toBe('TRACED')
  })

  it('in the story variant the same script ends with the whole drawing lit (the end state is guaranteed)', async () => {
    vi.useFakeTimers()
    try {
      const w = mount(ArchLoom, { props: { arch: mini, variant: 'story' } })
      await flushPromises()
      await w.find('.arch-trace-btn').trigger('click')
      await vi.advanceTimersByTimeAsync(3000)
      expect(w.findAll('.arch-node').map((n) => n.classes('is-lit'))).toEqual([true, true, true])
      expect(w.findAll('.arch-edge').map((e) => e.attributes('data-state'))).toEqual(['settled', 'settled'])
      expect(w.findAll('.arch-zone.is-lit')).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('only parts that are built: each part names its rails (V0685 85-LC7)', () => {
  const api = read('src/assets/docs/reference/api.md')
  const routes = new Set([...api.matchAll(/^\| (GET|POST|PUT|PATCH|DELETE) \| `([^`]+)` \|/gm)].map((m) => `${m[1]} ${m[2]}`))
  const tools = new Set([...read('src/assets/docs/reference/mcp-tools.md').matchAll(/^\| `(theprotocol_\w+)` \|/gm)].map((m) => m[1]))
  const served = (r: ArchRail) => (r.kind === 'route' ? routes.has(`${r.method} ${r.path}`) : tools.has(r.tool))

  it('reads the generated reference (a sanity floor)', () => {
    expect(routes.size).toBeGreaterThan(500)
    expect(tools.size).toBeGreaterThan(300)
  })

  it.each(archParts().map((p) => [p.id, p] as const))('%s', (_id, p) => {
    expect(p.rails.length, `${p.id} has no rail`).toBeGreaterThan(0)
    expect(p.rails.filter((r) => !served(r)), `${p.id}: rails the registry does not serve`).toEqual([])
  })

  it('the audit between organizations stands on its own rails: grants, reads logged before they are served, a manifest to check offline, a regulator', () => {
    const audit = ARCH_LAYERS.find((l) => l.id === 'audit')!
    const rails = audit.parts.flatMap((p) => p.rails).map((r) => (r.kind === 'route' ? `${r.method} ${r.path}` : r.tool))
    for (const need of ['POST /api/v1/audit-grants', 'GET /api/v1/audit/{grant_id}/{read_name}', 'GET /api/v1/audit-grants/{grant_id}/evidence',
      'POST /api/v1/regulator/certificates', 'GET /.well-known/regulatory-certificates.json', 'POST /api/v1/public/attestations/verify-bundle']) {
      expect(rails, need).toContain(need)
    }
  })
})

// a wide character (Chinese, Japanese, Korean) takes about two columns of the monospace the canvas draws in
const WIDE = /[ᄀ-ᅟ⺀-꓏가-힣豈-﫿︰-﹏＀-｠￠-￦]/
const columns = (s: string) => [...s].map((c) => (WIDE.test(c) ? 'WW' : c)).join('')

function shown(l: string): Drawable & { zones: NonNullable<Drawable['zones']> } {
  const g = orgArchitecture(translator(bundle(l)))
  return {
    zones: g.zones!.map((z) => ({ ...z, label: columns(z.label), ...(z.sub ? { sub: columns(z.sub) } : {}) })),
    nodes: g.nodes.map((n) => ({ ...n, label: columns(n.label), ...(n.sub ? { sub: columns(n.sub) } : {}) })),
    edges: g.edges.map((e) => ({ ...e, ...(e.label ? { label: columns(e.label) } : {}) })),
  }
}

/** What the blueprints' checker leaves to the eye: a zone's text inside its zone, and no label or gate text across a zone's border. */
function fitFindings(g: ReturnType<typeof shown>): string[] {
  const out: string[] = []
  const zoneBox = (z: (typeof g.zones)[number]) => ({ x0: z.x, x1: z.x + z.w, y0: z.y, y1: z.y + z.h })
  for (const z of g.zones) {
    if (z.x + 14 + z.label.length * 7.7 > z.x + z.w - 8) out.push(`zone: ${z.id} title is wider than its zone`)
    if (z.sub && z.x + 14 + z.sub.length * 5.4 > z.x + z.w - 8) out.push(`zone: ${z.id} sub is wider than its zone`)
  }
  const byId = Object.fromEntries(g.nodes.map((n) => [n.id, n]))
  const texts: Array<{ what: string; x0: number; x1: number; y0: number; y1: number }> = []
  for (const e of g.edges) if (e.label) texts.push({ what: `label of ${e.id}`, ...edgeLabelBox(e.label, e.labelT, edgeCurve(byId[e.from]!, byId[e.to]!, ARCH, e.curve), ARCH) })
  for (const n of g.nodes) if (n.kind === 'gate') {
    const lw = n.label.length * ARCH.gLabCh, sw = (n.sub || '').length * ARCH.gSubCh
    texts.push({ what: `label of ${n.id}`, x0: n.x - lw / 2, x1: n.x + lw / 2, y0: n.y + ARCH.gLabY - 10, y1: n.y + ARCH.gLabY + 2 })
    if (n.sub) texts.push({ what: `sub of ${n.id}`, x0: n.x - sw / 2, x1: n.x + sw / 2, y0: n.y + ARCH.gSubY - 9, y1: n.y + ARCH.gSubY + 2 })
  }
  for (const b of texts) for (const z of g.zones) {
    const Z = zoneBox(z)
    const touches = b.x0 < Z.x1 && b.x1 > Z.x0 && b.y0 < Z.y1 && b.y1 > Z.y0
    const inside = b.x0 >= Z.x0 && b.x1 <= Z.x1 && b.y0 >= Z.y0 && b.y1 <= Z.y1
    if (touches && !inside) out.push(`border: ${b.what} crosses the border of ${z.id}`)
  }
  return out
}

describe('the drawing is clean in every language the page speaks (V0685 85-LC7)', () => {
  it.each(LOCALES)('%s', (l) => {
    const g = shown(l)
    expect(drawingFindings(g, ARCH, 1000, 760)).toEqual([])
    expect(fitFindings(g)).toEqual([])
  })

  it('finds a label that does not fit (the check can fail)', () => {
    const g = shown('en')
    const wide = { ...g, nodes: g.nodes.map((n) => (n.id === 'mcp' ? { ...n, label: 'an MCP server for every client' } : n)) }
    expect(drawingFindings(wide, ARCH, 1000, 760).some((f) => f.startsWith('text: mcp label'))).toBe(true)
    const across = { ...g, edges: g.edges.map((e) => (e.id === 'attest' ? { ...e, label: 'attests every act' } : e)) }
    expect(fitFindings(across).some((f) => f.startsWith('border: label of attest'))).toBe(true)
  })
})

describe('the public text (V0685 85-LC7)', () => {
  const en = lookup(bundle('en'), 'landingStory.arch') as Record<string, unknown>
  const strings = (o: unknown): string[] => (typeof o === 'string' ? [o] : o && typeof o === 'object' ? Object.values(o).flatMap(strings) : [])

  it('names no switch and no state of a check, and carries no em dash', () => {
    const all = strings(en).join('\n')
    expect(all).not.toMatch(/\b(?:enforce[sd]?|shadow|enabled|disabled|switch(?:ed)?|mode|flag|turned (?:on|off))\b/i)
    expect(all).not.toContain('—')
  })
})

describe("the background, in the image registry page's family (V0685 85-LC7)", () => {
  const rules = styleRules(read('src/views/landing/LandingStory.vue'))
  // a rule of the layer: a selector with one of its classes in it (the red theme's strengths come as `body.theme-sovereign .ls-ambient`)
  const ofLayer = (s: string) => s.split(/\s+/).some((t) => t.startsWith('.ls-') && !t.startsWith('.ls-main'))
  const ambient = rules.filter((r) => r.selectors.some(ofLayer))
  const outside = ambient.filter((r) => r.media === null)
  const reduced = ambient.filter((r) => (r.media || '').includes('prefers-reduced-motion: reduce'))

  it('has a grid that fades to a vignette and three slow glows that drift', () => {
    const grid = outside.find((r) => r.selectors.includes('.ls-grid'))!
    expect(grid.decls['mask-image']).toMatch(/radial-gradient/)
    expect(outside.some((r) => r.selectors.includes('.ls-vignette') && /radial-gradient/.test(r.decls.background || ''))).toBe(true)
    // one soft shape for the three glows, each with its own strength (the layer's property) and its own slow drift
    expect(outside.find((r) => r.selectors.includes('.ls-glow'))!.decls.background).toMatch(/radial-gradient/)
    const glows = outside.filter((r) => r.selectors.some((s) => /^\.ls-glow-\d$/.test(s)))
    expect(glows).toHaveLength(3)
    for (const g of glows) {
      expect(g.decls.opacity, g.selectors[0]).toMatch(/^var\(--ls-g\d\)$/)
      expect(g.decls.animation, g.selectors[0]).toMatch(/\d+s ease-in-out infinite/)
    }
  })

  it("gives the layer the red theme's strengths once compiled", () => {
    // a scoped `:global(a) b` compiles to `a` alone: the strengths would land on the body, where the layer's own win over them
    const { descriptor } = parse(read('src/views/landing/LandingStory.vue'))
    const css = descriptor.styles.map((s) => compileStyle({ source: s.content, filename: 'LandingStory.vue', id: 'data-v-lc7', scoped: !!s.scoped }).code).join('\n').replace(/\s+/g, ' ')
    expect(css).toMatch(/body\.theme-sovereign \.ls-ambient ?\{[^}]*--ls-g1: ?0?\.16/)
    expect(css).not.toMatch(/(^|\}) ?body\.theme-sovereign ?\{[^}]*--ls-/)
  })

  it('keeps the faintest small text at 4.5:1 where the strongest glow meets the beam, in both themes', () => {
    const theme = styleRules(`<style>${read('src/assets/styles/neural-command.css')}</style>`)
    const channel = (c: number) => { const v = c / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
    const lum = (c: number[]) => 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2])
    const contrast = (a: number[], b: number[]) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05) }
    const over = (top: number[], alpha: number, under: number[]) => top.map((v, i) => v * alpha + under[i] * (1 - alpha))
    const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
    const PAGE = [6, 8, 16]
    const themes = {
      cyan: { sel: ':root', layer: '.ls-ambient' },
      red: { sel: 'body.theme-sovereign', layer: ':global(body.theme-sovereign .ls-ambient)' },
    }
    const strength: Record<string, Record<string, number>> = {}
    for (const [name, t] of Object.entries(themes)) {
      const accent = decl(theme, t.sel, '--nc-primary-rgb')!.split(',').map(Number)
      const bright = hex(decl(theme, t.sel, '--nc-primary-bright')!)
      const props = outside.find((r) => r.selectors.includes(t.layer))!.decls
      strength[name] = Object.fromEntries(['--ls-g1', '--ls-g2', '--ls-g3', '--ls-beam'].map((p) => [p, Number(props[p])]))
      const glow = Math.max(strength[name]['--ls-g1'], strength[name]['--ls-g2'], strength[name]['--ls-g3'])
      // the strongest glow's middle, the beam at its peak and the shimmer's fine line on one point, and no vignette over them
      const alpha = 1 - (1 - glow) * (1 - strength[name]['--ls-beam']) * (1 - 0.016 * 0.5)
      const bg = over(accent, alpha, PAGE)
      expect(contrast(over([255, 255, 255], 0.5, bg), bg), `${name}: white at 0.5, the faintest small text`).toBeGreaterThanOrEqual(4.5)
      expect(contrast(bright, bg), `${name}: small text in the bright accent`).toBeGreaterThanOrEqual(4.5)
    }
    // cyan is the brighter accent: its strengths never pass the red theme's
    for (const p of Object.keys(strength.cyan)) expect(strength.cyan[p], p).toBeLessThanOrEqual(strength.red[p])
  })

  it('paints nothing that repaints on scroll: no blur and no filter anywhere in the layer', () => {
    for (const r of ambient) {
      expect(Object.keys(r.decls).filter((k) => k === 'filter' || k === 'backdrop-filter' || k === '-webkit-backdrop-filter'), r.selectors.join(',')).toEqual([])
      expect(Object.values(r.decls).join(' '), r.selectors.join(',')).not.toMatch(/blur\(/)
    }
  })

  it("keeps the footer's small text on the page colour: its base is opaque", () => {
    const foot = styleRules(read('src/components/landing/story/StoryFooter.vue')).find((r) => r.media === null && r.selectors.includes('.sfoot'))!
    expect(foot.decls.background).toMatch(/,\s*#060810$/)
  })

  it('stops every motion under reduced motion', () => {
    const moving = outside.filter((r) => r.decls.animation && r.decls.animation !== 'none').flatMap((r) => r.selectors)
    expect(moving.length).toBeGreaterThanOrEqual(4)
    const stopped = new Set(reduced.filter((r) => r.decls.animation === 'none').flatMap((r) => r.selectors))
    const covered = (s: string) => stopped.has(s) || (s.startsWith('.ls-glow-') && stopped.has('.ls-glow'))
    expect(moving.filter((s) => !covered(s))).toEqual([])
  })
})
