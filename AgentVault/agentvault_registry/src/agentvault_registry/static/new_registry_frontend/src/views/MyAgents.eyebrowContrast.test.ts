/**
 * V0674 (the console proof of 2026-11-24): My Agents' eyebrow ("SOVEREIGN REGISTRY") read 2.5:1 against the page's dark ground (axe color-contrast, serious:
 * the Provider bond door's accessibility check, twice). Its colour was rgba(primary, 0.4), from the V0171 tree. The page's own CSS is resolved here for BOTH
 * themes' primary (neural 0,210,210 and sovereign 220,38,38) over the measured ground (#0a0d16) and must read 4.5:1 or more (WCAG AA, small text).
 * RED on the cut: 2.5:1 in the neural theme.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const GROUND = [10, 13, 22]
const THEMES = { neural: [0, 210, 210], sovereign: [220, 38, 38] }

const lin = (c: number) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4) }
const lum = (rgb: number[]) => 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])
const ratio = (a: number[], b: number[]) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }
const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
const over = (fg: number[], a: number) => fg.map((c, i) => a * c + (1 - a) * GROUND[i])

/** the colour a `color:` declaration of the rule gives, over the ground, for a theme's primary; null for a form this test does not know */
function resolve(value: string, primary: number[]): number[] | null {
  let m = value.match(/^rgba\(\s*var\(--nc-primary-rgb\)\s*,\s*([\d.]+)\s*\)$/)
  if (m) return over(primary, parseFloat(m[1]))
  m = value.match(/^rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)$/)
  if (m) return over([+m[1], +m[2], +m[3]], parseFloat(m[4]))
  m = value.match(/^color-mix\(\s*in srgb\s*,\s*rgb\(var\(--nc-primary-rgb\)\)\s*([\d.]+)%\s*,\s*(#[0-9a-f]{6})\s*\)$/i)
  if (m) { const p = parseFloat(m[1]) / 100; const o = hex(m[2]); return primary.map((c, i) => p * c + (1 - p) * o[i]) }
  return null
}

describe('My Agents eyebrow', () => {
  const src = fs.readFileSync(path.resolve(__dirname, 'MyAgents.vue'), 'utf8')
  const rule = src.match(/\.fleet-eyebrow\s*\{([^}]*)\}/)![1].replace(/\/\*[\s\S]*?\*\//g, '')
  const colours = [...rule.matchAll(/(?:^|;|\s)color:\s*([^;]+);/g)].map((x) => x[1].trim())

  it('has a colour this test can read', () => { expect(colours.length).toBeGreaterThan(0) })

  it.each(Object.entries(THEMES))('reads 4.5:1 or more in the %s theme, for every colour the rule declares (the last one that a browser takes, and the fallback before it)', (_name, primary) => {
    for (const c of colours) {
      const rgb = resolve(c, primary)
      expect(rgb, `a colour form this test does not know: ${c}`).not.toBeNull()
      expect(ratio(rgb!, GROUND), c).toBeGreaterThanOrEqual(4.5)
    }
  })
})
