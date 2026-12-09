/**
 * V0681 80-F2 discovery 7 (gwo_04aab06be9d3a1446055510f): the Discover tour's chips step lit a strip the height of the whole page. Its anchor is
 * 'dsc-chips,dsc-filters,dsc-hero', and findAnchor tried only the FIRST element of each name: when that one was not shown, the step fell to the
 * next name although a chips row was on screen further down. It now takes the first element of a name that is shown, and moves to the next
 * name only when none is. jsdom has no layout, so each element is given the box a browser measures. RED before: the filters won.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/', fullPath: '/', query: {} } } },
}))

import { findAnchor } from './tourStore'

function el(tour: string, box: { w: number; h: number } | null): HTMLElement {
  const d = document.createElement('div')
  d.setAttribute('data-tour', tour)
  Object.defineProperty(d, 'offsetParent', { configurable: true, get: () => (box ? document.body : null) })
  d.getBoundingClientRect = () => ({ x: 0, y: 0, top: 0, left: 0, right: box?.w ?? 0, bottom: box?.h ?? 0, width: box?.w ?? 0, height: box?.h ?? 0, toJSON: () => ({}) }) as DOMRect
  document.body.appendChild(d)
  return d
}

afterEach(() => { document.body.innerHTML = '' })

describe('findAnchor over a chain of names', () => {
  it('takes the first SHOWN element of a name, not only its first element', () => {
    el('dsc-chips', null)                       // a card's chips row that is not shown, first in the page
    const shown = el('dsc-chips', { w: 329, h: 18 })
    el('dsc-filters', { w: 256, h: 3323 })
    expect(findAnchor('dsc-chips,dsc-filters,dsc-hero')).toBe(shown)
  })

  it('moves to the next name only when no element of the first is shown (control)', () => {
    el('dsc-chips', null)
    const filters = el('dsc-filters', { w: 256, h: 300 })
    expect(findAnchor('dsc-chips,dsc-filters')).toBe(filters)
  })

  it('answers null when nothing of any name is shown', () => {
    el('dsc-chips', null)
    expect(findAnchor('dsc-chips,dsc-filters')).toBeNull()
  })
})
