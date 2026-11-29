// V0670 70-V4 (his seq 6444): the beta banner's height is published as --nc-banner-h so a fixed header can sit BELOW it (the Oracle header sat over the banner and its dismiss).
import { describe, it, expect, vi, afterEach } from 'vitest'
import { nextTick, ref } from 'vue'
import { BANNER_INSET_VAR, publishBannerInset, useBannerInset } from './useBannerInset'

function box(h: number): HTMLElement {
  const el = document.createElement('div')
  el.getBoundingClientRect = () => ({ height: h, width: 0, x: 0, y: 0, top: 0, left: 0, right: 0, bottom: h, toJSON() {} }) as DOMRect
  return el
}

afterEach(() => { document.documentElement.style.removeProperty(BANNER_INSET_VAR); vi.unstubAllGlobals() })

describe('publishBannerInset', () => {
  it('writes the measured height, rounded up, and removes the variable when the banner is gone', () => {
    publishBannerInset(box(60.4))
    expect(document.documentElement.style.getPropertyValue(BANNER_INSET_VAR)).toBe('61px')
    publishBannerInset(null)
    expect(document.documentElement.style.getPropertyValue(BANNER_INSET_VAR)).toBe('')
  })
})

describe('useBannerInset', () => {
  it('follows the banner element: published while shown, removed on dismiss, re-measured when its height changes', async () => {
    let resize: (() => void) | null = null
    vi.stubGlobal('ResizeObserver', class { constructor(cb: () => void) { resize = cb } observe() {} disconnect() {} })
    const el = ref<HTMLElement | null>(null)
    const { scope } = (await import('vue')).effectScope().run(() => ({ scope: useBannerInset(el) }))!
    void scope
    el.value = box(61)
    await nextTick(); await nextTick()
    expect(document.documentElement.style.getPropertyValue(BANNER_INSET_VAR)).toBe('61px')
    ;(el.value as HTMLElement).getBoundingClientRect = () => ({ height: 45 }) as DOMRect      // a narrower window wraps the text onto fewer lines
    resize!()
    expect(document.documentElement.style.getPropertyValue(BANNER_INSET_VAR)).toBe('45px')
    el.value = null                                                                           // the person pressed the banner's dismiss
    await nextTick(); await nextTick()
    expect(document.documentElement.style.getPropertyValue(BANNER_INSET_VAR)).toBe('')
  })
})
