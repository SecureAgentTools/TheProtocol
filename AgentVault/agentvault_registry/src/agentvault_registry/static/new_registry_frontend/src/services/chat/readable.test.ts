/** V0689 89-OC: a registry's own accent is used for words only where it reads. */
import { describe, it, expect } from 'vitest'
import { backgroundOf, readsOn } from './readable'

describe('words in the accent', () => {
  it('reads where the contrast is 4.5 or better, and not below it', () => {
    expect(readsOn('#00d2d2', '#0b0f14')).toBe(true)
    expect(readsOn('#4b0082', '#0b0f14')).toBe(false)
    expect(readsOn('#00d2d2', 'rgb(255, 255, 255)')).toBe(false)
    expect(readsOn(' #00d2d2 ', 'rgba(11, 15, 20, 0.9)')).toBe(true)
    expect(readsOn('var(--x)', '#000000')).toBe(true)     // unread: drawn as without the check
    expect(readsOn('#00d2d2', '')).toBe(true)
  })

  it('finds the first painted background behind an element', () => {
    const outer = document.createElement('div')
    outer.style.backgroundColor = 'rgb(1, 2, 3)'
    const inner = document.createElement('div')
    outer.appendChild(inner)
    document.body.appendChild(outer)
    expect(backgroundOf(inner)).toBe('rgb(1, 2, 3)')
    outer.remove()
    expect(backgroundOf(null)).toBe('')
  })
})
