import { ref } from 'vue'

/**
 * 84-PS B11 (the thread): in Pocket the notice stack sits at the bottom, above the tab bar. A thread has a composer
 * between the two, and a note over a composer hides what a person is typing. The thread publishes here how far its
 * composer's top lies above the bottom of the screen; the stack keeps clear of that. 0 means nothing to keep clear of.
 */
export const noticeFloor = ref(0)

export function setNoticeFloor(px: number): void {
  noticeFloor.value = Number.isFinite(px) && px > 0 ? Math.round(px) : 0
}

/**
 * 90-GD: a sheet covers the lower part of the screen, and a note at the bottom would lie over its fields (the bid's, among
 * them). While one is open, Pocket's notes go to the top, over the dimmed page.
 */
export const sheetOpen = ref(false)

export function setSheetOpen(open: boolean): void {
  sheetOpen.value = !!open
}

/**
 * The distance from the bottom of the screen to the top of an element that sits at the bottom of it: the composer, with
 * whatever lies under it (the tab bar, the keyboard's lift). An element with no box (hidden, not laid out) keeps nothing clear.
 */
export function floorOfBox(top: number, height: number, viewportHeight: number): number {
  if (!(height > 0) || !(viewportHeight > 0) || !Number.isFinite(top)) return 0
  return Math.max(0, viewportHeight - top)
}
