/**
 * V0688 G1: the treaty networks the globe draws. The registry's answer (partner roots with an ACTIVE treaty, their registries' card positions and
 * marks) becomes globe nodes; nothing is stored anywhere and a failed read is "none" (the switch then does not appear).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const get = vi.fn()
vi.mock('@/services/api/client', () => ({ apiClient: { get: (...a: unknown[]) => get(...a) } }))

import { fetchTreatyNetworks, treatyNodes, treatyVisual } from './treatyNetworks'

const reg = (over: Record<string, unknown> = {}) => ({
  name: 'pframe', display_name: 'Partner Frame', trust_domain: 'pframe.example.net', lat: 38.9, lng: -77.0, status: 'active',
  visual: { orb_color: '#ff8800', flare_encirclement_variant: 'inferno', icon_url: '/icon.png' },
  card_url: 'https://pframe.example.net/.well-known/registry-card.json', ...over,
})
const net = (over: Record<string, unknown> = {}) => ({ name: 'Washington Network', trust_domain: 'partner.example.net', treaty: 'active', registries: [reg()], ...over })

beforeEach(() => get.mockReset())

describe('the answer becomes globe nodes', () => {
  it('a registry of an active treaty network is a node with its position, its marks in camelCase and its network', () => {
    const [n] = treatyNodes({ networks: [net()] })
    expect(n).toMatchObject({
      name: 'pframe', displayName: 'Partner Frame', lat: 38.9, lng: -77.0, status: 'active', hopDepth: null, trustDomain: 'pframe.example.net',
      publicUrl: 'https://pframe.example.net', network: { name: 'Washington Network', treaty: true }, placedForDisplay: false,
    })
    expect(n.visual).toMatchObject({ orbColor: '#ff8800', flareEncirclementVariant: 'inferno', iconUrl: '/icon.png' })
    expect(n.id).toBe('treaty:partner.example.net:pframe.example.net')
  })
  it('only a treaty that reads "active" is read: a draining, severed or unnamed one is not drawn even when a registry sent it', () => {
    for (const treaty of ['draining', 'severed', 'withdrawn', '', null, undefined, 'ACTIVE']) expect(treatyNodes({ networks: [net({ treaty })] }), String(treaty)).toEqual([])
  })
  it('a registry whose card names no usable position is not drawn: nothing is placed for display', () => {
    const bad = [null, undefined, '38.9', Number.NaN, 91, -91]    // 0 is the equator: a position
    for (const lat of bad) expect(treatyNodes({ networks: [net({ registries: [reg({ lat })] })] }), String(lat)).toEqual([])
    expect(treatyNodes({ networks: [net({ registries: [reg({ lng: 181 })] })] })).toEqual([])
    expect(treatyNodes({ networks: [net({ registries: [reg({ lat: 0, lng: 0 })] })] })).toEqual([])     // the null island nobody declares
    expect(treatyNodes({ networks: [net({ registries: [reg({ name: '' })] })] })).toEqual([])
  })
  it('the network without a public name falls back to its trust domain, and without either is dropped', () => {
    expect(treatyNodes({ networks: [net({ name: '' })] })[0].network.name).toBe('partner.example.net')
    expect(treatyNodes({ networks: [net({ name: '', trust_domain: '' })] })).toEqual([])
  })
  it('two networks, two registries of one network and the same registry sent twice', () => {
    const out = treatyNodes({ networks: [net({ registries: [reg(), reg({ name: 'two', trust_domain: 'two.example.net' }), reg()] }), net({ name: 'B', trust_domain: 'b.example.org' })] })
    expect(out.map((n) => n.id)).toEqual(['treaty:partner.example.net:pframe.example.net', 'treaty:partner.example.net:two.example.net', 'treaty:b.example.org:pframe.example.net'])
    expect(new Set(out.map((n) => n.id)).size).toBe(3)
  })
  it('only the public card address is kept, as its origin, and only over https', () => {
    expect(treatyNodes({ networks: [net({ registries: [reg({ card_url: 'https://p.example.net/.well-known/registry-card.json' })] })] })[0].publicUrl).toBe('https://p.example.net')
    for (const card_url of ['http://p.example.net/x', 'javascript:alert(1)', 'not a url', '', null, 5]) expect(treatyNodes({ networks: [net({ registries: [reg({ card_url })] })] })[0].publicUrl, String(card_url)).toBeUndefined()
  })
  it('junk in, nothing out', () => {
    for (const a of [null, undefined, 5, 'x', [], {}, { networks: null }, { networks: {} }, { networks: [null, 5, 'x', { registries: 5 }] }]) expect(treatyNodes(a)).toEqual([])
  })
  it('the visual block keeps scalars only, key by key', () => {
    expect(treatyVisual({ orb_color: '#fff', orb_size_px: 9, halo_enabled: false, theme: { x: 1 }, flare_encirclement_overlay: ['a'] })).toMatchObject({ orbColor: '#fff', orbSizePx: 9, haloEnabled: false, theme: null, flareEncirclementOverlay: null })
    expect(treatyVisual(null)).toBeNull()
    expect(treatyVisual('x')).toBeNull()
  })
})

describe('the read', () => {
  it('asks this registry\'s public treaty-networks route and returns its nodes', async () => {
    get.mockResolvedValue({ data: { networks: [net()] } })
    const out = await fetchTreatyNetworks()
    expect(get).toHaveBeenCalledWith('/agents/locations/treaty-networks')
    expect(out).toHaveLength(1)
  })
  it('a failed read (an old registry without the route, a refusal, a network error) is no network', async () => {
    for (const e of [Object.assign(new Error('x'), { response: { status: 404 } }), Object.assign(new Error('x'), { response: { status: 429 } }), new Error('Network Error')]) {
      get.mockRejectedValueOnce(e)
      expect(await fetchTreatyNetworks()).toEqual([])
    }
  })
})

describe('nothing is stored', () => {
  const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'treatyNetworks.ts'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
  it('the module touches no cookie, local storage or session storage', () => {
    expect(src).not.toMatch(/localStorage|sessionStorage|document\.cookie|indexedDB|\bcookie\b/i)
  })
})
