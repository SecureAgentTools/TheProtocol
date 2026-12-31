/**
 * The words for a payment a service collects (V0691 91-PC/91-PD): why a payer refused it or why it ended, and the state it is in.
 * One place for every page that shows them.
 */
import { useI18n } from '@/composables/useI18n'

export function useCollectWords() {
  const { t } = useI18n()

  function reason(code: string | null | undefined): string {
    const words: Record<string, string> = {
      refused_no_answer: t('collect.reason.noAnswer', 'No answer arrived'),
      refused_other_answer: t('collect.reason.otherAnswer', 'Another answer arrived than the service says it sent'),
      refused_not_as_agreed: t('collect.reason.notAsAgreed', 'Not as agreed'),
      not_paid: t('collect.reason.notPaid', 'It could not be paid for three days'),
    }
    return code ? words[code] || code : '—'
  }

  function state(code: string): string {
    const words: Record<string, string> = {
      claimed: t('collect.state.claimed', 'being collected'),
      refused: t('collect.state.refused', 'refused'),
      unpaid: t('collect.state.unpaid', 'not paid'),
      paid: t('collect.state.paid', 'paid'),
    }
    return words[code] || code
  }

  return { reason, state }
}
