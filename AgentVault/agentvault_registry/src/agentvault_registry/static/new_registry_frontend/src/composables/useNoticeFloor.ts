import { onBeforeUnmount, ref, watch } from 'vue'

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

const openSheets = new Set<symbol>()

/**
 * V0691: a component with a sheet says when it is open; the notes are at the top while any sheet is. An error note stays until it is
 * closed, so at the bottom it would keep lying over the sheet's buttons. Call it after the refs that `isOpen` reads.
 */
export function useSheetNotice(isOpen: () => unknown): void {
  const me = Symbol('sheet')
  const hold = (open: boolean) => {
    if (openSheets.has(me) === open) return
    if (open) openSheets.add(me)
    else openSheets.delete(me)
    setSheetOpen(openSheets.size > 0)
  }
  watch(() => !!isOpen(), hold, { immediate: true })
  onBeforeUnmount(() => hold(false))
}

/**
 * The distance from the bottom of the screen to the top of an element that sits at the bottom of it: the composer, with
 * whatever lies under it (the tab bar, the keyboard's lift). An element with no box (hidden, not laid out) keeps nothing clear.
 */
export function floorOfBox(top: number, height: number, viewportHeight: number): number {
  if (!(height > 0) || !(viewportHeight > 0) || !Number.isFinite(top)) return 0
  return Math.max(0, viewportHeight - top)
}
