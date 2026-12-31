/** What claim-pending answered, told to the developer (V0691 90-SM): a payout that waits says why, and none paid is never
 *  called claimed. */
export interface ClaimAnswer {
  claimed?: number
  waiting?: { type: string; name?: string; reason: string; message: string }[]
}
interface Toasts {
  showSuccess: (title: string, message?: string) => void
  showWarning: (title: string, message?: string) => void
  showInfo: (title: string, message?: string) => void
}

export function tellClaim(d: ClaimAnswer, to: string, ui: Toasts, t: (key: string, fallback: string) => string) {
  if (d.claimed) ui.showSuccess('Achievements claimed', `${d.claimed} payout${d.claimed === 1 ? '' : 's'} → ${to}`)
  if (d.waiting?.length) {
    ui.showWarning(t('achievementClaim.waiting', 'Not paid yet'),
      d.waiting.map(w => `${w.name || w.type}: ${t(`achievementClaim.why.${w.reason}`, w.message)}`).join(' · '))
  }
  if (!d.claimed && !d.waiting?.length) ui.showInfo(t('achievementClaim.nothing', 'Nothing to claim'))
}
