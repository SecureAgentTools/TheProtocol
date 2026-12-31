/**
 * 91-CO: one line's actions as a list (the sheet under a finger shows them as rows), and the long press that opens it.
 */

export interface LineAction {
  key: string
  label: string
  icon: string
  /** a few words under the label, where two actions are easy to take for each other */
  says?: string
  bad?: boolean
  /** set apart from the row above it */
  apart?: boolean
}

export const LONG_PRESS_MS = 500
const SLOP = 10

/**
 * A finger held still on a line for half a second. It gives way to everything else: a scroll (the finger moves), a press on
 * a link or a button, and a text selection that has started.
 */
export function longPress<T>(open: (of: T) => void, selected: () => string = () => window.getSelection?.()?.toString() ?? '') {
  let timer: ReturnType<typeof setTimeout> | null = null
  let x = 0
  let y = 0
  const end = () => { if (timer) clearTimeout(timer); timer = null }
  return {
    start(e: PointerEvent, of: T) {
      end()
      if (e.pointerType !== 'touch' || (e.target as HTMLElement | null)?.closest?.('a, button, input, textarea, select, audio, video')) return
      x = e.clientX
      y = e.clientY
      timer = setTimeout(() => { timer = null; if (!selected()) open(of) }, LONG_PRESS_MS)
    },
    move(e: PointerEvent) { if (timer && Math.hypot(e.clientX - x, e.clientY - y) > SLOP) end() },
    end,
  }
}
