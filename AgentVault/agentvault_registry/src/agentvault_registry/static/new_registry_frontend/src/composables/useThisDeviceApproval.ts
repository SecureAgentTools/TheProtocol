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
import { enrolledRowFor } from '@/services/cockpit/deviceKey'   // V0683 83-PC: one predicate with Pocket's Approvals

export function useThisDeviceApproval() {
  const signer = useDeviceSigner()
  const canSign = ref(false)
  /** V0683 83-PC: whether the answer is known: false while the account's devices are being read, or when they could not
   *  be (then this device may well hold an enrolled key, so nothing should send the person elsewhere to sign). */
  const known = ref(false)
  let device: { id: number; credentialId: string } | null = null

  async function check(): Promise<boolean> {
    device = null
    canSign.value = false
    known.value = false
    const local = pocketCredentialId()
    if (!local || !signer.supported) { known.value = true; return false }
    const devs = await devicePushApi.listMine().catch(() => null)
    if (!devs) return false
    const d: any = enrolledRowFor(local, devs.devices || [])
    if (d) device = { id: d.id, credentialId: d.webauthn_credential_id }
    canSign.value = !!device
    known.value = true
    return canSign.value
  }

  /** Sign and approve; throws when this device cannot, or when the person cancels the prompt. V0683 83-DW: a prompt
   *  that carries a code to the screen that asked it (a device removal's) is answered here with that code: this
   *  device is the one that asked, and the one that signs. */
  async function approve(ch: StepUpChallenge): Promise<void> {
    if (!device) throw new Error('This device cannot confirm here. Use Pocket, Approvals, or a code.')
    const assertion = await signer.sign(ch.challengeHash, device.credentialId)
    const code = typeof ch.facts?.code === 'string' ? ch.facts.code : ''
    await liabilityApi.approveChallenge(ch.challengeId, { device_id: device.id, ...assertion, ...(code ? { match_code: code } : {}) })
  }

  return { canSign, known, check, approve }
}
