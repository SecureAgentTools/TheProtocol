<!-- V0683 83-DW: the account's device removals that wait. A removal no enrolled device confirmed (a code confirmed it,
     or an account recovery asked it) takes effect a day after it was asked; until then each one is listed here with the
     devices it removes and when, and any of the account's enrolled devices cancels it with its fingerprint (never a
     code). The cancel's confirmation is the console's own dialog (StepUpConfirm): this device signs it where it holds
     an enrolled key, otherwise the dialog waits for another enrolled device's Approvals and sends the cancel once that
     one approved it. A page keeps it mounted while it is open, so a removal asked, cancelled or carried out anywhere on
     the account reads the devices again; it shows while one waits, and keeps its last word once none does. -->
<template>
  <section v-if="removals.length || msg" class="wr" data-testid="wr-removals">
    <h3 v-if="removals.length" class="wr-h">
      <Icon name="mdi:timer-sand" />
      {{ removals.length === 1 ? t('deviceRemoval.title', 'A device removal waits')
         : tp('deviceRemoval.titleMany', '{n} device removals wait', { n: removals.length }) }}
    </h3>
    <ul v-if="removals.length" class="wr-list">
      <li v-for="r in removals" :key="r.id" :data-testid="`wr-removal-${r.id}`">
        <p class="wr-what">{{ whatLine(r) }} {{ viaLine(r) }}</p>
        <p class="wr-note">{{ t('deviceRemoval.notYou', 'Not you? Cancel it: the fingerprint of one of your enrolled devices does.') }}</p>
        <button type="button" class="wr-btn" :disabled="busyId === r.id" :data-testid="`wr-cancel-${r.id}`" @click="cancel(r)">
          <Icon name="mdi:undo-variant" /> {{ t('deviceRemoval.cancel', 'Cancel this removal') }}
        </button>
      </li>
    </ul>
    <p v-if="msg" class="wr-msg" role="status" data-testid="wr-msg">{{ msg }}</p>

    <StepUpConfirm v-if="step" :show="true" :challenge="step.challenge" :busy="busyId !== null || signing"
                   :error="stepError" :can-sign-here="device.canSign.value" :look-first="device.mayHoldKey.value" :approvals-door="!device.canSign.value || device.mayHoldKey.value"
                   :title="t('deviceRemoval.stepTitle', 'Cancel a device removal')"
                   :lead="t('deviceRemoval.stepLead', 'Only the fingerprint of one of your enrolled devices cancels a removal here: confirm it on this device, or in Approvals on another enrolled device. The link in the removal\'s notice mail cancels it too.')"
                   :expired-text="t('deviceRemoval.stepExpired', 'This confirmation expired. Press Cancel this removal again.')"
                   @update:show="(v: boolean) => { if (!v) step = null }"
                   @approved="(id: string) => sendCancel(id)" @sign="signHere" />
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import Icon from '@/components/Icon.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
import { useI18n } from '@/composables/useI18n'
import { useCockpitBus } from '@/composables/useCockpitBus'
import { useThisDeviceApproval } from '@/composables/useThisDeviceApproval'
import { liabilityApi } from '@/services/api/liability'
import { refusalMessage } from '@/services/api/refusal'   // V0683 83-DW
import { parseStepUp, type StepUpChallenge } from '@/services/membership/membership'
import type { RemovalGroup } from '@/services/cockpit/deviceKey'

defineProps<{ removals: RemovalGroup[] }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const { t, tp, locale } = useI18n()
const device = useThisDeviceApproval()
const busyId = ref<string | null>(null)
const signing = ref(false)
const msg = ref('')
const stepError = ref('')
const step = ref<{ removalId: string; challenge: StepUpChallenge } | null>(null)

function names(r: RemovalGroup): string {
  const named = r.devices.map((d) => d.name || t('deviceRemoval.unnamed', 'a device with no name'))
  return named.join(', ')
}
function whenText(r: RemovalGroup): string {
  const due = r.dueAt ? new Date(r.dueAt) : null
  if (!due || Number.isNaN(due.getTime())) return ''
  if (due.getTime() <= Date.now()) return t('deviceRemoval.due', 'within a few minutes')
  return tp('deviceRemoval.when', 'on {date}',
    { date: due.toLocaleString(String(locale.value || 'en'), { dateStyle: 'medium', timeStyle: 'short' }) })
}
function whatLine(r: RemovalGroup): string {
  const vars = { names: names(r), when: whenText(r) }
  const line = r.kind === 'delete'
    ? tp('deviceRemoval.delete', '{names} is removed from your account {when}.', vars)
    : tp('deviceRemoval.revokeKey', '{names} stops confirming actions for you {when}.', vars)
  // V0684 84-DA: the sentence opens with the devices' names; where the first has none, the words said for it start the
  // sentence with a capital, as the approver lines say them (a name a person chose stays as they wrote it)
  return r.devices.length && !r.devices[0].name ? line.charAt(0).toUpperCase() + line.slice(1) : line
}
function viaLine(r: RemovalGroup): string {
  switch (r.via) {
    case 'totp': return t('deviceRemoval.via.totp', 'It was asked with your authenticator code.')
    case 'none': return t('deviceRemoval.via.none', 'It was asked without a second factor (this account has none).')
    case 'admin': return t('deviceRemoval.via.admin', 'Support asked it, as an account recovery.')
    default: return t('deviceRemoval.via.other', 'No enrolled device confirmed it.')
  }
}
function why(e: any): string {
  return refusalMessage(e)
}

/** The first call is answered with the challenge an enrolled device confirms; the dialog takes it from there. */
async function cancel(r: RemovalGroup) {
  if (busyId.value) return
  busyId.value = r.id; msg.value = ''; stepError.value = ''
  try {
    done(await liabilityApi.cancelDeviceRemoval(r.id))
  } catch (e: any) {
    const ch = e?.response?.status === 428 ? parseStepUp(e?.response?.data) : null
    if (ch) {
      await device.check()
      step.value = { removalId: r.id, challenge: ch }
    } else {
      msg.value = tp('deviceRemoval.failed', 'The removal could not be cancelled: {why}', { why: why(e) })
    }
  } finally { busyId.value = null }
}

/** An enrolled device approved the cancel's challenge (this one, or another in its Approvals): send the cancel. */
async function sendCancel(challengeId: string) {
  const s = step.value
  if (!s || busyId.value) return
  busyId.value = s.removalId; stepError.value = ''
  try {
    const res = await liabilityApi.cancelDeviceRemoval(s.removalId, { challenge_id: challengeId })
    step.value = null
    done(res)
  } catch (e: any) {
    stepError.value = why(e) || t('deviceRemoval.failedShort', 'The removal could not be cancelled.')
  } finally { busyId.value = null }
}

/** This device holds an enrolled key: it signs the cancel's challenge here, then sends the cancel. */
async function signHere() {
  const s = step.value
  if (!s || signing.value) return
  signing.value = true; stepError.value = ''
  try {
    await device.approve(s.challenge)
  } catch (e: any) {
    stepError.value = why(e) || t('deviceRemoval.failedShort', 'The removal could not be cancelled.')
    signing.value = false
    return
  }
  signing.value = false
  await sendCancel(s.challenge.challengeId)
}

/** V0683 83-DW: the registry says whether it cancelled anything: a removal that took effect (or was cancelled
 *  elsewhere) meanwhile has nothing left to cancel, and is said as such. 83-DX: a cancel that met the removal's time
 *  names the devices it kept and the ones the removal had already taken. */
function done(res?: { cancelled?: boolean; kept?: string[]; no_longer_waiting?: string[] } | null) {
  const gone = (res?.no_longer_waiting || []).filter(Boolean)
  msg.value = res?.cancelled === false
    ? t('deviceRemoval.alreadyDone', 'This removal was no longer waiting: it was cancelled, or it took effect, meanwhile.')
    : gone.length
      ? tp('deviceRemoval.cancelledPartly', 'The removal was cancelled for {kept}. It had already taken effect for {gone}. Your devices are told.',
        { kept: (res?.kept || []).join(', '), gone: gone.join(', ') })
      : t('deviceRemoval.cancelled', 'The removal was cancelled. Your devices are told.')
  emit('changed')
}

// a removal asked, cancelled or carried out elsewhere: the account's open screens read their devices again
useCockpitBus({
  'liability.cue': (data: any) => { if (String(data?.kind || '') === 'device.removal') emit('changed') },
})
</script>

<style scoped>
.wr { border: 1px solid rgba(255, 170, 0, 0.35); border-radius: 10px; padding: 0.7rem 0.85rem; margin: 0.6rem 0;
  background: rgba(255, 170, 0, 0.06); }
.wr-h { display: flex; gap: 0.4rem; align-items: center; margin: 0 0 0.4rem; font-size: 0.95rem; }
.wr-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.6rem; }
.wr-what { margin: 0; font-size: 0.86rem; line-height: 1.45; overflow-wrap: anywhere; }
.wr-note { margin: 0.2rem 0 0.35rem; font-size: 0.78rem; opacity: 0.85; }
.wr-btn { display: inline-flex; gap: 0.35rem; align-items: center; padding: 0.35rem 0.7rem; border-radius: 8px;
  border: 1px solid rgba(255, 170, 0, 0.5); background: transparent; color: inherit; cursor: pointer; }
.wr-btn:disabled { opacity: 0.6; cursor: default; }
.wr-msg { margin: 0.4rem 0 0; font-size: 0.82rem; }
</style>
