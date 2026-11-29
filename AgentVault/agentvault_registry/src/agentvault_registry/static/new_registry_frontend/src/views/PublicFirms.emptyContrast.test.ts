/**
 * V0670 70-C14: the Firms page's empty and read-failed notices stay readable. V0670's console proof (fes-20261121T233434Z-69cf, the phone's
 * Firms page) measured the empty notice at #5d6067 on #0e1019, 3.01:1 against WCAG AA's 4.5:1. The notice paints the theme's muted text
 * (--nc-text-muted, 4.6:1 on its own); the page's `.pfw-empty` wrapper dimmed it to 60 % opacity. This reads the wrapper's rule and the
 * theme's colour from their sources and blends them the way the browser does over the measured background.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const page = fs.readFileSync(path.resolve(__dirname, 'PublicFirms.vue'), 'utf8')
const theme = fs.readFileSync(path.resolve(__dirname, '../assets/styles/neural-command.css'), 'utf8')
const BACKGROUND = '#0e1019'   // the phone Firms page's background where the proof measured the notice

function rgb(hex: string): [number, number, number] {
  const h = hex.replace('#', '')
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number]
}
function luminance([r, g, b]: number[]): number {
  const c = [r, g, b].map((v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 })
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}
function contrast(a: number[], b: number[]): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p)
  return (x + 0.05) / (y + 0.05)
}
function wrapperOpacity(): number {
  const rule = page.match(/\.pfw-empty\s*\{([^}]*)\}/)
  expect(rule, 'the page still has its .pfw-empty wrapper').not.toBeNull()
  const op = rule![1].match(/opacity\s*:\s*([\d.]+)/)
  return op ? parseFloat(op[1]) : 1
}

describe('the Firms page notices', () => {
  it('the wrapper does not dim the notices', () => {
    expect(wrapperOpacity()).toBe(1)
  })

  it('the empty notice, as painted on the page, passes WCAG AA (4.5:1)', () => {
    const muted = theme.match(/--nc-text-muted\s*:\s*(#[0-9a-fA-F]{6})/)
    expect(muted, 'the theme defines its muted text colour').not.toBeNull()
    const a = wrapperOpacity()
    const fg = rgb(muted![1]); const bg = rgb(BACKGROUND)
    const painted = fg.map((v, i) => Math.round(v * a + bg[i] * (1 - a)))
    expect(contrast(painted, bg)).toBeGreaterThanOrEqual(4.5)
  })

  it('reproduces the measurement it guards: the old 0.6 dimming gives 3.0:1', () => {
    const fg = rgb('#8f9399'); const bg = rgb(BACKGROUND)
    const dimmed = fg.map((v, i) => Math.round(v * 0.6 + bg[i] * 0.4))
    expect(contrast(dimmed, bg)).toBeLessThan(3.1)
    expect(contrast(fg, bg)).toBeGreaterThanOrEqual(4.5)
  })
})
