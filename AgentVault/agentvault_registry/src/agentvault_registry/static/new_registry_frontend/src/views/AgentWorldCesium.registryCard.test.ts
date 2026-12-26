// V0677 77-KA: AgentWorld uses the shared registry card parts (DESIGN_2026-11-25_REGISTRY_CARD.md, AgentWorld). The view is never driven by a
// browser suite, so its wiring is read from its source and its logic is tested in services/registryCard/registryNode.test.ts.
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'AgentWorldCesium.vue'), 'utf8')
const template = src.slice(src.indexOf('<template>'), src.lastIndexOf('</template>'))

describe('AgentWorld and the registry card', () => {
  it('a registry hover is the shared RegistryHoverCard, fed by registryNode', () => {
    expect(template).toContain('<RegistryHoverCard :registry="hoveredRegistryData"')
    expect(src).toMatch(/registryHoverData\(r as any, regCardCache\.get\(r\.name\)/)
  })
  it('the inline selected-registry panel and its hover copy are gone', () => {
    expect(template).not.toContain('SELECTED REGISTRY PANEL')
    expect(template).not.toMatch(/class="aw-rc-/)
    expect(template).not.toContain("hoveredRegistry.health != null ? hoveredRegistry.health + '%' : '100%'")
    expect(src).not.toContain('loadSelectedRegistryCard')
  })
  it('a deep link (?focus=) opens the shared modal', () => {
    const focus = src.slice(src.indexOf('function applyFocusFromQuery'), src.indexOf('function flyToAgent'))
    expect(focus).toContain('showRegCard.value = true')
    expect(focus).not.toContain('selectedRegistry.value = target')
  })
  it('every placement carries whether the card declared it, and no description or protocol is invented', () => {
    expect(src).toContain('placedForDisplay: lp.placedForDisplay')      // V0688 G4: ownNodePlacement says it (the card's position decides; the known city is the marked fallback)
    expect(src).toContain('placedForDisplay: topoPlaced')
    expect(src).toContain('placedForDisplay: pcPlaced')
    expect(src).not.toMatch(/sovereign registry node`/)
    expect(src).not.toMatch(/federation_protocol_version \|\| '1\.0'/)
  })
})
