import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import catalog from '@/data/proxy/catalog.generated.json'
import {
  PROXY_NAMED_SOURCES, TERMINAL_TABS, activeCircuits, authorityCards, checkCards, connectCards, formatRate, isoCounts,
  liabilityOn, mathBlocks, mcpCounts, networkFees, physicalFacts, physicalOn, pocketRouteServed, proxyCounts,
  regulatorFacts, terminalText, type CapabilityConfig,
} from './capabilities'

// V0685 85-LB3: the gating table of sections 3 to 6: each capability key on or off, its card shown or absent, and every
// number a card carries read from its source (null, a dash, while the source has not answered). RED on fea8be83c (no
// such module).

const SRC = path.resolve(__dirname, '../..')
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8')
const ids = (cards: { id: string }[]) => cards.map((c) => c.id)
const lineIds = (cfg: CapabilityConfig, id = 'workflows') => authorityCards(cfg, false).find((c) => c.id === id)?.lines.map((l) => l.id)

describe('section 3: each card where its key is on (V0685 85-LB3)', () => {
  const COCKPIT: CapabilityConfig = { liability_mode: 'enforce', cockpit_desk_enabled: true }
  it.each([
    ['liability enforce and the desk', { liability_mode: 'enforce', cockpit_desk_enabled: true }, true],
    ['liability shadow and the desk', { liability_mode: 'shadow', cockpit_desk_enabled: true }, true],
    ['liability ENFORCE written in capitals', { liability_mode: ' ENFORCE ', cockpit_desk_enabled: true }, true],
    ['liability off', { liability_mode: 'off', cockpit_desk_enabled: true }, false],
    ['no liability mode', { cockpit_desk_enabled: true }, false],
    ['liability on, the desk off', { liability_mode: 'enforce', cockpit_desk_enabled: false }, false],
    ['liability on, the desk unstated', { liability_mode: 'enforce' }, false],
    ['the desk as a string', { liability_mode: 'enforce', cockpit_desk_enabled: 'true' as unknown as boolean }, false],
  ] as [string, CapabilityConfig, boolean][])('cockpit: %s', (_l, cfg, shown) => {
    expect(ids(authorityCards(cfg, false)).includes('cockpit')).toBe(shown)
  })

  it('the cockpit card carries its hands line and its door', () => {
    const c = authorityCards(COCKPIT, false)[0]!
    expect(c.lines.map((l) => l.id)).toEqual(['hands'])
    expect(c.door?.to).toBe('/docs/30')
  })

  it.each([[true, ['pocket']], [false, []]] as [boolean, string[]][])('pocket where the console serves its route (%s)', (served, want) => {
    expect(ids(authorityCards({}, served))).toEqual(want)
  })

  it.each([
    ['the Guild on', { guild_enabled: true }, true],
    ['the Guild off', { guild_enabled: false }, false],
    ['the Guild unstated', {}, false],
    ['templates on but no Guild', { workflow_templates_enabled: true }, false],
  ] as [string, CapabilityConfig, boolean][])('workflows: %s', (_l, cfg, shown) => {
    expect(ids(authorityCards(cfg, false)).includes('workflows')).toBe(shown)
  })

  it.each([
    ['agreed tests on and templates on', { guild_enabled: true, guild_acceptance_mode: 'on', workflow_templates_enabled: true }, ['tests', 'templates']],
    ['agreed tests in shadow', { guild_enabled: true, guild_acceptance_mode: 'shadow', workflow_templates_enabled: true }, ['templates']],
    ['agreed tests off', { guild_enabled: true, guild_acceptance_mode: 'off' }, []],
    ['templates off', { guild_enabled: true, guild_acceptance_mode: 'on', workflow_templates_enabled: false }, ['tests']],
  ] as [string, CapabilityConfig, string[]][])('the workflows card\'s lines: %s', (_l, cfg, want) => {
    expect(lineIds(cfg)).toEqual(want)
  })

  it('all three, in order, on a frame that has them; none on a config not yet read', () => {
    expect(ids(authorityCards({ ...COCKPIT, guild_enabled: true }, true))).toEqual(['cockpit', 'pocket', 'workflows'])
    expect(authorityCards(null, false)).toEqual([])
    expect(authorityCards(undefined, false)).toEqual([])
  })

  it('liabilityOn reads shadow and enforce only', () => {
    expect(['shadow', 'enforce', 'off', '', 'on'].map((m) => liabilityOn({ liability_mode: m }))).toEqual([true, true, false, false, false])
  })

  it("the Pocket route is read from the router's paths", () => {
    expect(pocketRouteServed(['/', '/pocket', '/docs/:chapter?'])).toBe(true)
    expect(pocketRouteServed(['/', '/pocket/send', '/pockets'])).toBe(false)
  })

  it("the console's router serves /pocket (the card's gate holds on this build)", () => {
    expect(read('router/index.ts')).toMatch(/path:\s*'\/pocket',/)
  })
})

describe('the folded drawer (V0685 85-LB3)', () => {
  it.each([
    ['active circuits', ['fairMarkupPolicy/v2.0.0'], ['zk', 'eigentrust', 'fees', 'ladder']],
    ['no active circuit', [], ['eigentrust', 'fees', 'ladder']],
    ['the list not read', null, ['eigentrust', 'fees', 'ladder']],
  ] as [string, string[] | null, string[]][])('%s', (_l, circuits, want) => {
    expect(mathBlocks(circuits)).toEqual(want)
  })

  it('the circuit list: active entries only, by their id; null without a list', () => {
    const list = { circuits: [
      { circuit_id: 'fairMarkupPolicy/v2.0.0', status: 'active' },
      { circuit_id: 'fairMarkupPolicy/v1.0.0', status: 'retired' },
      { circuit_id: 'contentSafetyAttestation/v2.0.0', status: 'ACTIVE' },
      { circuit_id: '', status: 'active' },
      { status: 'active' },
      'junk',
    ] }
    expect(activeCircuits(list)).toEqual(['fairMarkupPolicy/v2.0.0', 'contentSafetyAttestation/v2.0.0'])
    expect(activeCircuits({ circuits: [] })).toEqual([])
    expect(activeCircuits({})).toBeNull()
    expect(activeCircuits(null)).toBeNull()
  })

  it("the fees are the card's: intra base and max, cross base; null when any is missing", () => {
    const card = { fees: { intra_registry: { base_rate_percent: 0.5, max_rate_percent: 5.0 }, cross_registry: { base_rate_percent: 0.75 } } }
    expect(networkFees(card)).toEqual({ base: 0.5, max: 5, cross: 0.75 })
    expect(networkFees({ fees: { intra_registry: { base_rate_percent: 0.5, max_rate_percent: 5 } } })).toBeNull()
    expect(networkFees({ fees: { intra_registry: { base_rate_percent: '0.5', max_rate_percent: 5 }, cross_registry: { base_rate_percent: 1 } } })).toBeNull()
    expect(networkFees({})).toBeNull()
    expect(networkFees(null)).toBeNull()
  })

  it('a rate keeps one decimal, in the reader\'s locale', () => {
    expect([formatRate(0.5, 'en'), formatRate(5, 'en'), formatRate(0.5, 'de'), formatRate(0.125, 'en')]).toEqual(['0.5', '5.0', '0,5', '0.125'])
  })
})

describe('section 4: the Physical AI card where the frame runs physical profiles (V0685 85-LB3)', () => {
  it.each([
    ['on', { physical_profiles: { status: 'on' } }, ['physical', 'sdk', 'proxy', 'mcp']],
    ['shadow', { physical_profiles: { status: 'shadow' } }, ['sdk', 'proxy', 'mcp']],
    ['ON in capitals', { physical_profiles: { status: 'ON' } }, ['physical', 'sdk', 'proxy', 'mcp']],
    ['no block', {}, ['sdk', 'proxy', 'mcp']],
    ['a null block', { physical_profiles: null }, ['sdk', 'proxy', 'mcp']],
  ] as [string, CapabilityConfig, string[]][])('%s', (_l, cfg, want) => {
    expect(connectCards(cfg)).toEqual(want)
    expect(physicalOn(cfg)).toBe(want.includes('physical'))
  })

  it("the card carries the frame's own safety sentence and witness limits; nothing where profiles are not on", () => {
    const cfg = { physical_profiles: { status: 'on', safety: ' No software signal replaces a hardware stop. ', witnesses: { max: 9, dispute_window_days: 30 } } }
    expect(physicalFacts(cfg)).toEqual({ safety: 'No software signal replaces a hardware stop.', witnessesMax: 9, disputeDays: 30 })
    expect(physicalFacts({ physical_profiles: { status: 'on' } })).toEqual({ safety: null, witnessesMax: null, disputeDays: null })
    expect(physicalFacts({ physical_profiles: { status: 'shadow', safety: 'x' } })).toBeNull()
  })

  it('the MCP numbers come from the tool reference the build carries', () => {
    const md = read('assets/docs/reference/mcp-tools.md')
    const tools = Number(/(\d+) tools in (\d+) groups/.exec(md)![1])
    const core = Number(/^## Core \((\d+)\)$/m.exec(md)![1])
    const groups = (md.match(/^## (?!Presets)[^\n]+\(\d+\)\s*$/gm) || []).length
    expect(mcpCounts(md)).toEqual({ tools, groups, core })
    expect(tools).toBeGreaterThan(0)
    expect(mcpCounts('no numbers here')).toBeNull()
    expect(mcpCounts('1,234 tools in 7 groups.')).toEqual({ tools: 1234, groups: 7, core: null })
  })

  it("the proxy's numbers come from the SDK's catalog; internal plugins are not counted", () => {
    const p = catalog.plugins as Record<string, { name: string; internal?: boolean }[]>
    const open = (k: string) => p[k]!.filter((x) => x.internal !== true).map((x) => x.name)
    expect(proxyCounts(catalog)).toEqual({ sources: open('source'), sinks: open('sink').length, actions: open('action').length })
    expect(proxyCounts({ plugins: { source: [{ name: 'a' }, { name: 'b', internal: true }], sink: [], action: [{ name: 'c' }] } }))
      .toEqual({ sources: ['a'], sinks: 0, actions: 1 })
    expect(proxyCounts({ plugins: { source: [] } })).toBeNull()
    expect(proxyCounts({ plugins: { source: [{ name: 'a' }], sink: [{ name: 'b' }] } })).toBeNull()
    expect(proxyCounts(null)).toBeNull()
  })

  it('every connector the proxy card names is a source in the catalog', () => {
    const sources = proxyCounts(catalog)!.sources
    for (const s of PROXY_NAMED_SOURCES) expect(sources, s).toContain(s)
  })

  it('the terminal: install, a first agent, an MCP client pointed at this registry; no credential in any tab', () => {
    expect(TERMINAL_TABS).toEqual(['pip', 'python', 'mcp'])
    expect(terminalText('pip', '')).toContain('pip install theprotocol-sdk')
    expect(terminalText('python', '')).toContain('create_a2a_router(EchoAgent())')
    expect(terminalText('mcp', 'https://eu.example.test/')).toContain('claude mcp add --transport http theprotocol https://eu.example.test/mcp')
    expect(terminalText('mcp', '')).toContain(' <registry>/mcp')
    for (const tab of TERMINAL_TABS) expect(terminalText(tab, 'https://x.test')).not.toMatch(/avreg_[A-Za-z0-9]{8,}|eyJ[A-Za-z0-9_-]{10,}/)
  })
})

describe('section 6: audit grants and regulator frames where the frame has them (V0685 85-LB3)', () => {
  it.each([
    ['audit on, regulators drawn', { audit_grants_enabled: true }, ['frames', 'regulators'], ['supply', 'audit', 'regulators', 'iso']],
    ['audit off, regulators drawn', { audit_grants_enabled: false }, ['regulators'], ['supply', 'regulators', 'iso']],
    ['audit on, no regulators', { audit_grants_enabled: true }, ['frames'], ['supply', 'audit', 'iso']],
    ['audit as a string', { audit_grants_enabled: 'true' as unknown as boolean }, [], ['supply', 'iso']],
    ['nothing read', null, [], ['supply', 'iso']],
  ] as [string, CapabilityConfig | null, string[], string[]][])('%s', (_l, cfg, legend, want) => {
    expect(checkCards(cfg, legend as never)).toEqual(want)
  })

  it('the regulator frames the topology draws, and whether every certificate seen is a demonstration', () => {
    const topology = {
      frames: [
        { trust_domain: 'eu.example', regulated_by: [{ regulator_trust_domain: ' ROSA.example ', demonstration: true },
          { regulator_trust_domain: 'op.example', demonstration: true }] },
        { trust_domain: 'rosa.example' }, { trust_domain: 'spiffe://nila.example/' },
      ],
      cloud_operators: [{ trust_domain: 'op.example', is_mainframe: false, regulated_by: [{ regulator_trust_domain: 'nila.example', demonstration: true }] }],
    }
    expect(regulatorFacts(topology)).toEqual({ frames: 2, demonstration: true })
    const real = { frames: [...topology.frames, { trust_domain: 'asia.example', regulated_by: [{ regulator_trust_domain: 'nila.example', demonstration: false }] }] }
    expect(regulatorFacts(real)).toEqual({ frames: 2, demonstration: false })
    const undrawn = { frames: [{ trust_domain: 'eu.example', regulated_by: [{ regulator_trust_domain: 'far.example', demonstration: true }] }] }
    expect(regulatorFacts(undrawn)).toEqual({ frames: 0, demonstration: false })
    expect(regulatorFacts(null)).toBeNull()
  })

  it('the ISO numbers come from the alignment the console publishes', () => {
    const md = read('content/compliance/ISO_42001_Alignment.md')
    const m = /\*\*Summary\*\*:\s*(\d+) IMPLEMENTED,\s*(\d+) PARTIAL,\s*(\d+) MISSING/.exec(md)!
    expect(isoCounts(md)).toEqual({ subClauses: Number(m[1]) + Number(m[2]) + Number(m[3]), implemented: Number(m[1]) })
    expect(isoCounts('**Summary**: 3 IMPLEMENTED, 1 PARTIAL, 2 MISSING')).toEqual({ subClauses: 6, implemented: 3 })
    expect(isoCounts('no summary')).toBeNull()
  })
})

describe("sections 3 to 6's copy types no number and says no value word (V0685 85-LB3)", () => {
  const en = JSON.parse(read('i18n/locales/en.json')).landingStory as Record<string, unknown>
  const flat = (o: unknown, p: string): [string, string][] =>
    typeof o === 'string' ? [[p, o]] : Object.entries(o as Record<string, unknown>).flatMap(([k, v]) => flat(v, `${p}.${k}`))
  const strings = ['s3', 'math', 's4', 's5', 's6'].flatMap((k) => flat(en[k], `landingStory.${k}`))
  // names that carry digits and are not counts: a standard, a norm, a protocol
  const NAMES = /ISO\/IEC 42001|VDA 5050|\bL1\b|\bA2A\b|EigenTrust\+\+/g
  const VALUE = /\b(?:un)?stak(?:e|ed|es|er|ers|ing)?\b|\btokens?\b|\byield|\bearn|\bbank|\bfloats?\b|\bprofit|\binvest|\binterest\b|\bdividend|\breward|\bapy\b|\breturns?\b/i

  it('there are strings to check', () => {
    expect(strings.length).toBeGreaterThan(60)
  })

  it.each(strings)('%s', (_key, text) => {
    expect(text.replace(NAMES, '').replace(/\{\w+\}/g, '')).not.toMatch(/\d/)
    expect(text).not.toMatch(VALUE)
  })
})
