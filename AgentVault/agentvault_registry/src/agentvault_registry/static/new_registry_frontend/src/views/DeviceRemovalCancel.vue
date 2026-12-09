<!-- V0683 83-DW: the page a waiting device removal's notice mail links to (#/device-removal/cancel?token=...). It cancels
     that removal without a session: whoever asked the removal may also have changed the password (which ends every
     session, the phone's too) or set two-factor sign-in up again, so the account's own device may not be able to sign
     in to cancel it. Opening the page changes nothing (a mail service that opens links ahead of the person cancels
     nothing): the person presses the button. The token rides the request's body, never an address the registry logs. -->
<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import AuthShell from '@/components/auth/AuthShell.vue'
import { liabilityApi } from '@/services/api/liability'
import { refusalMessage, serverRefusal } from '@/services/api/refusal'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
// V0683 83-DX: the page reads the link's token from the address once and takes it out (the history, a shared screen or
// a screenshot no longer carry it); the page keeps it here. This page needs no session (services/sessionFreePages).
const token = ref('')
// V0683 83-DY: 'replaced' (a newer mail's link replaced this one; the removal still waits), 'limited' (too many tries
// from this network: its own sentence, the button stays)
const state = ref<'ready' | 'working' | 'done' | 'spent' | 'replaced' | 'limited' | 'failed'>('ready')
const names = ref('')
const why = ref('')
watch(() => route.query.token, (q) => {
  const fresh = typeof q === 'string' ? q.trim() : ''
  if (!fresh) return                  // the address without its token (taken out here): the page keeps the one it read
  if (fresh !== token.value) {
    // another mail's link opened in this tab changes only the query, and the router keeps this page: it starts afresh
    token.value = fresh
    state.value = 'ready'; names.value = ''; why.value = ''
  }
  const rest = { ...route.query }
  delete rest.token
  void router.replace({ path: route.path, query: rest })
}, { immediate: true })

async function cancelRemoval() {
  const sent = token.value
  if (!sent || state.value === 'working') return
  state.value = 'working'; why.value = ''
  try {
    const res = await liabilityApi.cancelDeviceRemovalWithLink(sent)
    if (sent !== token.value) return   // an answer for a link this tab has left
    names.value = (res?.devices || []).join(', ')
    state.value = 'done'
  } catch (e: any) {
    if (sent !== token.value) return
    if (e?.response?.status === 404 && serverRefusal(e).error === 'removal_link_spent') {
      state.value = 'spent'
      return
    }
    if (e?.response?.status === 404 && serverRefusal(e).error === 'removal_link_replaced') {
      state.value = 'replaced'
      return
    }
    if (e?.response?.status === 429) {
      state.value = 'limited'
      return
    }
    why.value = refusalMessage(e, t('deviceRemoval.failedShort', 'The removal could not be cancelled.'))
    state.value = 'failed'
  }
}
</script>

<template>
  <AuthShell :tagline="t('deviceRemoval.link.tagline', 'Account security')" status="DEVICE REMOVAL">
    <NeuralCard variant="elevated" accent="primary" class="nc-auth-card">
      <div class="nc-auth-header">
        <div v-if="state === 'done'" class="nc-success-icon">
          <NeuralIcon name="check-circle" :size="48" color="success" />
        </div>
        <h2 class="nc-auth-title">{{ t('deviceRemoval.link.title', 'Cancel a device removal') }}</h2>
        <p class="nc-auth-description">{{ t('deviceRemoval.link.lead',
          'This page cancels the device removal its mail announced. The link works once, until the removal takes effect, and needs no sign-in.') }}</p>
      </div>

      <div class="nc-auth-form">
        <div v-if="!token" class="nc-alert nc-alert-danger" role="alert" data-testid="drc-missing">
          <NeuralIcon name="alert-triangle" :size="16" />
          <span>{{ t('deviceRemoval.link.missing', 'This link is incomplete. Open the button in the mail again.') }}</span>
        </div>
        <template v-else-if="state === 'done'">
          <div class="nc-alert nc-alert-success" role="status" data-testid="drc-done">
            <span>{{ tp('deviceRemoval.link.done', 'The removal was cancelled: {names} stays as it was. Your devices are told.',
              { names: names || t('deviceRemoval.unnamed', 'a device with no name') }) }}</span>
          </div>
          <p class="nc-auth-description" data-testid="drc-next">{{ t('deviceRemoval.link.next',
            'If you did not ask for this removal, someone else may be able to sign in as you: set a new password from the sign-in page, then check your devices and your two-factor sign-in.') }}</p>
        </template>
        <div v-else-if="state === 'spent'" class="nc-alert nc-alert-danger" role="status" data-testid="drc-spent">
          <NeuralIcon name="alert-triangle" :size="16" />
          <span>{{ t('deviceRemoval.link.spent',
            'This link cancels nothing now: the removal it was sent for was cancelled or took effect, or the link was used already.') }}</span>
        </div>
        <div v-else-if="state === 'replaced'" class="nc-alert nc-alert-danger" role="status" data-testid="drc-replaced">
          <NeuralIcon name="alert-triangle" :size="16" />
          <span>{{ t('deviceRemoval.link.replaced',
            'A newer mail replaced this link: the removal still waits. Use the button in the newest mail about it, or cancel it on one of your enrolled devices (Pocket, Approvals).') }}</span>
        </div>
        <template v-else>
          <div v-if="state === 'limited'" class="nc-alert nc-alert-danger" role="status" data-testid="drc-limited">
            <NeuralIcon name="alert-triangle" :size="16" />
            <span>{{ t('deviceRemoval.link.limited', 'Too many tries from this network. Wait a minute, then press the button again.') }}</span>
          </div>
          <div v-if="state === 'failed'" class="nc-alert nc-alert-danger" role="alert" data-testid="drc-failed">
            <NeuralIcon name="alert-triangle" :size="16" />
            <span>{{ tp('deviceRemoval.failed', 'The removal could not be cancelled: {why}', { why }) }}</span>
          </div>
          <button type="button" class="nc-btn nc-btn-primary nc-btn-full" :disabled="state === 'working'"
                  data-testid="drc-confirm" @click="cancelRemoval">
            <span class="nc-btn-content">
              <NeuralIcon name="lock" :size="18" />
              <span>{{ state === 'working' ? t('deviceRemoval.link.working', 'Cancelling…')
                                           : t('deviceRemoval.link.confirm', 'Cancel the removal') }}</span>
            </span>
          </button>
        </template>
      </div>

      <div class="nc-auth-footer">
        <p class="nc-auth-footer-text">
          <RouterLink to="/login" class="nc-link">{{ t('deviceRemoval.link.signIn', 'Go to sign-in') }}</RouterLink>
        </p>
      </div>
    </NeuralCard>
  </AuthShell>
</template>

<style scoped>
@import '@/assets/styles/neural-reset.css';
@import '@/assets/styles/neural-command.css';
@import '@/assets/styles/auth-shell.css';
</style>
