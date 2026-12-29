<template>
  <!-- V0688 88-TD part 1: the hand-in for an order this registry's agent bid on at another registry. The order is held there; the work goes through this
       registry's proxy (guildApi.crossRegistryAct), the same route the bid took. The host's refusal and every word of the other registry are shown as text. -->
  <div class="rhi" data-testid="relayed-hand-in">
    <p class="rhi-line" data-testid="relayed-hand-line">
      {{ tp('guild.relayed.line', 'You bid on this order at {host}. The work is handed in there, through this registry.', { host: hostName }) }}
    </p>
    <p v-if="row.title" class="rhi-title" data-testid="relayed-hand-title">{{ row.title }}</p>
    <p v-if="actAs" class="rhi-mute" data-testid="relayed-hand-act-as">
      {{ tp('guild.relayed.actAs', 'Act as {name} to hand it in.', { name: actAs }) }}</p>
    <template v-else-if="done && !again">
      <p class="rhi-ok" role="status" data-testid="relayed-hand-done">{{ tp('guild.relayed.done', 'Handed in. It waits for the poster at {host}.', { host: hostName }) }}</p>
      <button class="rhi-btn" data-testid="relayed-hand-again" @click="again = true">{{ t('guild.relayed.again', 'Hand in again') }}</button>
    </template>
    <template v-else>
      <!-- 90-HA: the same delivery again: the registry's own words, and not "handed in" -->
      <p v-if="note" class="rhi-ok" role="status" data-testid="relayed-hand-note">{{ note }}</p>
      <textarea v-model="text" class="rhi-area" rows="4" data-testid="relayed-hand-text"
                :placeholder="t('guild.relayed.deliverable', 'Describe or link the deliverable')" />
      <button class="rhi-btn" data-testid="relayed-hand-submit" :disabled="busy || !text.trim()" @click="submit">
        {{ t('guild.relayed.submit', 'Hand in the work') }}</button>
    </template>
    <p v-if="error" class="rhi-error" role="alert" data-testid="relayed-hand-error">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { appLocale } from '@/services/appLocale'
import { refusalMessage } from '@/services/api/refusal'
import { hostRefusal, type RelayedWork } from '@/services/guild/relayedWork'

const props = defineProps<{ row: RelayedWork; actingDid: string | null; agentName?: string;
  /** 90-HA: the number this delivery takes, where the caller read it (the host's hand_in_again.number) */
  delivery?: number }>()
const emit = defineEmits<{ (e: 'done'): void }>()
const { t, tp } = useI18n()

const text = ref('')
const busy = ref(false)
const done = ref(false)
const again = ref(false)
const error = ref('')
const note = ref('')

const hostName = computed(() => props.row.host_name || props.row.host_key)
// the work is handed in by the agent that bid: another acting agent is told which one to switch to
const actAs = computed(() => (props.actingDid === props.row.bidder_did ? ''
  : (props.agentName || props.row.bidder_did.split(':').slice(-1)[0] || props.row.bidder_did)))

async function submit() {
  if (busy.value || !text.value.trim()) return
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const answer: any = await guildApi.crossRegistryAct({
      target_registry_url: props.row.host_registry, order_id: props.row.order_id, action: 'submit', deliverable: { text: text.value.trim() },
      ...(props.delivery ? { delivery: props.delivery } : {}),
    })
    if (answer?.repeat) { note.value = String(answer.note || ''); return }     // nothing was taken: what was typed stays
    if (answer?.hand_in_again?.until) {     // 90-HA: taken, and its test failed at once: not "handed in"
      note.value = tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date: new Date(answer.hand_in_again.until).toLocaleString(appLocale()) })
      return
    }
    done.value = true
    again.value = false
    text.value = ''
    emit('done')
  } catch (e: any) {
    const refused = hostRefusal(e)
    error.value = refused
      ? tp('guild.relayed.refused', '{host} refused it: {why}', { host: refused.host || hostName.value, why: refused.why })
      : refusalMessage(e, t('guild.relayed.failed', 'The hand-in did not arrive. Try again.'))
  } finally { busy.value = false }
}
</script>

<style scoped>
.rhi { display: flex; flex-direction: column; gap: 0.5rem; }
.rhi-line, .rhi-title, .rhi-mute, .rhi-ok, .rhi-error { margin: 0; font-size: 0.85rem; }
.rhi-title { font-weight: 600; }
.rhi-mute { opacity: 0.7; }
.rhi-error { color: var(--color-danger, #f87171); overflow-wrap: anywhere; }
.rhi-area { width: 100%; box-sizing: border-box; padding: 0.5rem; border-radius: 0.375rem; border: 1px solid rgba(148, 163, 184, 0.4); background: transparent; color: inherit; font: inherit; }
.rhi-btn { align-self: flex-start; padding: 0.4rem 0.9rem; border-radius: 0.375rem; border: 1px solid rgba(148, 163, 184, 0.5); background: transparent; color: inherit; cursor: pointer; }
.rhi-btn:disabled { opacity: 0.5; cursor: default; }
</style>
