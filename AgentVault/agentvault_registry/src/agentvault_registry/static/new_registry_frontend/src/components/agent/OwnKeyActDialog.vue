<!--
  OwnKeyActDialog.vue (V0688 87-KS): what an agent's owner decides about how the agent signs in, opened from its key on the agent's
  page (AgentOwnKey): the client secret is switched off, or the agent's own key is released. Either takes the account's password, and
  for an account with a second factor an approval on the phone or a code, as the credential reset does: the registry asks for it with
  a 401 `step_up_required`, the dialog steps aside for StepUpConfirm and sends the act again with the proof. Every refusal is said
  here. The password is kept while the act is under way, because it is sent again with the proof, and no longer.
-->
<template>
  <Teleport to="body">
    <div v-if="asking" class="tp-overlay" @click.self="close">
      <div ref="panel" class="tp-modal tp-modal--sm" role="dialog" aria-modal="true" tabindex="-1" :aria-labelledby="`${uid}-title ${uid}-who`"
           :aria-describedby="`${uid}-does`" data-testid="own-key-act" :data-act="act">
        <form novalidate @submit.prevent="submit">
          <div class="tp-modal-header">
            <span :id="`${uid}-title`" class="tp-modal-title">{{ words.title }}</span>
            <button type="button" class="tp-modal-close" :aria-label="t('common.cancel', 'Cancel')" :disabled="busy"
                    data-testid="own-key-act-close" @click="close">
              <Icon name="mdi:close" />
            </button>
          </div>
          <div class="tp-modal-body">
            <p :id="`${uid}-who`" class="oka-who">{{ name || did }}</p>
            <div :id="`${uid}-does`" class="oka-does">
              <p>{{ words.does }}</p>
              <p data-testid="own-key-act-then">{{ words.then }}</p>
            </div>
            <label class="tp-label" :for="`${uid}-password`">{{ t('quickOnboarding.reset.password', 'Your account password') }}</label>
            <input :id="`${uid}-password`" ref="field" v-model="password" class="tp-input" type="password" autocomplete="current-password"
                   spellcheck="false" :disabled="busy" :aria-invalid="error ? 'true' : 'false'" :aria-describedby="error ? `${uid}-error` : undefined"
                   data-testid="own-key-act-password" />
            <div v-if="error" :id="`${uid}-error`" class="tp-banner tp-banner--danger oka-error" role="alert" data-testid="own-key-act-error">{{ error }}</div>
          </div>
          <div class="tp-modal-footer">
            <button type="button" class="tp-btn tp-btn--ghost" :disabled="busy" data-testid="own-key-act-cancel" @click="close">
              {{ t('common.cancel', 'Cancel') }}
            </button>
            <button type="submit" class="tp-btn tp-btn--amber" :disabled="busy" :aria-busy="busy ? 'true' : 'false'" data-testid="own-key-act-submit">
              {{ busy ? t('agentDetails.ownKeyAct.working', 'One moment…') : words.title }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </Teleport>
  <StepUpConfirm v-if="act && challenge" :show="true" :challenge="challenge" :busy="busy" :error="refused"
                 :title="t('agentDetails.ownKeyAct.confirmTitle', 'Confirm this')"
                 :lead="t('agentDetails.ownKeyAct.confirmLead', 'Your account has a second factor. Approve this on your phone, or enter the code from your authenticator app.')"
                 :denied-text="t('agentDetails.ownKeyAct.denied', 'You declined this on your phone. Nothing changed.')"
                 :expired-text="t('agentDetails.ownKeyAct.expired', 'This confirmation expired. Close it and try again for a new one.')"
                 @update:show="leftUnconfirmed" @approved="(id) => send({ challenge_id: id })"
                 @code="(code) => send({ totp_code: code, challenge_id: challenge?.challengeId })" />
</template>

<script setup lang="ts">
import { computed, nextTick, ref, useId, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
import { useEscapeClose } from '@/composables/useEscapeClose'
import { useFocusTrap } from '@/composables/useFocusTrap'
import { useI18n } from '@/composables/useI18n'
import { ownKeyAct, type AgentSignIn, type OwnerConfirms, type OwnKeyAct } from '@/services/api/agentOwnKey'
import type { StepUpChallenge } from '@/services/membership/membership'
import { proofWasRefused, resetRefusal } from '@/services/quickOnboarding'
import '@/components/senate/tp-senate.css'

const props = defineProps<{
  /** what the owner decides; null: the dialog is closed */
  act: OwnKeyAct | null
  did: string
  name?: string
  /** the agent's client secret is switched off already: after a release it has nothing to sign in with */
  secretOff?: boolean
}>()
const emit = defineEmits<{
  (e: 'close'): void
  /** the act went through: how the agent signs in now */
  (e: 'done', now: AgentSignIn): void
}>()

const { t } = useI18n()
const uid = useId()
const password = ref('')
const busy = ref(false)
const error = ref('')
const challenge = ref<StepUpChallenge | null>(null)
/** why the last proof of the second factor was not taken */
const refused = ref('')

const words = computed(() => props.act === 'release'
  ? {
      title: t('agentDetails.ownKey.release', 'Release the key'),
      does: t('agentDetails.ownKeyAct.releaseDoes', 'The key signs the agent in no more and gets no more certificates, and the sessions the agent has open end at once. A certificate that is out already runs until its end, an hour at most. A released key is not taken again.'),
      then: props.secretOff
        ? t('agentDetails.ownKeyAct.releaseStuck', 'Its client secret is switched off, so the agent cannot sign in until you reset its credentials.')
        : t('agentDetails.ownKeyAct.releaseThen', 'The agent\'s client secret goes on working.'),
    }
  : {
      title: t('agentDetails.ownKey.switchOff', 'Switch the client secret off'),
      does: t('agentDetails.ownKeyAct.offDoes', 'From now on the agent signs in with its own key alone. Its client secret stops working at once, and the sessions it has open end: it signs in again with the key.'),
      then: t('agentDetails.ownKeyAct.offThen', 'If the key is lost, the agent cannot sign in until you reset its credentials. The reset gives it a new client secret.'),
    })

const asking = computed(() => !!props.act && !challenge.value)
const panel = ref<HTMLElement | null>(null)
const field = ref<HTMLInputElement | null>(null)
useFocusTrap(panel, { activeWhen: asking, initialFocus: 'input[type="password"]' })
useEscapeClose(asking, close, () => !busy.value)

function forget() {
  password.value = ''; error.value = ''; challenge.value = null; refused.value = ''
}
watch(() => [props.act, props.did], forget)

function close() {
  if (busy.value) return
  forget()
  emit('close')
}

/** The act ended without going through: the password goes, and the person is at the field with the reason. */
async function say(why: string) {
  password.value = ''; challenge.value = null; refused.value = ''
  error.value = why
  await nextTick()
  field.value?.focus()
}

function submit() {
  if (password.value) void send()
  else void say(t('quickOnboarding.reset.err.empty', 'Enter your account password.'))
}

async function send(proof: Omit<OwnerConfirms, 'password'> = {}) {
  const { act, did } = props
  if (!act || busy.value) return
  busy.value = true
  error.value = ''
  let now: AgentSignIn | null = null
  let failure: unknown = null
  try { now = await ownKeyAct(did, act, { password: password.value, ...proof }) } catch (e) { failure = e }
  busy.value = false
  if (act !== props.act || did !== props.did) return          // the page shows another agent by now
  if (now) {
    forget()
    emit('done', now)
    return
  }
  const why = resetRefusal(failure)
  if (why.kind !== 'step_up') return say(reason(failure))
  refused.value = !challenge.value || !proofWasRefused(why.reason) ? ''
    : proof.totp_code
      ? t('quickOnboarding.reset.stepUpBadCode', 'That code was not accepted. Check the code in your authenticator app and try again.')
      : t('quickOnboarding.reset.stepUpBadApproval', 'The approval was not accepted: it expired or was declined. Approve the new request, or enter a code.')
  challenge.value = why.challenge
}

/** A refusal in words: the reset's, where it is the same one; the registry's own sentence for what it knows of this agent alone. */
function reason(e: unknown): string {
  const status = (e as { response?: { status?: number } })?.response?.status
  if (!status || status >= 500) {
    return t('agentDetails.ownKeyAct.unknown', 'The registry did not answer, so it is not known whether this went through. Close this and look at the key again.')
  }
  const why = resetRefusal(e)
  switch (why.kind) {
    case 'wrong_password': return t('quickOnboarding.reset.err.password', 'That password is not right.')
    case 'session': return t('quickOnboarding.reset.err.session', 'Your sign-in could not be confirmed. Sign in again, then retry; nothing changed.')
    case 'not_found': return t('agentDetails.ownKeyAct.gone', 'This registry has no such agent of yours.')
    case 'rate_limited': return t('agentDetails.ownKeyAct.later', 'Too many attempts for now. Try again later; nothing changed.')
    default: return ('message' in why && why.message) || t('agentDetails.ownKeyAct.no', 'The registry refused this. Nothing changed.')
  }
}

function leftUnconfirmed(open: boolean) {
  if (!open && !busy.value) void say(t('quickOnboarding.reset.err.notConfirmed', 'Not confirmed, so nothing changed.'))
}
</script>

<style scoped>
.oka-who { margin: 0 0 0.75rem; font-weight: 600; font-size: 0.9rem; color: #e2e8f0; overflow-wrap: anywhere; }
.oka-does { font-size: 0.84rem; line-height: 1.55; color: #c8d6e8; margin-bottom: 1rem; }
.oka-does p { margin: 0 0 0.5rem; }
.oka-error { margin: 0.75rem 0 0; }
</style>
