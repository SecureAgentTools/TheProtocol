/** 90-GD: a payment whose answer never came. Whether it is paid is not known until a read of the order says it. */
import { computed, ref, watch } from 'vue'

/** No answer at all, or an answer that says only that something broke on the way (500, 502, 504): the act may or may not have happened.
 *  A refusal (4xx, a 503 the registry sends before it does anything) says that it did not. */
export function answerLost(e: any): boolean {
  const s = e?.response?.status
  if (s) return s === 500 || s === 502 || s === 504
  return !!(e?.request || e?.code || e?.isAxiosError)
}

export function useLostPayment(order: () => any) {
  const lostFor = ref('')
  // every new read of the order says how it stands; only "settling" leaves it open
  watch(() => order(), (o) => { if (lostFor.value && o && (String(o.id) !== lostFor.value || o.status !== 'settling')) lostFor.value = '' })
  return { lost: computed(() => !!lostFor.value && String(order()?.id || '') === lostFor.value), mark: () => { lostFor.value = String(order()?.id || '') } }
}
