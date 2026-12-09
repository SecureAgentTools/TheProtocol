/**
 * V0681 80-HV: the rendered height of an element that sits behind a v-if (a hover box), kept current by a ResizeObserver.
 *
 * The topology views flip their hover box above the pointer near the bottom edge, and they decided by a fixed guess of its height (280 px
 * on the globe, 240 px on the galactic map and the multiverse). The hover card now says what the registry publishes and is taller (270 to
 * 340 px for real agents on the harness, 552 px for the tallest), so a guess let it run off the screen. `height` is `fallback` until the
 * element has been measured, follows it while it exists, and keeps the last value when it goes (the next hover starts from it). The
 * observer attaches when the element appears (a post-flush watch on the ref): attached in onMounted it would observe nothing behind a v-if.
 */
import { onBeforeUnmount, ref, watch, type Ref } from 'vue'

export function useMeasuredHeight(fallback: number): { el: Ref<HTMLElement | null>; height: Ref<number> } {
  const el = ref<HTMLElement | null>(null)
  const height = ref(fallback)
  let ro: ResizeObserver | null = null
  const read = (node: HTMLElement) => {
    const h = Math.ceil(node.getBoundingClientRect().height)
    if (h > 0) height.value = h
  }
  const stop = watch(el, (node) => {
    ro?.disconnect()
    ro = null
    if (!node) return
    read(node)
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => read(node))
      ro.observe(node)
    }
  }, { flush: 'post' })
  onBeforeUnmount(() => {
    stop()
    ro?.disconnect()
    ro = null
  })
  return { el, height }
}
