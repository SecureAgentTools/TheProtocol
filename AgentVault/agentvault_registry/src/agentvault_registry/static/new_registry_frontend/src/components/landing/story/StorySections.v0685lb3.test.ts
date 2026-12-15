import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'
import atlas from '@/data/landingAtlas.generated.json'
import catalog from '@/data/proxy/catalog.generated.json'
import { COMPLIANCE_DOCS } from '@/content/complianceDocs'
import { registryBase } from '@/services/frameHost'

// V0685 85-LB3: sections 3 to 6 of the story landing page, mounted on stubbed sources: each card only where the frame's
// registry-config, topology, card or circuit list says it has the capability, and each number from its source (a dash
// until it answers). RED on fea8be83c (the four sections were empty shells: no cards, no drawer, no terminal).

vi.mock('@/composables/useI18n', async () => {
  const { ref } = await import('vue')
  const fill = (s: string, p: Record<string, unknown>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(p[k] ?? `{${k}}`))
  return { useI18n: () => ({ t: (_k: string, f?: string) => f ?? _k, tp: (_k: string, f: string, p: Record<string, unknown>) => fill(f, p), locale: ref('en') }) }
})
// The generated catalog lists as many sinks as sources, and the generated atlas as many architectures as blueprints, so
// a slot reading its neighbour's number would look right; the sections mount on copies with one entry fewer where two
// would tie. Every expectation below reads the same (mocked) imports.
vi.mock('@/data/proxy/catalog.generated.json', async (importOriginal) => {
  const real = (await importOriginal()) as Record<string, any>
  const d = real.default ?? real
  const plugins = { ...d.plugins, sink: d.plugins.sink.slice(1) }
  return { ...real, plugins, default: { ...d, plugins } }
})
vi.mock('@/data/landingAtlas.generated.json', async (importOriginal) => {
  const real = (await importOriginal()) as Record<string, any>
  const d = real.default ?? real
  const stats = { ...d.stats, architectures: d.stats.architectures - 1 }
  return { ...real, stats, default: { ...d, stats } }
})
vi.mock('@/composables/useRegistryConfig', async () => {
  const { ref } = await import('vue')
  const config = ref<Record<string, unknown>>({})
  return { useRegistryConfig: () => ({ config }), __config: config }
})

import * as registryConfig from '@/composables/useRegistryConfig'
import { __resetStoryLive } from '@/composables/landing/useStoryLive'
import StoryAuthority from './StoryAuthority.vue'
import StoryConnect from './StoryConnect.vue'
import StoryBlueprints from './StoryBlueprints.vue'
import StoryCheck from './StoryCheck.vue'

const SRC = path.resolve(__dirname, '../../..')
const config = (registryConfig as unknown as { __config: { value: Record<string, unknown> } }).__config
const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))

const CARD = { identity: { software_version: 'TheProtocolReleaseV0684' },
  fees: { intra_registry: { base_rate_percent: 0.5, max_rate_percent: 5.0 }, cross_registry: { base_rate_percent: 0.75 } } }
const CIRCUITS = { circuits: [
  { circuit_id: 'fairMarkupPolicy/v2.0.0', status: 'active' }, { circuit_id: 'fairMarkupPolicy/v1.0.0', status: 'retired' },
  { circuit_id: 'contentSafetyAttestation/v2.0.0', status: 'active' },
] }
let answers: Record<string, () => Promise<Response>>
let held: Record<string, (r: Response) => void>

function route(url: string): Promise<Response> {
  for (const [suffix, fn] of Object.entries(answers)) if (String(url).includes(suffix)) return fn()
  return json({}, 404)
}
/** An answer that waits until the test releases it. */
function hold(suffix: string): void {
  answers[suffix] = () => new Promise<Response>((resolve) => { held[suffix] = resolve })
}

async function mountIt(component: unknown, routes: string[] = []) {
  const records: RouteRecordRaw[] = [...routes.map((p) => ({ path: p, component: { render: () => null } })),
    { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes: records })
  await router.push('/')
  const w = mount(component as never, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
  return w
}
const testids = (w: Awaited<ReturnType<typeof mountIt>>, prefix: string) =>
  w.findAll(`[data-testid^=${prefix}]`).map((e) => e.attributes('data-testid'))

beforeEach(() => {
  __resetStoryLive()
  config.value = {}
  held = {}
  answers = {
    '/.well-known/registry-card.json': () => json(CARD),
    '/api/v1/circuits/': () => json(CIRCUITS),
    '/api/v1/public/topology': () => json({ frames: [] }),
    '/api/v1/public/supply-invariant': () => json({ delta: 0, checked_at: '2026-12-13T04:49:12Z' }),
    '/api/v1/agents/locations/emission-policies': () => json([]),
    '/api/v1/stack-health': () => json({ services: [] }),
  }
  vi.stubGlobal('fetch', vi.fn((url: string) => route(url)))
})
afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('section 3, who answers for an agent (V0685 85-LB3)', () => {
  const FULL = { liability_mode: 'enforce', cockpit_desk_enabled: true, guild_enabled: true, guild_acceptance_mode: 'on', workflow_templates_enabled: true }

  it('every card, in order, on a frame that has them all', async () => {
    config.value = FULL
    const w = await mountIt(StoryAuthority, ['/pocket'])
    expect(testids(w, 'story-card-').filter((x) => /^story-card-[a-z]+$/.test(x!))).toEqual(['story-card-cockpit', 'story-card-pocket', 'story-card-workflows'])
    expect(w.find('[data-testid=story-card-cockpit-hands]').exists()).toBe(true)
    expect(w.find('[data-testid=story-card-workflows-tests]').exists()).toBe(true)
    expect(w.find('[data-testid=story-card-workflows-templates]').exists()).toBe(true)
    expect(w.find('[data-testid=story-card-cockpit-door]').attributes('href')).toBe('/docs/30')
  })

  it.each([
    ['liability off', { ...FULL, liability_mode: 'off' }, ['/pocket'], ['pocket', 'workflows']],
    ['the desk off', { ...FULL, cockpit_desk_enabled: false }, ['/pocket'], ['pocket', 'workflows']],
    ['no Pocket route', FULL, [], ['cockpit', 'workflows']],
    ['the Guild off', { ...FULL, guild_enabled: false }, ['/pocket'], ['cockpit', 'pocket']],
  ] as [string, Record<string, unknown>, string[], string[]][])('%s', async (_l, cfg, routes, want) => {
    config.value = cfg
    const w = await mountIt(StoryAuthority, routes)
    expect(testids(w, 'story-card-').filter((x) => /^story-card-[a-z]+$/.test(x!))).toEqual(want.map((id) => `story-card-${id}`))
  })

  it('no card container where the frame has none of them; the drawer stays', async () => {
    const w = await mountIt(StoryAuthority)
    expect(w.find('[data-testid=story-authority-cards]').exists()).toBe(false)
    expect(w.find('[data-testid=story-math]').exists()).toBe(true)
  })

  it('the drawer: proofs with the circuits listed as read; the fees a dash until the card answers, then its own', async () => {
    hold('/.well-known/registry-card.json')
    const w = await mountIt(StoryAuthority)
    expect(w.findAll('[data-testid=story-math-circuit]').map((c) => c.text())).toEqual(['fairMarkupPolicy/v2.0.0', 'contentSafetyAttestation/v2.0.0'])
    expect(w.find('[data-testid=story-math-fee-local]').text()).toBe('–')
    expect(w.find('[data-testid=story-math-fee-cross]').text()).toBe('–')
    held['/.well-known/registry-card.json']!(new Response(JSON.stringify(CARD), { status: 200 }))
    await flushPromises()
    expect(w.find('[data-testid=story-math-fee-local]').text()).toBe('0.5 % – 5.0 %')
    expect(w.find('[data-testid=story-math-fee-cross]').text()).toBe('0.75 %')
    expect(w.find('[data-testid=story-math-names]').text()).toBe('zero-knowledge proofs · EigenTrust++ · fees · the offence ladder')
  })

  it('no proofs block where the circuit list fails or lists no active circuit', async () => {
    answers['/api/v1/circuits/'] = () => json({ detail: 'down' }, 503)
    let w = await mountIt(StoryAuthority)
    expect(w.find('[data-testid=story-math-zk]').exists()).toBe(false)
    expect(w.find('[data-testid=story-math-names]').text()).toBe('EigenTrust++ · fees · the offence ladder')
    w.unmount(); __resetStoryLive()
    answers['/api/v1/circuits/'] = () => json({ circuits: [{ circuit_id: 'fairMarkupPolicy/v1.0.0', status: 'retired' }] })
    w = await mountIt(StoryAuthority)
    expect(w.find('[data-testid=story-math-zk]').exists()).toBe(false)
  })

  it('reputation states the L1 norm and no figure for the threshold', async () => {
    const w = await mountIt(StoryAuthority)
    expect(w.find('[data-testid=story-math-norm]').text()).toContain('L1 norm')
    expect(w.find('[data-testid=story-math-eigentrust]').text()).not.toMatch(/10\s*[-−]\s*6|0\.15|∞/)
  })
})

describe('section 4, how you connect (V0685 85-LB3)', () => {
  it('the Physical AI card with the frame\'s own safety sentence, where physical profiles are on', async () => {
    config.value = { physical_profiles: { status: 'on', safety: 'The machine\'s own controller enforces the limits.' } }
    const w = await mountIt(StoryConnect)
    expect(w.find('[data-testid=story-connect-physical]').exists()).toBe(true)
    expect(w.find('[data-testid=story-connect-physical-safety]').text()).toBe('The machine\'s own controller enforces the limits.')
  })

  it.each([['shadow', { physical_profiles: { status: 'shadow' } }], ['absent', {}]])('no Physical AI card where profiles are %s', async (_l, cfg) => {
    config.value = cfg
    const w = await mountIt(StoryConnect)
    expect(w.find('[data-testid=story-connect-physical]').exists()).toBe(false)
    expect(w.find('[data-testid=story-connect-sdk]').exists()).toBe(true)
  })

  it("the SDK's version, the proxy's plugins and the MCP catalog's size, as the build carries them", async () => {
    const w = await mountIt(StoryConnect)
    expect(w.find('[data-testid=story-connect-sdk-version]').text()).toBe(catalog.sdk_version)
    const p = catalog.plugins as Record<string, { internal?: boolean }[]>
    const open = (k: string) => p[k]!.filter((x) => x.internal !== true).length
    expect(new Set([open('source'), open('sink'), open('action')]).size).toBe(3)
    expect(w.find('[data-testid=story-connect-proxy-counts]').text()).toBe(`${open('source')} sources · ${open('sink')} sinks · ${open('action')} actions`)
    const md = fs.readFileSync(path.join(SRC, 'assets/docs/reference/mcp-tools.md'), 'utf8')
    const [, tools, groups] = /(\d+) tools in (\d+) groups/.exec(md)!
    const core = /^## Core \((\d+)\)$/m.exec(md)![1]
    expect(w.find('[data-testid=story-connect-mcp-body]').text())
      .toBe(`${Number(tools).toLocaleString('en')} tools in ${groups} groups, for any MCP client. Gateway mode lists the ${core} core tools and the tools that find and load the rest.`)
  })

  it('the terminal: install first, then a first agent, then an MCP client pointed at this registry', async () => {
    const w = await mountIt(StoryConnect)
    const code = () => w.find('[data-testid=story-connect-code]').text()
    expect(code()).toContain('pip install theprotocol-sdk')
    await w.find('[data-testid=story-connect-tab-python]').trigger('click')
    expect(code()).toContain('from theprotocol.agent import BaseA2AAgent, a2a_method, create_a2a_router')
    expect(w.find('[data-testid=story-connect-tab-python]').attributes('aria-selected')).toBe('true')
    await w.find('[data-testid=story-connect-tab-mcp]').trigger('click')
    expect(code()).toContain(`theprotocol ${registryBase(window.location.origin)}/mcp`)
    expect(code()).toContain('avreg_<your developer API key>')
  })
})

describe('section 5, what people build (V0685 85-LB3)', () => {
  it("the atlas's four numbers, its flagship three and its index, from the generated atlas", async () => {
    const w = await mountIt(StoryBlueprints)
    expect(new Set([atlas.stats.blueprints, atlas.stats.rails, atlas.stats.architectures, atlas.stats.phases]).size).toBe(4)
    expect(['count', 'rails', 'architectures', 'phases'].map((k) => w.find(`[data-testid=story-bp-${k}]`).text()))
      .toEqual([atlas.stats.blueprints, atlas.stats.rails, atlas.stats.architectures, atlas.stats.phases].map((n) => n.toLocaleString('en')))
    // V0685 85-LC4: the three shown are the atlas's range pick (finance, trade, machines at work)
    expect(w.findAll('[data-testid^=story-bp-featured-]').map((a) => a.attributes('href'))).toEqual(atlas.range.map((f) => `/blueprints/${f.id}`))
    const rows = w.findAll('[data-testid^=story-bp-row-]')
    expect(rows).toHaveLength(atlas.index.length)
    expect(rows.length).toBe(atlas.stats.blueprints)
    expect(rows.map((r) => r.attributes('href'))).toEqual(atlas.index.map((r) => `/blueprints/${r.id}`))
    expect(w.find('[data-testid=story-bp-door]').attributes('href')).toBe('/blueprints')
  })

  it('the section imports the generated atlas and not the blueprint modules', () => {
    const src = fs.readFileSync(path.join(__dirname, 'StoryBlueprints.vue'), 'utf8')
    expect(src).toContain("from '@/data/landingAtlas.generated.json'")
    expect(src).not.toMatch(/@\/data\/blueprints['/]/)
  })
})

describe('section 6, how you check us (V0685 85-LB3)', () => {
  it('the supply: a dash until the invariant answers, then its drift and when it was checked', async () => {
    hold('/api/v1/public/supply-invariant')
    const w = await mountIt(StoryCheck)
    // V0685 85-LC2: the figure is the hero's reading (a dash until read, Δ 0 for a read 0)
    expect(w.find('[data-testid=story-check-supply-value]').text()).toBe('Δ –')
    expect(w.find('[data-testid=story-check-supply-at]').exists()).toBe(false)
    held['/api/v1/public/supply-invariant']!(new Response(JSON.stringify({ delta: 0, checked_at: '2026-12-13T04:49:12Z' }), { status: 200 }))
    await flushPromises()
    expect(w.find('[data-testid=story-check-supply-value]').text()).toBe('Δ 0')
    expect(w.find('[data-testid=story-check-supply-at]').text()).toBe('checked 04:49 UTC')
  })

  it.each([
    ['audit grants on', { audit_grants_enabled: true }, true],
    ['audit grants off', { audit_grants_enabled: false }, false],
    ['unstated', {}, false],
  ])('%s', async (_l, cfg, shown) => {
    config.value = cfg
    const w = await mountIt(StoryCheck)
    expect(w.find('[data-testid=story-check-audit]').exists()).toBe(shown)
  })

  it("regulator frames where the frame's topology draws one, saying so when each certificate is a demonstration", async () => {
    answers['/api/v1/public/topology'] = () => json({ frames: [
      { trust_domain: 'eu.example', regulated_by: [{ regulator_trust_domain: 'rosa.example', demonstration: true }] },
      { trust_domain: 'rosa.example' },
    ] })
    const w = await mountIt(StoryCheck)
    expect(w.find('[data-testid=story-check-regulators]').exists()).toBe(true)
    expect(w.find('[data-testid=story-check-regulators-count]').text()).toBe('Regulator frames in this network: 1')
    expect(w.find('[data-testid=story-check-regulators-demo]').exists()).toBe(true)
  })

  it('a frame that is itself a regulator shows the card without a count; a real certificate is not called a demonstration', async () => {
    config.value = { regulator_role_enabled: true }
    answers['/api/v1/public/topology'] = () => json({ frames: [{ trust_domain: 'eu.example' }] })
    let w = await mountIt(StoryCheck)
    expect(w.find('[data-testid=story-check-regulators]').exists()).toBe(true)
    expect(w.find('[data-testid=story-check-regulators-count]').exists()).toBe(false)
    expect(w.find('[data-testid=story-check-regulators-demo]').exists()).toBe(false)
    w.unmount(); __resetStoryLive(); config.value = {}
    answers['/api/v1/public/topology'] = () => json({ frames: [
      { trust_domain: 'eu.example', regulated_by: [{ regulator_trust_domain: 'rosa.example', demonstration: false }] },
      { trust_domain: 'rosa.example' },
    ] })
    w = await mountIt(StoryCheck)
    expect(w.find('[data-testid=story-check-regulators-count]').text()).toBe('Regulator frames in this network: 1')
    expect(w.find('[data-testid=story-check-regulators-demo]').exists()).toBe(false)
  })

  it('no regulator card where the topology draws none', async () => {
    answers['/api/v1/public/topology'] = () => json({ frames: [{ trust_domain: 'eu.example' }] })
    const w = await mountIt(StoryCheck)
    expect(w.find('[data-testid=story-check-regulators]').exists()).toBe(false)
  })

  it('ISO/IEC 42001: the size of the self-assessment and the documents the console publishes', async () => {
    const w = await mountIt(StoryCheck)
    const md = fs.readFileSync(path.join(SRC, 'content/compliance/ISO_42001_Alignment.md'), 'utf8')
    const m = /\*\*Summary\*\*:\s*(\d+) IMPLEMENTED,\s*(\d+) PARTIAL,\s*(\d+) MISSING/.exec(md)!
    const n = Number(m[1]) + Number(m[2]) + Number(m[3])
    expect(w.find('[data-testid=story-check-iso-body]').text())
      .toBe(`Self-assessed against ${n} sub-clauses, not certified. ${COMPLIANCE_DOCS.length} documents you can read.`)
    expect(w.find('[data-testid=story-check-own]').exists()).toBe(true)
  })
})

describe('the story page carries sections 3 to 6 (V0685 85-LB3)', () => {
  it('each section once, in the story\'s order, and no empty shell left', () => {
    const src = fs.readFileSync(path.join(SRC, 'views/landing/LandingStory.vue'), 'utf8')
    const tpl = src.slice(0, src.indexOf('<script'))
    const order = ['StoryLiveProof', 'StoryAuthority', 'StoryConnect', 'StoryBlueprints', 'StoryCheck', 'StoryRunYourOwn']
    const at = order.map((c) => tpl.indexOf(`<${c} />`))
    expect(at.every((i) => i >= 0)).toBe(true)
    expect([...at].sort((a, b) => a - b)).toEqual(at)
    for (const c of order) expect(tpl.split(`<${c} />`).length - 1, c).toBe(1)
    expect(tpl).not.toContain('<StorySection')
  })
})
