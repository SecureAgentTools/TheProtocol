/**
 * V0691 91-CP: a dispute the two sides ended without a ruling (DESIGN_91CH section 6). The registry closes its record as DISMISSED,
 * because older readers know three words, with no ruler and `outcome.money.kind` saying what they did. Nobody dismissed anything, so a
 * page names that instead, and offers no correction of a ruling there. The kinds are services/dispute_rules.ENDED_BY_SIDES. Pure.
 */
import type { Dispute } from '@/services/api/disputes'

type Say = (key: string, fallback: string) => string

export interface SidesEnded { word: string; note: string }

export function sidesEnded(d: Pick<Dispute, 'ruled_by' | 'outcome'> | null | undefined, t: Say): SidesEnded | null {
  if (!d || d.ruled_by != null) return null
  const settled = (word: string) => ({ word, note: t('disputesView.ended.between', 'The two sides settled it between themselves. No ruling was made.') })
  switch (d.outcome?.money?.kind) {
    case 'let_go': return settled(t('disputesView.ended.letGo', 'Let go'))
    case 'pay_after_all': return settled(t('disputesView.ended.paidAfterAll', 'Paid after all'))
    case 'given_back': return settled(t('disputesView.ended.givenBack', 'Work given back'))
    case 'signed_split': return settled(t('disputesView.ended.bothSides', 'Ended by both sides'))
    // the work left its dispute before the record was filed, by a way the record does not name
    case 'left': return { word: t('disputesView.ended.noRuling', 'Ended without a ruling'), note: t('disputesView.ended.none', 'No ruling was made.') }
    default: return null
  }
}
