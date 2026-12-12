/**
 * V0683 83-DW: a new device's registration with the registry, and the step it may take first. One loop for
 * every surface that enrols a key (Pocket's lock, composables/usePocketLock, and the desk's own key,
 * components/cockpit/DecisionQueue), so both read the registry's answers the same way.
 */
import { parseStepUp } from '@/services/membership/membership'

const CODE_TRIES = 3
/** V0684 84-DA: how long before its ask lapses (by this device's clock) the waiting device sends once more, so an
 *  approval given in the ask's last seconds is still taken (the registry spends an approval only while its ask lives).
 *  It times that one send and ends nothing: the registry says when the ask is over. */
const LAPSE_MARGIN_MS = 2000

/** V0684 84-DA: the registry's answer to a send whose ask lapsed (410): the press is over, and nobody was asked again.
 *  The registry decides it, on its own clock: this device keeps waiting for as long as the registry says the ask waits. */
function askLapsed(e: any): boolean {
  return e?.response?.status === 410
}

/** V0684 84-DA: when this device can ask the account's enrolled devices again, after the registry's hourly limit on
 *  new-device asks refused it (429, `Retry-After` in seconds: the moment the oldest ask it counted leaves the hour).
 *  Null for any other answer, or a 429 that names no time. */
export function askAgainAt(e: any, now: number = Date.now()): Date | null {
  if (e?.response?.status !== 429) return null
  const headers = e?.response?.headers
  const raw = !headers ? null
    : typeof headers.get === 'function' ? headers.get('retry-after') : (headers['retry-after'] ?? headers['Retry-After'])
  const seconds = Number(raw)
  if (raw == null || raw === '' || !Number.isFinite(seconds) || seconds <= 0) return null
  return new Date(now + Math.ceil(seconds) * 1000)
}

/** V0684 84-DA: `askAgainAt`'s moment as it is shown, to the minute: the minute after it unless it falls on one. Shown
 *  rounded down it could be up to 59 seconds early, and a retry at the minute shown refused again. */
export function shownMinute(at: Date): Date {
  return new Date(Math.ceil(at.getTime() / 60_000) * 60_000)
}

/**
 * D6-850: register a new credential with the registry. Two answers ask for more than the credential:
 * - once the account holds an enrolled device, 428 step_up_required with methods ['device']: one of those devices
 *   approves the new one (Pocket, Approvals, where its person types the code this device shows: `onWait` gets it from
 *   the 428), and this device sends the SAME registration again with the challenge the 428 named, until it is
 *   registered, or the registry ends the ask (V0684 84-DA: one press is one ask. The registry answers every later send
 *   of a press from the ask it made and never asks again for it: a send after the ask lapsed is answered 410 and this
 *   device stops, 'timed_out'. The registry's clock decides, so a late first answer or a sleep that ran long (a locked
 *   screen) ends with the registry's word, and an ask the registry names while this device waits is waited on, never
 *   left without the device that caused it), or `maxMs` passes on one ask the registry never ends;
 * - the account's FIRST device with 2FA on, 428 with methods ['totp']: `askCode` gets a current authenticator code
 *   (null: the person gave none) and the registration goes again with it, at most three tries.
 * Any other refusal is thrown to the caller as it came (403 after a device declined it, 429 past the hourly cap:
 * `askAgainAt` reads when a new ask opens).
 */
export async function registerDeviceCredential(
  post: (body: Record<string, unknown>) => Promise<unknown>,
  body: { attestation_object: string; client_data_json: string },
  onWait: (reason: string, code: string | null) => void,
  opts: {
    intervalMs?: number; maxMs?: number; sleep?: (ms: number) => Promise<void>; now?: () => number
    askCode?: (reason: string) => Promise<string | null>; lapseMarginMs?: number
  } = {},
): Promise<'registered' | 'timed_out' | 'needs_code'> {
  const intervalMs = opts.intervalMs ?? 4000
  const maxMs = opts.maxMs ?? 5 * 60 * 1000
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)))
  const now = opts.now ?? (() => Date.now())
  const lapseMarginMs = opts.lapseMarginMs ?? LAPSE_MARGIN_MS
  /** since when this device waits on the ask the registry last named (a newly named ask is waited on afresh), and when
   *  that ask lapses by this device's clock (only to time a send just before it) */
  let waitingSince = now()
  let lapseAt: number | null = null
  let confirm: string | null = null
  let totp: string | null = null
  let codeTries = 0
  for (;;) {
    try {
      await post({ ...body, ...(confirm ? { confirm_challenge_id: confirm } : {}), ...(totp ? { totp_code: totp } : {}) })
      return 'registered'
    } catch (e: any) {
      if (askLapsed(e)) return 'timed_out'
      const step = e?.response?.status === 428 ? parseStepUp(e?.response?.data) : null
      if (!step) throw e
      if (!step.methods.includes('device') && step.methods.includes('totp')) {
        codeTries += 1
        const code = codeTries <= CODE_TRIES && opts.askCode ? await opts.askCode(step.reason) : null
        if (!code) return 'needs_code'
        totp = code.trim()
        continue
      }
      if (step.challengeId !== confirm) {
        confirm = step.challengeId
        waitingSince = now()
        lapseAt = step.ttlSeconds != null && step.ttlSeconds > 0 ? waitingSince + step.ttlSeconds * 1000 : null
      }
      onWait(step.reason, typeof step.facts?.code === 'string' ? step.facts.code : null)
      // V0684 84-DA: the registry ends the ask (410 above); `maxMs` only bounds a wait on an ask it never ends
      if (now() - waitingSince >= maxMs) return 'timed_out'
      const toLastSecond = lapseAt === null ? 0 : lapseAt - lapseMarginMs - now()
      await sleep(toLastSecond > 0 && toLastSecond < intervalMs ? toLastSecond : intervalMs)
    }
  }
}
