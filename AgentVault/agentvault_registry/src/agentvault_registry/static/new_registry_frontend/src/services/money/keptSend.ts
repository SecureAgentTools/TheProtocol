/**
 * 92-UK: one press of a button that moves units. The request keeps its Idempotency-Key until the registry has answered it, so the
 * press after a lost answer asks again with the same key and nothing is paid twice (services/money/sendOutcome.ts).
 */
import { newIdempotencyKey } from '@/services/api/idempotencyKey'
import { SendKey, answeredAgain, failedSendOutcome, onSendKeysForgotten, unknownOutcomeText } from './sendOutcome'
import { useUIStore } from '@/stores/ui'
import { useI18n } from '@/composables/useI18n'

/** request -> its key, for as long as the registry has not answered it */
const open = new Map<string, SendKey>()
onSendKeysForgotten(() => open.clear())

/** `form` names the button, `intent` the request: everything that makes it this request and no other. Throws what `send` threw;
 *  where that was no answer, the error is marked (keptFailureText reads the mark). An answer that `settled` calls unfinished (a move
 *  not confirmed) keeps the key too, so the next press asks about the same act. */
export async function keptSend<T>(form: string, intent: string, send: (key: string) => Promise<T>,
  settled: (answer: T) => boolean = () => true): Promise<T> {
  const slot = `${form}|${intent}`
  let kept = open.get(slot)
  if (!kept) open.set(slot, (kept = new SendKey(newIdempotencyKey, slot)))
  const key = kept.for(intent)
  // a press still on its way at a sign-out leaves the next person's entry under the same name alone
  const done = () => { if (open.get(slot) === kept) open.delete(slot) }
  try {
    const answer = await send(key)
    if (settled(answer)) {
      kept.answered()
      done()
      if (answeredAgain(answer)) sayRepeat()
    } else kept.failed('unknown')
    return answer
  } catch (e) {
    const outcome = kept.failed(failedSendOutcome(e))
    if (outcome === 'refused') done()
    else if (outcome === 'unknown' && e && typeof e === 'object') (e as { notKnown?: boolean }).notKnown = true
    throw e
  }
}

/** A repeat is shown as a repeat: the door says its own "done", and this says that it was the first press's. */
function sayRepeat(): void {
  const { t } = useI18n()
  const said = t('bridge.qa.sentFromFirst', 'your first press had already gone through')
  useUIStore().showInfo(said.charAt(0).toUpperCase() + said.slice(1))
}

/** The sentence for a failure that was no answer (the registry's own beside it); null for every other failure. */
export function keptFailureText(e: unknown, t: (key: string, fallback: string) => string): string | null {
  if (!(e as { notKnown?: boolean } | null)?.notKnown) return null
  return unknownOutcomeText(t('keptKey.unknown', 'Not known yet. Do not do it again another way. Pressing the button again asks once more with the same request, which never pays twice.'), e)
}
