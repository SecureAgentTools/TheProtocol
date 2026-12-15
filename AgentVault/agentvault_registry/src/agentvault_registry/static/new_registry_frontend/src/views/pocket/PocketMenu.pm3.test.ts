/**
 * V0685 85-PM3 (the console proof of cut 6, the accessibility sweep on the phone Menu): the signed-in text on the sign-out row (.pm-out > .pm-val)
 * read 3.42:1 (#955658 on #0d0f13). The row is red (#ff8a8a) and its value is faded to .55 like every row's value; a faded red on a near-black
 * surface falls under 4.5:1, where the white-ish values of the other rows stay above it. The sign-out row's value now has an opacity of its own.
 * The rules are read as text (nothing is laid out here). RED on 5072f1975: 3.4:1.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { decl, styleRules } from '@/test/sfcStyle'

type RGB = [number, number, number]
const hex = (h: string): RGB => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as RGB
const lin = (c: number) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
const lum = ([r, g, b]: RGB) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
const ratio = (a: RGB, b: RGB) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05) }
const BG = hex('#0d0f13')                                   // the surface the sweep measured it on

const rules = styleRules(fs.readFileSync(path.resolve(__dirname, 'PocketMenu.vue'), 'utf8'))
const red = hex(decl(rules, '.pm-out', 'color') as string)
const opacityOf = (selector: string) => Number(decl(rules, selector, 'opacity'))
const over = (a: number): RGB => red.map((c, i) => a * c + (1 - a) * BG[i]) as RGB

describe('the sign-out row\'s signed-in text (85-PM3)', () => {
  it('reads at least 4.5:1 on the surface', () => {
    const a = decl(rules, '.pm-out .pm-val', 'opacity') !== undefined ? opacityOf('.pm-out .pm-val') : opacityOf('.pm-val')
    expect(ratio(over(a), BG)).toBeGreaterThanOrEqual(4.5)
  })

  it('the old opacity read about 3.4:1 on it (control: the model matches the measurement)', () => {
    expect(ratio(over(0.55), BG)).toBeCloseTo(3.42, 0)
  })

  it('every other row\'s value keeps its look (.55)', () => {
    expect(decl(rules, '.pm-val', 'opacity')).toBe('0.55')
  })
})
