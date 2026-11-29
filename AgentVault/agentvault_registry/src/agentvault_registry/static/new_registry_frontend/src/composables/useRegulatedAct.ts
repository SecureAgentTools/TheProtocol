import { useI18n } from '@/composables/useI18n'
import { regulatedActWords } from '@/services/permissionLabel'

/** V0677 77-RW: a regulated act in words, and its API id on hover (services/permissionLabel.ts REGULATED_ACT_WORDS). */
export function useRegulatedAct() {
  const { t, tp } = useI18n()
  const actLabel = (id: string): string => {
    const w = regulatedActWords(id)
    return w ? t(w[0], w[1]) : id
  }
  const actTitle = (id: string): string | undefined =>
    regulatedActWords(id) ? tp('regulatedAct.apiName', '{id}: its name in the API', { id }) : undefined
  return { actLabel, actTitle }
}
