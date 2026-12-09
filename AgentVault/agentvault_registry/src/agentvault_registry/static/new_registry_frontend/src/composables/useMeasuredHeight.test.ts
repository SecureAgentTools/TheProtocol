/**
 * V0681 80-HV: a hover box's real height, for the placement that flips it above the pointer near the bottom edge. The three topology
 * views placed their box by a fixed guess (280 px on the globe, 240 px on the map and the multiverse); the hover card now says what is
 * published and is taller (measured on the harness: 270 to 340 px for real agents, 552 px for the tallest), so the guess let it run off
 * the screen. The element sits behind a v-if, so the observer attaches when the element exists (the PART 1 rule for ResizeObserver).
 * RED before: the composable did not exist.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { useMeasuredHeight } from './useMeasuredHeight'

class FakeObserver {
  static all: FakeObserver[] = []
  observed: Element[] = []
  constructor(public cb: () => void) { FakeObserver.all.push(this) }
  observe(el: Element) { this.observed.push(el) }
  disconnect() { this.observed = [] }
}

afterEach(() => { FakeObserver.all = []; vi.unstubAllGlobals() })

function host(height: { v: number }) {
  return defineComponent({
    setup() {
      const shown = ref(false)
      const { el, height: measured } = useMeasuredHeight(280)
      return { shown, el, measured, height }
    },
    render() {
      return this.shown
        ? h('div', { ref: 'el', 'data-box': '1', onVnodeMounted: (vn: any) => { vn.el.getBoundingClientRect = () => ({ height: height.v }) } })
        : h('span')
    },
  })
}

describe('useMeasuredHeight (80-HV)', () => {
  it('answers the fallback until the box exists, then its height, and follows it as it grows', async () => {
    vi.stubGlobal('ResizeObserver', FakeObserver)
    const size = { v: 312 }
    const w = mount(host(size))
    expect((w.vm as any).measured).toBe(280)
    ;(w.vm as any).shown = true
    await nextTick(); await nextTick()
    expect((w.vm as any).measured).toBe(312)
    expect(FakeObserver.all[FakeObserver.all.length - 1].observed.length).toBe(1)
    size.v = 552
    FakeObserver.all[FakeObserver.all.length - 1].cb()
    expect((w.vm as any).measured).toBe(552)
  })
  it('keeps the last height when the box goes, and stops observing it', async () => {
    vi.stubGlobal('ResizeObserver', FakeObserver)
    const w = mount(host({ v: 330 }))
    ;(w.vm as any).shown = true
    await nextTick(); await nextTick()
    ;(w.vm as any).shown = false
    await nextTick(); await nextTick()
    expect((w.vm as any).measured).toBe(330)
    expect(FakeObserver.all.every((o) => o.observed.length === 0)).toBe(true)
  })
})
