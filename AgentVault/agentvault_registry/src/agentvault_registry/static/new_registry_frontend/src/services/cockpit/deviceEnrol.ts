/**
 * V0683 83-DW: a new device's registration with the registry, and the step it may take first. One loop for
 * every surface that enrols a key (Pocket's lock, composables/usePocketLock, and the desk's own key,
 * components/cockpit/DecisionQueue), so both read the registry's answers the same way.
 */
import { parseStepUp } from '@/services/membership/membership'

const CODE_TRIES = 3

/**
 * D6-850: register a new credential with the registry. Two answers ask for more than the credential:
 * - once the account holds an enrolled device, 428 step_up_required with methods ['device']: one of those devices
 *   approves the new one (Pocket, Approvals, where its person types the code this device shows: `onWait` gets it from
 *   the 428), and this device sends the SAME registration again with the challenge the 428 named, until it is
 *   registered or `maxMs` passes;
 * - the account's FIRST device with 2FA on, 428 with methods ['totp']: `askCode` gets a current authenticator code
 *   (null: the person gave none) and the registration goes again with it, at most three tries.
 * Any other refusal is thrown to the caller as it came (403 after a device declined it, 429 past the hourly cap).
 */
export async function registerDeviceCredential(
  post: (body: Record<string, unknown>) => Promise<unknown>,
  body: { attestation_object: string; client_data_json: string },
  onWait: (reason: string, code: string | null) => void,
  opts: {
    intervalMs?: number; maxMs?: number; sleep?: (ms: number) => Promise<void>; now?: () => number
    askCode?: (reason: string) => Promise<string | null>
  } = {},
): Promise<'registered' | 'timed_out' | 'needs_code'> {
  const intervalMs = opts.intervalMs ?? 4000
  const maxMs = opts.maxMs ?? 5 * 60 * 1000
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)))
  const now = opts.now ?? (() => Date.now())
  const started = now()
  let confirm: string | null = null
  let totp: string | null = null
  let codeTries = 0
  for (;;) {
    try {
      await post({ ...body, ...(confirm ? { confirm_challenge_id: confirm } : {}), ...(totp ? { totp_code: totp } : {}) })
      return 'registered'
    } catch (e: any) {
      const step = e?.response?.status === 428 ? parseStepUp(e?.response?.data) : null
      if (!step) throw e
      if (!step.methods.includes('device') && step.methods.includes('totp')) {
        codeTries += 1
        const code = codeTries <= CODE_TRIES && opts.askCode ? await opts.askCode(step.reason) : null
        if (!code) return 'needs_code'
        totp = code.trim()
        continue
      }
      confirm = step.challengeId
      onWait(step.reason, typeof step.facts?.code === 'string' ? step.facts.code : null)
      if (now() - started >= maxMs) return 'timed_out'
      await sleep(intervalMs)
    }
  }
}
