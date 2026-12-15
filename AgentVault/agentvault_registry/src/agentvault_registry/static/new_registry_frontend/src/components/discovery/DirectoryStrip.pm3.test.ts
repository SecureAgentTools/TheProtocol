/**
 * V0685 85-PM3 (the console proof of cut 6, the accessibility sweep on the phone explore pages): the freshness label of the directory strip
 * ("8s ago") read 3.72:1 on its surface (#656e74 on #060e16). It sits in .disc-idx-meta (opacity .7) and carries an opacity of its own (.6), so the
 * two multiply to .42 of the page's light text: below the 4.5:1 that small text must reach. The unit tests lay nothing out, so the rules are read
 * as text and the colour the browser measured is rebuilt from them: the text colour is what the measured colour implies at the old opacity.
 * RED on 5072f1975: the label came out 3.7:1.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { decl, styleRules } from '@/test/sfcStyle'

type RGB = [number, number, number]
const BG: RGB = [0x06, 0x0e, 0x16]                        // the page surface the sweep measured
const MEASURED: RGB = [0x65, 0x6e, 0x74]                  // the label's colour on it, at the old effective opacity
const OLD_EFFECTIVE = 0.7 * 0.6
const TEXT = MEASURED.map((c, i) => (c - (1 - OLD_EFFECTIVE) * BG[i]) / OLD_EFFECTIVE) as RGB
const lin = (c: number) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
const lum = ([r, g, b]: RGB) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
const ratio = (a: RGB, b: RGB) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05) }
const over = (a: number): RGB => TEXT.map((c, i) => a * c + (1 - a) * BG[i]) as RGB

const rules = styleRules(fs.readFileSync(path.resolve(__dirname, 'DirectoryStrip.vue'), 'utf8'))

describe('the directory strip\'s freshness label (85-PM3)', () => {
  it('reads at least 4.5:1 on its surface once the two opacities are multiplied', () => {
    const effective = Number(decl(rules, '.disc-idx-meta', 'opacity')) * Number(decl(rules, '.disc-idx-fresh', 'opacity'))
    expect(ratio(over(effective), BG)).toBeGreaterThanOrEqual(4.5)
  })

  it('the model reproduces the measurement (control: the old opacity read 3.72:1)', () => {
    expect(ratio(over(OLD_EFFECTIVE), BG)).toBeCloseTo(3.72, 1)
  })

  it('the rest of the strip keeps its look: the meta line stays at .7 and the venue label at .6', () => {
    expect(decl(rules, '.disc-idx-meta', 'opacity')).toBe('.7')
    expect(decl(rules, '.disc-idx-venues-label', 'opacity')).toBe('.6')
  })
})
