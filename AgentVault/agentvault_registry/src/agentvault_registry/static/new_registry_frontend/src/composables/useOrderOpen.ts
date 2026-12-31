/** 90-GD: while an order stands open with its buttons, the tour's pill leaves them free on a phone (views/Tutorials/guided/GuidedTour.vue). */
import { computed, onBeforeUnmount, ref } from 'vue'

const open = ref(0)
export const orderIsOpen = computed(() => open.value > 0)

/** Call it in the setup of the component that shows an open order's acts. */
export function useOrderOpen() {
  open.value++
  onBeforeUnmount(() => { open.value-- })
}
