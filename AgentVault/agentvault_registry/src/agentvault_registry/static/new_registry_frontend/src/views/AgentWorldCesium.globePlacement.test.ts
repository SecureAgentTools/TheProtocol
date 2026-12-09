/**
 * V0680 80-GL: the globe (on CLAUDE.md's do-not-Playwright list) wires services/registryCard/globePlacement, read from its source:
 * - a direct peer is found by its row name, else by its address's host, and one registry draws one glyph;
 * - the fan-out moves only the registry glyphs and their halos, at the camera's current height, and is recomputed as the camera moves;
 *   it never assigns a registry's lat/lng (the hover card, the arcs and the agents read what the card declares) and never calls anything.
 * The behaviour itself is pinned in services/registryCard/globePlacement.test.ts. RED on 8f69472ed (v0679/cut): none of it is wired.
 */
import { describe, expect, it } from 'vitest'
import source from './AgentWorldCesium.vue?raw'

function body(name: string): string {
  const at = source.indexOf(`function ${name}(`)
  expect(at, `function ${name}`).toBeGreaterThan(-1)
  const open = source.indexOf('{', at)
  let depth = 0
  for (let i = open; i < source.length; i++) {
    if (source[i] === '{') depth++
    else if (source[i] === '}' && --depth === 0) return source.slice(open, i + 1)
  }
  return ''
}

describe('the globe places registries through globePlacement', () => {
  it('a direct peer is found by its name, else by its host, and the peer rows are one per registry', () => {
    expect(source).toMatch(/import \{[^}]*\bdistinctPeers\b[^}]*\bresolvePeerPosition\b[^}]*\} from '@\/services\/registryCard\/globePlacement'/)
    expect(source).toMatch(/const localPeers = distinctPeers\(localPeersAll as any\[\], _trustedRegsEarly\)/)
    expect(source).toMatch(/const trustedCoord = trustedByName\.get\(peerNameKey\) \|\| resolvePeerPosition\(peer as any, _trustedRegsEarly\)/)
  })

  it('every build of the glyphs lays them out, and the camera\'s moves lay them out again, with the listener removed on unmount', () => {
    expect(body('buildRegistryEntities')).toContain('layoutRegistryGlyphs(true)')
    expect(source).toMatch(/v\.camera\.changed\.addEventListener\(onCameraLayout\)/)
    expect(source).toMatch(/v\.camera\.changed\.removeEventListener\(onCameraLayout\)/)
  })

  it('the layout is for display only: it moves glyphs and halos, never a registry\'s lat/lng, and calls nothing', () => {
    const b = body('layoutRegistryGlyphs')
    expect(b).toMatch(/fanOut\(worldRegistries\.value\.map\(r => \(\{ id: r\.id, lat: r\.lat, lng: r\.lng \}\)\), kpp\)/)
    expect(b).toMatch(/glyph\.position = at/)
    expect(b).toMatch(/halo\.position = /)
    expect(b).not.toMatch(/\.(lat|lng)\s*=[^=]/)
    expect(b).not.toMatch(/apiClient|fetch\(|localStorage|sessionStorage/)
  })
})
