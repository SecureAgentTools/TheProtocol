// V0670 70-V4 (his seq 6444): the beta banner is sticky at the top and a few views draw a FIXED header of their own (the Oracle's). The banner's measured
// height is published as --nc-banner-h on the root so such a header sits BELOW it instead of over its text and its dismiss button. There is no literal
// height anywhere: the banner wraps onto more lines in a narrow window, so a ResizeObserver re-measures it; no banner (dismissed, or a page without one)
// removes the variable and a header's `var(--nc-banner-h, 0px)` is 0 again.
import { onBeforeUnmount, watch, type Ref } from 'vue'

export const BANNER_INSET_VAR = '--nc-banner-h'

export function publishBannerInset(el: HTMLElement | null, root: HTMLElement = document.documentElement): void {
  if (!el) root.style.removeProperty(BANNER_INSET_VAR)
  else root.style.setProperty(BANNER_INSET_VAR, `${Math.ceil(el.getBoundingClientRect().height)}px`)
}

export function useBannerInset(el: Ref<HTMLElement | null>): void {
  let ro: ResizeObserver | null = null
  const stop = watch(el, (node) => {
    ro?.disconnect()
    ro = null
    publishBannerInset(node)
    if (node && typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => publishBannerInset(node))
      ro.observe(node)
    }
  }, { immediate: true, flush: 'post' })
  onBeforeUnmount(() => { stop(); ro?.disconnect(); publishBannerInset(null) })
}
