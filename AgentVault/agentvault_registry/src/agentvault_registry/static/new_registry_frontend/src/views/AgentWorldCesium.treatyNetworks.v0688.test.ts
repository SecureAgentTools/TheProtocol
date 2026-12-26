/**
 * V0688 G1 and G4 on the globe view. The globe is a Cesium view that no headless browser can drive (it falls back to a software renderer and hangs), so
 * what can be pinned mechanically is the shape of the rules, read from the source with its comments stripped (a gate that reads prose measures the explanation):
 *   G1  a treaty-network switch, OFF by default and stored nowhere, shown only while this registry holds a treaty; the networks drawn as marks of their own
 *       beside the registries (never inside the registry list), a legend line while it is on, the same switch on the landing page's globe;
 *   G4  this registry's own node stands where its own card declares, on every page; an administrator's location is never asked for, and a registry the
 *       globe had to scatter is marked as placed for display.
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const code = (t: string) =>
  t.replace(/<!--[\s\S]*?-->/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '').replace(/^\s*\*.*$/gm, '').replace(/\s\/\/ .*$/gm, '')
const globe = code(readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'AgentWorldCesium.vue'), 'utf8'))
const between = (a: string, b: string) => { const i = globe.indexOf(a); const j = globe.indexOf(b, i + a.length); expect(i, a).toBeGreaterThan(-1); expect(j, b).toBeGreaterThan(i); return globe.slice(i, j) }

describe('G1: the treaty-network switch', () => {
  it('is a plain ref that starts off', () => {
    expect(globe).toMatch(/const showTreatyNetworks = ref\(false\)/)
  })
  it('is kept nowhere: the treaty code reads and writes no cookie, local storage or session storage', () => {
    const treatyCode = [
      between('const treatyNodes = ref', 'const TREATY_OUTLINE'),
      between('function diamondSprite', 'function agentDotSprite'),
      between('function buildTreatyEntities', 'function layoutRegistryGlyphs'),
    ].join('\n')
    expect(treatyCode).not.toMatch(/localStorage|sessionStorage|document\.cookie|indexedDB/)
    expect(globe).not.toMatch(/(localStorage|sessionStorage)[^\n]*(treaty|Treaty)|(treaty|Treaty)[^\n]*(localStorage|sessionStorage)/)
    expect(globe).not.toMatch(/watch\(showTreatyNetworks, \([^)]*\) => \{[^}]*(Storage|cookie)/)
  })
  it('is drawn and removed by one builder that draws nothing while it is off', () => {
    const b = between('function buildTreatyEntities', 'function layoutRegistryGlyphs')
    expect(b).toContain('treatyEntities.forEach(e => v.entities.remove(e))')
    expect(b).toMatch(/if \(!showTreatyNetworks\.value\) \{[^}]*return/)
    expect(globe).toContain('watch(showTreatyNetworks, () => buildTreatyEntities())')
    expect(between('function buildRegistryEntities', 'function buildTreatyEntities')).toContain('buildTreatyEntities()')
  })
  it('draws the treaty registries as marks of their own, never inside the list of this registry\'s registries', () => {
    const b = between('function buildTreatyEntities', 'function layoutRegistryGlyphs')
    expect(b).toContain("entityType: 'treatyRegistry'")
    expect(b).toContain('diamondSprite(')
    expect(b).not.toMatch(/worldRegistries/)
    expect(globe).not.toMatch(/worldRegistries\.value\.push\([^)]*treaty/i)
    expect(globe).not.toMatch(/regs\.push\([^)]*treatyNodes/)
  })
  it('asks for the networks with the rest of the load, without waiting for them, and never from this registry\'s own directory', () => {
    expect(globe).toContain('void fetchTreatyNetworks().then((nodes) => { treatyNodes.value = nodes; buildTreatyEntities() })')
    expect(globe).toContain("from '@/services/registryCard/treatyNetworks'")
  })
  it('the switch appears only while this registry holds a treaty, with a legend line while it is on, in the standalone panel and on the landing page\'s globe', () => {
    const switches = globe.match(/data-testid="aw-treaty-switch"/g) || []
    expect(switches.length).toBe(2)
    expect(globe).toMatch(/<label v-if="treatyNodes\.length" class="aw-toggle" data-testid="aw-treaty-switch"[^>]*><input type="checkbox" v-model="showTreatyNetworks" \/>/)
    expect(globe).toMatch(/<div v-if="embedded && globeInteractive && treatyNodes\.length" class="aw-treaty-embedded"/)
    const legends = globe.match(/<div v-if="showTreatyNetworks[^>]*data-testid="aw-treaty-legend"/g) || []
    expect(legends.length).toBe(2)
    expect(globe).toContain("tr('globeTreaty.legend'")
    expect(globe).toContain("tr('globeTreaty.switch'")
  })
  it('the landing page\'s globe turns the switch off again when the visitor resumes auto-rotate', () => {
    expect(between('function disableGlobeInteraction', 'const showSignalFilters')).toContain('showTreatyNetworks.value = false')
  })
  it('a hovered treaty registry shows the shared card with the network and no card of this registry\'s fetching; a click only flies there', () => {
    const hov = between('const hoveredRegistryData = computed', 'const hoverPos = ref')
    expect(hov).toContain('if (r.network?.treaty) return registryHoverData(r as any)')
    expect(between("} else if (type === 'treatyRegistry') {", "} else if (type === 'registry' || type === 'registryHalo' || type === 'registryPillar') {\n        const reg")).not.toMatch(/showRegCard|rememberRegistryCard|emit\(/)
    expect(globe).toMatch(/type === 'registryPillar' \|\| type === 'treatyRegistry'\) \{\n\s+hoveredRegistry\.value = /)
  })
})

describe('G4: where a registry stands', () => {
  it('asks for no administrator location, neither this registry\'s own nor a peer\'s', () => {
    expect(globe).not.toContain('/agents/locations/operator')
    expect(globe).not.toMatch(/operatorRes|operatorLat|operatorLng|opData/)
  })
  it('reads this registry\'s own card on every page, the landing page\'s globe included', () => {
    const load = between('async function loadData', 'const PEER_API_MAP')
    expect(load).toContain('const ownCard = await registryCardView.fetchCard(null)')
    expect(load).not.toMatch(/ownCard = props\.embedded/)
    expect(load).toContain('ownNodePlacement(ownCard, getRegistryCoords(localName))')
    expect(load).toContain('placedForDisplay: lp.placedForDisplay')
  })
  it('marks a registry the globe had to scatter or place by a name map as placed for display, also the ones seeded from the backend\'s topology', () => {
    expect(globe).toContain('lat: coords.lat, lng: coords.lng, placedForDisplay: !hasServerCoords,')
    expect(globe).toContain('placedForDisplay: pcPlaced')
  })
})
