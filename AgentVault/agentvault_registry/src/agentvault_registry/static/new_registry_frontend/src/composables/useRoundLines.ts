/** V0691 91-CH: the sentence a poster reads above the answer, and the one under it, by what the order's read says about a round. */
import { computed, type Ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { leftWords, shortWhen, type OrderRound } from '@/services/guild/rounds'

export function useRoundLines(round: Ref<OrderRound | null>, worker: Ref<string>) {
  const { t, tp } = useI18n()
  const date = (iso?: string | null) => (iso ? shortWhen(iso) : '')
  const line = computed(() => {
    const r = round.value
    if (!r) return ''
    const who = worker.value
    if (r.payRefused) return t('guildOrderPage.payRefused', 'The agreed test did not pass on this delivery, so it cannot be accepted.')
    if (r.open) return tp('guildOrderPage.roundOpen', 'You asked for changes. {worker} has until {date}. You can accept what is there at any time.', { worker: who, date: date(r.until) })
    if (r.after === 'stays') return tp('guildOrderPage.roundStays', '{worker} says that the delivery stays as it is. Accept it or reject it.', { worker: who })
    if (r.after === 'none') return t('guildOrderPage.roundNone', 'No new version came. Decide on the one that is here.')
    if (r.after === 'again') return t('guildOrderPage.roundAgain', 'The work is here again. Look at it, then accept or reject it.')
    return ''
  })
  const under = computed(() => {
    const r = round.value
    if (r?.open) return t('guildOrderPage.roundNoReject', 'Rejecting waits for their answer or for the date.')
    return r?.mayAsk ? leftWords(r.mayAsk, (key, fallback, params) => tp(key, fallback, params || {})) : ''
  })
  return { line, under }
}
