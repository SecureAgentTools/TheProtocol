// V0685 (gwo_d3b0ba2b8ff1aa4af4d6c47d, 85-LA5; design C11, C12): the landing page reads the blueprint band from the generated atlas file and never
// imports the blueprint data (the data would ride into the landing chunk). Read from the page's own source, because the page is too large to mount
// and a landing page is not driven by a browser. Red on d05c824a8 (main): 21 rows and four numbers typed in the page.
import { describe, expect, it } from 'vitest'
import source from './LandingPage.vue?raw'
import { BLUEPRINTS } from '@/data/blueprints'

const imports = [...source.matchAll(/(?:\bfrom\s+|\bimport\(\s*)['"]([^'"]+)['"]/g)].map((m) => m[1]!)
const band = (() => {
  const a = source.indexOf('<div class="lbp-pulse">')
  const b = source.indexOf('<!-- Flagship trio -->')
  expect(a, 'the stat pulse is on the page').toBeGreaterThan(0)
  expect(b, 'the flagship trio follows it').toBeGreaterThan(a)
  return source.slice(a, b)
})()

describe('the landing page\'s blueprint band is read, not typed', () => {
  it('the page imports the generated atlas file', () => {
    expect(imports).toContain('@/data/landingAtlas.generated.json')
  })

  it('the page imports no blueprint data, so the landing chunk does not carry it', () => {
    const hits = imports.filter((i) => /(^|\/)data\/blueprints(\/|$)/.test(i) || /\/blueprints\/(arch|rails|index)/.test(i))
    expect(hits).toEqual([])
    // the control: the same pattern finds the import it is meant to catch
    expect(["@/data/blueprints", "../data/blueprints/index", "@/data/blueprints/arch/meridian"].every((i) => /(^|\/)data\/blueprints(\/|$)/.test(i))).toBe(true)
  })

  it('the four stat slots hold the atlas\'s numbers, in order, and no digit', () => {
    const slots = [...band.matchAll(/<span class="lbp-stat-num">([^<]*)<\/span>/g)].map((m) => m[1]!.trim())
    expect(slots).toEqual(['{{ lbpStats.blueprints }}', '{{ lbpStats.rails }}', '{{ lbpStats.architectures }}', '{{ lbpStats.phases }}'])
    for (const s of slots) expect(s).not.toMatch(/\d/)
  })

  it('the index and the flagship trio are the atlas\'s: no blueprint row is typed in the page', () => {
    // each is the atlas's list whole: nothing sliced, filtered or appended on the way (a band showing 21 of 33 would read as a bug)
    expect(source).toMatch(/^const lbpIndex = atlas\.index\s*$/m)
    expect(source).toMatch(/^const lbpFeatured = atlas\.featured\s*$/m)
    expect(source).toMatch(/^const lbpStats = atlas\.stats\s*$/m)
    expect(source).not.toMatch(/const lbp(?:Index|Featured)\s*=\s*\[/)
    for (const b of BLUEPRINTS) expect(source, `a row for ${b.id} typed in the page`).not.toContain(`id: '${b.id}'`)
  })

  it('the page no longer says its counts are a hand-kept mirror', () => {
    expect(source).not.toMatch(/static mirror of/i)
    expect(source).not.toMatch(/carriers gate \(=21\)/)
  })
})
