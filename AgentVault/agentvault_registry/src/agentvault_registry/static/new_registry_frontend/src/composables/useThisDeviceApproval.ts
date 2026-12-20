/**
 * composables/useThisDeviceApproval.ts — §MEMBERSHIP (2026-10-02): on the phone, a member's vote can be confirmed
 * right where it was cast. The same consent as Pocket Approvals (views/PocketApprovals.vue::pocketSign): find THIS
 * device's enrolled credential, sign the server's hash of the shown facts (the OS raises the biometric prompt), and
 * approve the challenge. A device with no enrolled credential simply cannot sign here; the dialog then offers the
 * Approvals screen or a code instead.
 */
import { ref } from 'vue'
import { useDeviceSigner } from '@/composables/useDeviceSigner'
import { pocketCredentialId } from '@/composables/usePocketLock'
import { devicePushApi } from '@/services/api/devicePush'
import { liabilityApi } from '@/services/api/liability'
import type { StepUpChallenge } from '@/services/membership/membership'
import { enrolledRows, enrolledRowFor } from '@/services/cockpit/deviceKey'   // V0683 83-PC: one predicate with Pocket's Approvals
import { signWithThisDevice } from '@/services/cockpit/thisDeviceKey'   // V0687 87-FP: and one signer

export function useThisDeviceApproval() {
  const signer = useDeviceSigner()
  const canSign = ref(false)
  /** V0683 83-PC: whether the answer is known: false while the account's devices are being read, or when they could not
   *  be (then this device may well hold an enrolled key, so nothing should send the person elsewhere to sign). */
  const known = ref(false)
  /** V0687 87-FP: the account's enrolled keys have been read, and the app's note does not name one of them: this device
   *  may still hold one (the note is only a note), so it is offered to confirm and looks for its own at the press, in the
   *  same fingerprint. */
  const mayHoldKey = ref(false)
  let rows: any[] | null = null

  async function platformOk(): Promise<boolean> {
    try { return !!(await signer.platformAvailable()) } catch { return false }
  }

  async function check(): Promise<boolean> {
    rows = null
    canSign.value = false
    mayHoldKey.value = false
    known.value = false
    if (!signer.supported) { known.value = true; return false }
    const devs = await devicePushApi.listMine().catch(() => null)
    if (!devs) return false
    rows = devs.devices || []
    if (enrolledRowFor(pocketCredentialId(), rows)) canSign.value = true
    // the look is offered only where the browser says it has a platform authenticator (a fingerprint reader or a screen lock),
    // which is what Approvals asks before it enrols; a browser that says it has none gets the dialog it had before: the way
    // through the phone's Approvals
    else if (enrolledRows(rows).length && await platformOk()) { canSign.value = true; mayHoldKey.value = true }
    known.value = true
    return canSign.value
  }

  /** Sign and approve; throws when this device cannot, or when the person cancels the prompt. V0683 83-DW: a prompt
   *  that carries a code to the screen that asked it (a device removal's) is answered here with that code: this
   *  device is the one that asked, and the one that signs. */
  async function approve(ch: StepUpChallenge): Promise<void> {
    if (!canSign.value || !rows) throw new Error('This device cannot confirm here. Use Pocket, Approvals, or a code.')
    // a look that found nothing, or a fingerprint not given, says so and leaves the button where it was (the browser says
    // the same for both: the person looks again, or confirms on another enrolled device)
    const s = await signWithThisDevice(ch.challengeHash, rows)
    mayHoldKey.value = false
    const code = typeof ch.facts?.code === 'string' ? ch.facts.code : ''
    await liabilityApi.approveChallenge(ch.challengeId, { device_id: s.row!.id, ...s.assertion, ...(code ? { match_code: code } : {}) })
  }

  return { canSign, known, mayHoldKey, check, approve }
}
