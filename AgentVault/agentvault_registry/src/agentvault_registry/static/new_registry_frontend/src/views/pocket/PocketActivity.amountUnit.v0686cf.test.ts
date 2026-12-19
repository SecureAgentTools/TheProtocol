/**
 * V0686 86-CF: the currency label beside an amount in Pocket's Activity list ("+12 SBXB", "-3 SBXB") is read at the contrast the console's
 * a11y sweep holds a page to (WCAG AA, 4.5:1 for text this size). The label is a <small> inside `.pv-amt` and is dimmed with an opacity, so the
 * colour a visitor sees is the amount's colour mixed into the row's background by that opacity (times the amount's own, for a neutral row).
 * At opacity 0.6 the green label (`+`, #34d399) read 4.38:1 on the sandbox (axe's `color-contrast`, a11y-member-pocket-pay, desktop) and the
 * red one (`-`, #ff8a8a) computes lower still; it showed only while the member's list held a row with an amount and a unit.
 *
 * The page's background is read from the rules (the shell's colour, the row's translucent white over it), so a change of either moves this test
 * too. The rules are read as text where nothing is laid out; the member route sweep measures the page itself on a sandbox.
 * RED on d1777f089 for the green and the red label; the neutral label and the full-strength amounts are controls that hold there too.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { decl, styleRules } from '@/test/sfcStyle'

type RGB = [number, number, number]
const activity = styleRules(fs.readFileSync(path.resolve(__dirname, 'PocketActivity.vue'), 'utf8'))
const shell = styleRules(fs.readFileSync(path.resolve(__dirname, 'PocketShell.vue'), 'utf8'))

function hex(v: string | undefined): RGB {
  const m = /^#([0-9a-f]{6})$/i.exec((v ?? '').trim())
  if (!m) return [NaN, NaN, NaN]
  return [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) as RGB
}
/** `rgba(255,255,255,0.03)` -> the colour and its alpha. */
function rgba(v: string | undefined): { c: RGB; a: number } {
  const m = /^rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)$/.exec((v ?? '').trim())
  return m ? { c: [Number(m[1]), Number(m[2]), Number(m[3])], a: Number(m[4]) } : { c: [NaN, NaN, NaN], a: NaN }
}
const mix = (fg: RGB, bg: RGB, a: number): RGB => fg.map((f, i) => a * f + (1 - a) * bg[i]) as RGB
const lin = (c: number): number => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
const lum = ([r, g, b]: RGB): number => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
function ratio(a: RGB, b: RGB): number {
  const [hi, lo] = [Math.max(lum(a), lum(b)), Math.min(lum(a), lum(b))]
  return (hi + 0.05) / (lo + 0.05)
}

// the page's background behind a row: the shell's colour, then the row's translucent white over it
const shellBg = hex(decl(shell, '.pk-shell', 'background'))
const rowBg = rgba(decl(activity, '.pv-row', 'background'))
const bg = mix(rowBg.c, shellBg, rowBg.a)
const shellText = hex(decl(shell, '.pk-shell', 'color'))
const smallOpacity = Number(decl(activity, '.pv-amt small', 'opacity'))

/** the contrast of a unit label for one kind of row: the amount's colour (the shell's text for a neutral one) at the label's opacity
 *  times the amount's own, over the page's background */
function unitContrast(kind: 'in' | 'out' | 'neutral'): number {
  const colour = kind === 'neutral' ? shellText : hex(decl(activity, `.pv-amt.${kind}`, 'color'))
  const own = kind === 'neutral' ? Number(decl(activity, '.pv-amt.neutral', 'opacity')) : 1
  return ratio(mix(colour, bg, own * smallOpacity), bg)
}
function amountContrast(kind: 'in' | 'out' | 'neutral'): number {
  const colour = kind === 'neutral' ? shellText : hex(decl(activity, `.pv-amt.${kind}`, 'color'))
  const own = kind === 'neutral' ? Number(decl(activity, '.pv-amt.neutral', 'opacity')) : 1
  return ratio(mix(colour, bg, own), bg)
}

describe('the unit label beside an amount in Pocket\'s Activity list', () => {
  it('reads every colour and opacity it needs, and the background it computes is the one axe measured (#0d0f13)', () => {
    for (const v of [...shellBg, ...rowBg.c, rowBg.a, ...shellText, smallOpacity, ...hex(decl(activity, '.pv-amt.in', 'color')),
      ...hex(decl(activity, '.pv-amt.out', 'color')), Number(decl(activity, '.pv-amt.neutral', 'opacity'))]) expect(Number.isFinite(v)).toBe(true)
    expect(bg.map(Math.round)).toEqual(hex('#0d0f13'))
  })

  it('green (+): at least 4.5:1 on the row', () => {
    expect(unitContrast('in')).toBeGreaterThanOrEqual(4.5)
  })

  it('red (-): at least 4.5:1 on the row', () => {
    expect(unitContrast('out')).toBeGreaterThanOrEqual(4.5)
  })

  it('neutral (a transfer, a lock): at least 4.5:1 on the row (a control: it held before)', () => {
    expect(unitContrast('neutral')).toBeGreaterThanOrEqual(4.5)
  })

  it('the amounts themselves, at full strength, are at least 4.5:1 too (a control)', () => {
    for (const kind of ['in', 'out', 'neutral'] as const) expect(amountContrast(kind), kind).toBeGreaterThanOrEqual(4.5)
  })

  it('the label stays the quieter of the two: it is still dimmed against its amount', () => {
    expect(smallOpacity).toBeLessThan(1)
    expect(unitContrast('in')).toBeLessThan(amountContrast('in'))
  })
})
