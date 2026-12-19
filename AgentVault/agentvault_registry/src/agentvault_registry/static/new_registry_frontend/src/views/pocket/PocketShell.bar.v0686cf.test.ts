/**
 * V0686 86-CF (lifecycle 156, "the last control on a Pocket page is one a thumb lands on"): a page scrolled to its end leaves the last control clear of the
 * fixed tab bar because the main area reserves more room under the page than the bar is tall. That is what makes the end of EVERY Pocket page clear, with
 * the note or without it (the note sits above the page, in the flow, and takes nothing from the room under it). The console proof of cut 9 read a control
 * 3 px under the bar on a page that was not at its end yet (its rows had arrived after the check scrolled), which is a different thing from this room;
 * this keeps the room itself from shrinking under the bar: the main area's reserve is at least the bar's height plus 8 px, the safe area on both sides.
 * The rules are read as text where nothing is laid out: lifecycle 156 measures the result on a sandbox. This is a control: it holds on 168dcc734 too.
 */
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { decl, px, styleRules } from '@/test/sfcStyle'

const rules = styleRules(fs.readFileSync(path.resolve(__dirname, 'PocketShell.vue'), 'utf8'))
/** `calc(5.2rem + env(safe-area-inset-bottom, 0px))` -> 83.2, the length before the safe-area term. */
const beforeSafeArea = (v: string | undefined): number => {
  const m = /^calc\(\s*(-?\d*\.?\d+(?:px|rem))\s*\+\s*env\(safe-area-inset-bottom/.exec(v ?? '')
  return m ? px(m[1]) : NaN
}

describe('the room the main area keeps under a Pocket page', () => {
  const reserve = beforeSafeArea(decl(rules, '.pk-main', 'padding-bottom'))
  const barPaddingTop = px((decl(rules, '.pk-bar', 'padding') ?? '').split(/\s+/)[0])
  const barPaddingBottom = beforeSafeArea(decl(rules, '.pk-bar', 'padding-bottom'))
  const barBorder = px((decl(rules, '.pk-bar', 'border-top') ?? '').split(/\s+/)[0])
  const tab = px(decl(rules, '.pk-tab-btn', 'min-height'))

  it('reads every length it needs', () => {
    for (const [name, v] of Object.entries({ reserve, barPaddingTop, barPaddingBottom, barBorder, tab })) expect(Number.isFinite(v), name).toBe(true)
  })

  it('is at least the bar\'s height and 8 px more (both carry the safe area)', () => {
    const bar = barBorder + barPaddingTop + tab + barPaddingBottom
    expect(bar).toBeCloseTo(66.6, 1)
    expect(reserve).toBeGreaterThanOrEqual(bar + 8)
  })

  it('both add the same safe-area inset at the bottom', () => {
    expect(decl(rules, '.pk-main', 'padding-bottom')).toContain('env(safe-area-inset-bottom')
    expect(decl(rules, '.pk-bar', 'padding-bottom')).toContain('env(safe-area-inset-bottom')
  })
})
