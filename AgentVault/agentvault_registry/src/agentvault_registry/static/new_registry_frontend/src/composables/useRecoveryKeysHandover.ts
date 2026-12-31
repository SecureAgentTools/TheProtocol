/**
 * New recovery keys are shown once, on top of whatever page is there, until the person says they saved them (V0691 90-KY).
 *
 * Module state, not a store: a password change ends the session, which resets the stores, and the keys must outlive that.
 * The caller shows them FIRST and ends the session right after, with nothing waited for in between: the box is up whatever the
 * ending has still to load, and its first line drops the token, so nothing still polling meets the server with a dead one and
 * throws the page away while the keys are read.
 */
import { shallowRef } from 'vue'

export interface Handover { keys: string[]; email: string }

export const handover = shallowRef<Handover | null>(null)
let done: (() => void) | null = null

/** Resolves when the person has said they saved the keys; at once when there are none to show. */
export function showRecoveryKeys(keys: string[] | undefined | null, email: string): Promise<void> {
  if (!keys?.length) return Promise.resolve()
  handover.value = { keys: [...keys], email }
  return new Promise<void>((resolve) => { done = resolve })
}

export function recoveryKeysSaved(): void {
  handover.value = null
  done?.()
  done = null
}
