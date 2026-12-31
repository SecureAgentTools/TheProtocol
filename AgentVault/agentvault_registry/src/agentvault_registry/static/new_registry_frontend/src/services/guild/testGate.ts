/**
 * 90-GD: what the agreed test's gate would say to an accept now, and what its refusal says in words. Pure. Mirrors
 * services/acceptance.settlement_gate: with the switch on, a delivery that failed (or a ci test with no control) is refused, and so is one
 * whose verdict is still awaited inside its time where the registry does not compute it itself; in shadow or off nothing is refused.
 */
import { fmtDateTime } from '@/services/cockpit/num'
import { fromRead, type AcceptanceRead } from '@/services/guild/acceptanceView'

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, any>) => string

/** kinds that gate only where their own switch is on (services/acceptance.SWITCHED_KINDS); the public config names the open kinds */
const SWITCHED = ['tolerance']

/** '' where an accept goes through; else the sentence that stands in the button's place. `kinds`: guild_acceptance_kinds, when read. */
export function testGate(read: AcceptanceRead | null | undefined, order: any, kinds: string[] | null | undefined, worker: string,
  t: T, tp: TP, now: number = Date.now()): string {
  const s = fromRead(read)
  // a witnessed test is a tally of k of n: one witness's word says nothing here, the registry's own refusal does
  if (!s || s.shadow || s.kind === 'witnessed' || String(order?.status) !== 'submitted') return ''
  if (SWITCHED.includes(s.kind) && Array.isArray(kinds) && !kinds.includes(s.kind)) return ''
  const until = order?.hand_in_again?.until
  const again = until ? fmtDateTime(until) : ''
  if (s.state === 'failed') {
    return again
      ? tp('guildGate.failedAgain', 'It failed its agreed test, so it cannot be accepted. {name} can hand in again until {date}.', { name: worker, date: again })
      : t('guildGate.failed', 'It failed its agreed test, so it cannot be accepted. You can reject it into a dispute.')
  }
  if (s.state === 'no_control') {
    return again
      ? tp('guildGate.noControlAgain', 'Its test passes without the change too, so it cannot be accepted on it. {name} can hand in again until {date}.', { name: worker, date: again })
      : t('guildGate.noControl', 'Its test passes without the change too, so it cannot be accepted on it. You can reject it into a dispute.')
  }
  if (s.state === 'waiting' && s.checker !== 'registry' && s.hours && order?.submitted_at) {
    const due = Date.parse(String(order.submitted_at)) + s.hours * 3600_000
    if (Number.isFinite(due) && now < due) {
      return tp('guildGate.waiting', 'Its agreed test has no verdict yet, so it cannot be accepted until there is one (due by {date}).', { date: fmtDateTime(due) })
    }
  }
  return ''
}

/** '' for a refusal that is not the test's gate; else what it means, never its code. */
export function gateRefusal(e: any, t: T): string {
  const said = String(e?.response?.data?.detail ?? '')
  if (said.startsWith('acceptance_verdict_failed')) return t('guildGate.refusedFailed', 'Nothing was paid: this delivery failed its agreed test.')
  if (said.startsWith('acceptance_verdict_required')) return t('guildGate.refusedWaiting', 'Nothing was paid: the agreed test has no verdict yet.')
  if (said.startsWith('acceptance_delivery_not_canonical')) {
    return t('guildGate.refusedForm', 'Nothing was paid: the delivery is not in a form its test can check. The worker has to hand it in again.')
  }
  if (said.startsWith('acceptance_unavailable')) return t('guildGate.refusedUnread', 'Nothing was paid: the agreed test could not be read just now. Try again.')
  return ''
}
