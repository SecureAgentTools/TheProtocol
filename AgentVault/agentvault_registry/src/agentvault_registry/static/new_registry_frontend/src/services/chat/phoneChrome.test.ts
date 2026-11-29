/**
 * V0669 T11 (order gwo_cf09a413, findings 6 and 7 of V2's walk): at 393 px the room's chrome (title, hosting line, banners, the member row, the composer's
 * formatting toolbar) took more than half of an 852 px screen and the message pane clipped its first line under the header. The rules that fold it on a phone.
 */
import { describe, expect, it } from 'vitest'
import { NARROW_PANE_PX } from './sidePanel'
import { chromeFolded, toolsDefaultOpen, paneShare, PHONE_PANE_SHARE_MIN } from './phoneChrome'

describe('chromeFolded: the hosting line and the banners fold into one line on a phone', () => {
  it('a phone-wide pane folds, a wide one does not', () => {
    expect(chromeFolded(393)).toBe(true)
    expect(chromeFolded(NARROW_PANE_PX - 1)).toBe(true)
    expect(chromeFolded(1440)).toBe(false)
    expect(chromeFolded(NARROW_PANE_PX)).toBe(false)
  })
  it('a pane not measured yet (0) does not fold: the first paint is the wide one, never a flash of hidden law', () => {
    expect(chromeFolded(0)).toBe(false)
  })
})

describe('toolsDefaultOpen: the formatting toolbar opens by default on a wide desk only', () => {
  it('RED before: the desk surface opened it by default at any width, 393 px included', () => {
    expect(toolsDefaultOpen({ surface: 'desk', paneWidth: 393, stored: null })).toBe(false)
    expect(toolsDefaultOpen({ surface: 'desk', paneWidth: 1100, stored: null })).toBe(true)
    expect(toolsDefaultOpen({ surface: 'pocket', paneWidth: 1100, stored: null })).toBe(false)
  })
  it('a choice the person made is kept at any width', () => {
    expect(toolsDefaultOpen({ surface: 'desk', paneWidth: 393, stored: '1' })).toBe(true)
    expect(toolsDefaultOpen({ surface: 'desk', paneWidth: 1100, stored: '0' })).toBe(false)
  })
})

describe('paneShare: the share of the screen the message pane keeps', () => {
  it('is the pane height over the screen height, clamped to 0..1', () => {
    expect(paneShare(426, 852)).toBeCloseTo(0.5, 2)
    expect(paneShare(0, 852)).toBe(0)
    expect(paneShare(900, 852)).toBe(1)
    expect(paneShare(300, 0)).toBe(0)
  })
  it('the budget a phone must keep is more than half, which V0668 missed (about 330 of 852 = 39%)', () => {
    expect(PHONE_PANE_SHARE_MIN).toBeGreaterThan(0.5)
    expect(paneShare(330, 852)).toBeLessThan(PHONE_PANE_SHARE_MIN)
  })
})
