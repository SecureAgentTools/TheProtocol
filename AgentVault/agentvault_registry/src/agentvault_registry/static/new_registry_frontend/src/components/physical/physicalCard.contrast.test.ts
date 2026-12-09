import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0683 83-PB: the physical card, the compute card, their filters and the pay page's machine notice pass the console's
 * contrast floor (4.5:1, WCAG AA for normal text). Every colour a component's own style declares for text is read
 * against the brightest point of the ground it is drawn on: the card's opaque ground with its faint wash at its
 * strongest, the amber aside's wash over it, the filter rail's page with the filter card's 2% white, and the send
 * sheet with the notice's own amber wash.
 */
type RGB = [number, number, number]
const hex = (h: string): RGB => [0, 2, 4].map((i) => parseInt(h.slice(1 + i, 3 + i), 16)) as RGB
const over = (rgb: RGB, a: number, bg: RGB): RGB => rgb.map((c, i) => Math.round(a * c + (1 - a) * bg[i])) as RGB
function luminance([r, g, b]: RGB): number {
  const lin = (c: number) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
}
const ratio = (a: RGB, b: RGB) => { const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05) }

const amber = hex('#efc98a')
const grounds: Record<string, RGB[]> = {
  // the card ground with its hatch at full strength, and the amber aside (5%) over that
  'PhysicalCard.vue': [over(amber, 0.035, hex('#0c0f16')), over(amber, 0.05, over(amber, 0.035, hex('#0c0f16')))],
  'ComputeCard.vue': [over(hex('#8fd3c7'), 0.04, hex('#0a0e16')), over(amber, 0.05, over(hex('#8fd3c7'), 0.04, hex('#0a0e16')))],
  'PhysicalFilters.vue': [over([255, 255, 255], 0.02, hex('#0f121b')), hex('#0a0e1a')],
  'ComputeFilters.vue': [over([255, 255, 255], 0.02, hex('#0f121b')), hex('#0a0e1a')],
  'PayMachineNotice.vue': [over(amber, 0.06, hex('#0c0f15'))],
}
const file = (name: string) => path.resolve(__dirname, name.startsWith('Compute') ? '../compute' : '.', name)
function textColours(name: string): { sel: string; rgb: RGB }[] {
  const src = fs.readFileSync(file(name), 'utf8')
  const css = src.slice(src.indexOf('<style'))
  const out: { sel: string; rgb: RGB }[] = []
  for (const m of css.matchAll(/([^{}]+)\{([^}]*)\}/g)) {
    const c = m[2].match(/(?:^|[\s;])color:\s*([^;]+);/)
    if (!c) continue
    const v = c[1].trim()
    if (!/^#[0-9a-f]{6}$/i.test(v)) throw new Error(`${name} ${m[1].trim()}: a colour this test does not read: ${v}`)
    out.push({ sel: m[1].trim(), rgb: hex(v) })
  }
  return out
}

describe('contrast of the physical and compute surfaces', () => {
  for (const [name, gs] of Object.entries(grounds)) {
    it(`${name}: every text colour reaches 4.5:1 on its ground`, () => {
      const cs = textColours(name)
      expect(cs.length, `${name} declares text colours`).toBeGreaterThan(3)
      const low = cs.flatMap((c) => gs.map((g) => ({ c, r: ratio(c.rgb, g) }))).filter((x) => x.r < 4.5)
        .map((x) => `${x.c.sel}: ${x.r.toFixed(2)}`)
      expect(low).toEqual([])
    })
  }
})
