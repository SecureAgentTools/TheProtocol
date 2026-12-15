import { describe, expect, it } from 'vitest'
import { registryBase } from '@/services/frameHost'
import { cardRelease, headerLinks, legendClasses, pillMenu, statusVerdict } from './story'

// V0685 85-LB1: the story landing page's pure parts: the release a card states, the header's links, the pill's menu,
// the status verdict and the globe legend's classes (only those the serving frame's topology has). RED on 43a92ea8f: no
// such module.

const row = (name: string, td: string, mainframe: boolean, regulators: string[] = []) => ({
  name, trust_domain: td, is_mainframe: mainframe, peer_type: mainframe ? 'frame' : 'cloud_operator',
  regulated_by: regulators.map((r) => ({ regulator_trust_domain: r })),
})

// the shapes /api/v1/public/topology answers on a flagship and on a sandbox frame (names made up)
const FLAGSHIP = {
  frames: [row('north', 'north.example', true, ['watch.example']), row('watch', 'watch.example', true)],
  cloud_operators: [row('harbour', 'flag.example', false, ['watch.example'])],
  discovered: [], direct_peers: [],
}
const SANDBOX = {
  frames: [row('sbx-b', 'sbx-b.example', true, ['sbx-r.example']), row('sbx-r', 'sbx-r.example', true)],
  cloud_operators: [row('sbxop', 'sbx-a.example', false, ['sbx-r.example'])],
}

describe('the release a card states (V0685 85-LB1)', () => {
  it.each([
    ['TheProtocolReleaseV0684', 'V0684'],
    ['MoreCompliantThenYourWholeComplianceFrameworkV0548', 'V0548'],
    ['TheProtocolReleaseV685', 'V0685'],
  ])('%s -> %s', (v, want) => {
    expect(cardRelease({ identity: { software_version: v } })).toBe(want)
  })

  it.each([[{ identity: { software_version: 'dev' } }], [{ identity: { software_version: 684 } }], [{ identity: {} }], [{}], [null], ['V0684']])(
    'none for %j', (card) => { expect(cardRelease(card)).toBeNull() })
})

describe("the header's links (V0685 85-LB1)", () => {
  it('five with the journal, four without', () => {
    expect(headerLinks({ journal_enabled: true }).map((l) => l.to)).toEqual(['/explore', '/blueprints', '/compliance', '/docs', '/blog'])
    expect(headerLinks({ journal_enabled: false }).map((l) => l.to)).toEqual(['/explore', '/blueprints', '/compliance', '/docs'])
    expect(headerLinks(null).map((l) => l.id)).toEqual(['explore', 'blueprints', 'compliance', 'docs'])
  })
})

describe("the pill's menu (V0685 85-LB1)", () => {
  it("names the serving frame's own registry", () => {
    const m = Object.fromEntries(pillMenu('https://sbx.example/').map((i) => [i.id, i]))
    expect(Object.keys(m)).toEqual(['status', 'card', 'api', 'mcp', 'showcase'])
    expect(m.status.to).toBe('/status')
    expect(m.card.href).toBe('https://sbx.example/.well-known/registry-card.json')
    expect(m.api.href).toBe('https://sbx.example/docs')
    expect(m.mcp.copy).toBe('https://sbx.example/mcp/sse')
    expect(m.showcase.to).toBe('/showcase')
  })

  it("on the apex, the flagship's documented registry address", () => {
    const m = Object.fromEntries(pillMenu(registryBase('https://theprotocol.cloud')).map((i) => [i.id, i]))
    expect(m.card.href).toBe('https://api.theprotocol.cloud/.well-known/registry-card.json')
    expect(m.mcp.copy).toBe('https://api.theprotocol.cloud/mcp/sse')
  })
})

describe('the status verdict (V0685 85-LB1)', () => {
  it.each([
    [{ scored_healthy: 11, scored_total: 11, healthy: 12, total: 13 }, 'up'],
    [{ scored_healthy: 10, scored_total: 11 }, 'partial'],
    [{ healthy: 4, total: 4 }, 'up'],
    [{ healthy: 3, total: 4 }, 'partial'],
    [{ scored_healthy: 0, scored_total: 0 }, 'wait'],
    [{}, 'wait'],
    [null, 'wait'],
  ])('%j -> %s', (h, want) => { expect(statusVerdict(h)).toBe(want) })
})

describe("the globe legend's classes (V0685 85-LB1)", () => {
  it('none before the topology answered', () => {
    expect(legendClasses(null, { environment: 'production' })).toEqual([])
  })

  it('a flagship: frames, cloud operators and the regulator frame its rows name', () => {
    expect(legendClasses(FLAGSHIP, { environment: 'production', regulator_role_enabled: false })).toEqual(['frames', 'operators', 'regulators'])
  })

  it('a sandbox frame names the sandbox too', () => {
    expect(legendClasses(SANDBOX, { environment: 'sandbox' })).toEqual(['frames', 'operators', 'sandbox', 'regulators'])
  })

  it('a frame alone: frames only', () => {
    expect(legendClasses({ frames: [], cloud_operators: [] }, { environment: 'production' })).toEqual(['frames'])
  })

  it('a regulator the topology does not draw is not on the legend', () => {
    const t = { frames: [row('north', 'north.example', true, ['far.example'])], cloud_operators: [] }
    expect(legendClasses(t, { environment: 'production' })).toEqual(['frames'])
  })

  it('a regulator frame names itself', () => {
    expect(legendClasses({ frames: [] }, { environment: 'production', regulator_role_enabled: true })).toEqual(['frames', 'regulators'])
  })
})
