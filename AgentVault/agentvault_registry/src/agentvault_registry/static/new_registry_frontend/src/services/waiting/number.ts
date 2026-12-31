/**
 * 91-IN: what the rest of the console needs of the waiting list without depending on its store: the number, for a place that
 * only points at the list, and the word that the person just decided something, so that the list is read again. The store
 * (stores/waiting) writes the number and listens for the word; this module pulls nothing in.
 */
import { ref } from 'vue'

export const waitingNumber = ref<number | null>(null)
export const waitingActs = ref(0)
export function noteWaitingAct(): void { waitingActs.value++ }
