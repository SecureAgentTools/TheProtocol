/**
 * V0691 91-OL: whether a text folded to a few lines is cut, for its "show more". It is measured on what is drawn: a count of characters cannot know how
 * wide the box is (the directory's columns hold a third of what a wide box does), so a short text was cut with no way to read the rest of it.
 * The folded texts inside `box` carry `data-folds`.
 */
import { nextTick, onBeforeUnmount, ref, watch, type Ref } from 'vue'

export function useCutText(box: Ref<HTMLElement | null>, open: Ref<boolean>, texts: () => unknown) {
  const cut = ref(false)
  let watcher: ResizeObserver | null = null

  // while open nothing is folded, so there is nothing to measure: what the folded box said stays, and the button with it
  function measure() {
    if (open.value || !box.value) return
    cut.value = Array.from(box.value.querySelectorAll<HTMLElement>('[data-folds]')).some((p) => p.scrollHeight > p.clientHeight + 1)
  }

  watch(box, (el) => {
    watcher?.disconnect()
    watcher = null
    if (el && typeof ResizeObserver !== 'undefined') {
      watcher = new ResizeObserver(() => measure())     // the width changes, or a hidden tab is shown
      watcher.observe(el)
    }
    measure()
    document.fonts?.ready.then(measure)
  }, { flush: 'post' })

  // another text is folded again and measured again
  watch(texts, async () => {
    open.value = false
    await nextTick()
    measure()
  })

  onBeforeUnmount(() => watcher?.disconnect())
  return { cut }
}
