import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F5 guild 9 (gwo_3abe8d3868ab42cb8dac77a9): at 1440 the work desk's pane ran past the screen's right edge ("Works Iris's Helper (demo)
 * / Sandbox Gallery" and the timeline). The pane is a grid in a 340 px column, and its state line ("Delivered Guild order · in 12 days") would
 * not wrap: one line wider than the pane set the pane's own column wider than the pane, and every section, the parties included, was laid out in
 * it. The pane's column now never grows past the pane, its state line wraps, and a party's words wrap inside their column. Read from the style
 * blocks (jsdom has no layout); the measurement on the real CSS is in the hand-in. RED before.
 */
const rule = (file: string, sel: string) => {
  const src = fs.readFileSync(path.resolve(__dirname, file), 'utf8')
  return src.match(new RegExp(`\\n${sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} \\{([^}]*)\\}`))?.[1] || ''
}

describe('the work desk\'s pane', () => {
  it('never lets its content widen its own column past the pane', () => {
    expect(rule('GuildDesk.vue', '.wd-pane')).toMatch(/grid-template-columns:\s*minmax\(0, 1fr\)/)
  })
  it('wraps its state line', () => {
    expect(rule('GuildDesk.vue', '.wd-pane .wd-state')).toMatch(/white-space:\s*normal/)
  })
  it('wraps a party\'s words inside their column', () => {
    expect(rule('../components/workDesk/WorkDetail.vue', '.wdp-facts')).toMatch(/grid-template-columns:\s*max-content minmax\(0, 1fr\)/)
    expect(rule('../components/workDesk/WorkDetail.vue', '.wdp-facts dd')).toMatch(/overflow-wrap:\s*anywhere/)
  })
})
