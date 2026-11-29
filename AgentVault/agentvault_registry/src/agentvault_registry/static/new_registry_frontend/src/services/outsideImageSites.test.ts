/**
 * V0663 (order gwo_e3187dbb237a06e8261c1dfc): a peer registry's logo is drawn only through the registry. Avatars and
 * flare logos are drawn in two components (UserAvatar, FlareBadge) that route every address themselves
 * (registryImage.test.ts); a registry logo is read in several views, so this gate reads them all: a read of a
 * registry card's icon must sit on a line that draws it through registryLogo (T10: by name for a peer), or be
 * one of the places listed here that only carry it or show this registry's own card to its admin.
 * The profile preview is the one place that draws an address as typed (UserAvatar's `direct`), and only there.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = path.resolve(__dirname, '..')
const LOGO_READ = /\bvisual\??\.(icon_url|iconUrl)\b|\brcVisual\.icon_url\b|\bme\??\.icon_url\b|\bvis\.value\.icon_url\b/
// T10 (Batch B P5 O2): a registry's logo is drawn through registryLogo (services/peerAssets): a peer by NAME from the registry's own route, this registry's own where it is.
// resolvePeerAsset / registryImageSrc on such a line was the V0663 way (the peer's address through the outbound guard, refused for a peer on this host).
const ROUTED = /\bregistryLogo\(/

/** [file, a substring of the line, why it may read the raw value] */
const CARRIERS: Array<[string, string, string]> = [
  ['views/PublicExplore.vue', 'if (me?.icon_url', "this registry's own logo (the signed-in frame's own card), drawn through registryImageSrc: it stays on its own origin"],
  ['views/RegistryCardEditor.vue', 'card.visual', "this registry's own card, a path on this origin, in its admin's editor"],
  ['views/FederationDiscovery.vue', '//   3. visual.icon_url', 'a comment'],
  ['views/AgentWorldCesium.vue', '-else-if="hoveredRegistry.visual?.iconUrl"', 'a v-if; the src is resolveRegIcon(...) (registryLogo)'],
  ['views/AgentWorldCesium.vue', '-else-if="selectedRegistry.visual?.iconUrl"', 'a v-if; the src is resolveRegIcon(...) (registryLogo)'],
  ['components/RegistryHoverCard.vue', 'v-else-if="r.visual?.iconUrl"', 'a v-if; the src is resolvedIconUrl (registryLogo)'],
  ['views/GalacticMap.vue', 'iconUrl: rcVisual.icon_url', 'stored for RegistryHoverCard, which draws it through registryLogo'],
  ['views/UniverseView.vue', 'iconUrl: rcVisual.icon_url', 'stored for RegistryHoverCard, which draws it through registryLogo'],
  ['views/AgentWorldCesium.vue', 'iconUrl: rcVisual.icon_url', 'stored for resolveRegIcon, which draws it through registryLogo'],
]

function sourceFiles(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) return e.name === 'node_modules' ? [] : sourceFiles(p)
    if (e.name.endsWith('.test.ts') || e.name.endsWith('.spec.ts')) return []
    return /\.(vue|ts)$/.test(e.name) ? [p] : []
  })
}
const rel = (f: string) => path.relative(SRC, f).split(path.sep).join('/')

describe('outside images are drawn from the registry', () => {
  const files = sourceFiles(SRC)

  it('reads the source tree', () => {
    expect(files.length).toBeGreaterThan(300)
  })

  it('every read of a registry logo is resolved through the registry', () => {
    const bad: string[] = []
    for (const f of files) {
      const r = rel(f)
      fs.readFileSync(f, 'utf8').split('\n').forEach((line, i) => {
        if (!LOGO_READ.test(line) || ROUTED.test(line)) return
        if (CARRIERS.some(([file, sub]) => file === r && line.includes(sub))) return
        bad.push(`${r}:${i + 1}: ${line.trim().slice(0, 140)}`)
      })
    }
    expect(bad, `draw these through registryLogo:\n${bad.join('\n')}`).toEqual([])
  })

  it("a registry logo is keyed by the registry's manifest name, never by a name its card claims about itself (session-code's re-review of C5)", () => {
    // a relayed row named like the real one's key could win a by-card-name lookup: the console passes the name it knows the registry by (the topology's, the source's), not identity.registry_name or a display name
    const bad: string[] = []
    for (const f of files) {
      fs.readFileSync(f, 'utf8').split('\n').forEach((line, i) => {
        const m = line.match(/\bregistryLogo\(([^)]*)\)/)
        if (m && /registry_name|display_?[nN]ame|\bident\b|\.identity\b/.test(m[1].split(',')[0])) bad.push(`${rel(f)}:${i + 1}: ${line.trim().slice(0, 140)}`)
      })
    }
    expect(bad, `key the logo by the registry's own name:\n${bad.join('\n')}`).toEqual([])
    expect(files.filter((f) => /\bregistryLogo\(/.test(fs.readFileSync(f, 'utf8')) && !f.endsWith('services/peerAssets.ts')).map(rel).sort()).toEqual([
      'components/RegistryHoverCard.vue', 'components/SovereignRegistryCard.vue', 'views/AgentWorldCesium.vue', 'views/FederationDiscovery.vue'])
  })

  it('the two components that draw avatars and flare logos route their addresses', () => {
    const ua = fs.readFileSync(path.join(SRC, 'components/common/UserAvatar.vue'), 'utf8')
    const fb = fs.readFileSync(path.join(SRC, 'components/common/FlareBadge.vue'), 'utf8')
    expect(ua).toMatch(/const effectiveAvatarUrl = computed\([\s\S]{0,300}registryImageSrc\(/)
    expect(fb).toMatch(/const effectiveLogoUrl = computed\([\s\S]{0,200}registryImageSrc\(/)
  })

  it("only the profile preview draws an address as typed", () => {
    const users = files.filter((f) => /<UserAvatar[^>]*\bdirect\b/.test(fs.readFileSync(f, 'utf8'))).map(rel)
    expect(users).toEqual(['views/Settings.vue'])
  })
})
