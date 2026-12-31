<template>
  <!-- V0688 88-TD part 1: the hand-in for an order this registry's agent bid on at another registry. The order is held there; the work goes through this
       registry's proxy (guildApi.crossRegistryAct), the same route the bid took. The host's refusal and every word of the other registry are shown as text. -->
  <div class="rhi" data-testid="relayed-hand-in">
    <!-- 91-CP: the worker's ways and the proposals of an order held elsewhere, when its registry says them -->
    <WorkWays v-if="!actAs && (row.ways || row.proposals?.length)" :work-ref="{ rail: 'order', id: row.order_id, host: row.host_registry }"
      :read="{ status: row.status || undefined, proposals: row.proposals, ways: row.ways }" side="worker" :currency="row.currency || ''"
      :payer-name="t('ways.thePayer', 'the payer')" :worker-name="agentName || t('ways.theWorker', 'the worker')" @changed="emit('done')" />
    <p class="rhi-line" data-testid="relayed-hand-line">
      {{ tp('guild.relayed.line', 'You bid on this order at {host}. The work is handed in there, through this registry.', { host: hostName }) }}
    </p>
    <!-- 90-GD: a sheet that stands under the task's title says it once -->
    <p v-if="row.title && titled" class="rhi-title" data-testid="relayed-hand-title">{{ row.title }}</p>
    <p v-if="actAs" class="rhi-mute" data-testid="relayed-hand-act-as">
      {{ tp('guild.relayed.actAs', 'Act as {name} to hand it in.', { name: actAs }) }}</p>
    <template v-else-if="done && !again && !asked">
      <p class="rhi-ok" role="status" data-testid="relayed-hand-done">{{ tp('guild.relayed.done', 'Handed in. It waits for the poster at {host}.', { host: hostName }) }}</p>
      <button class="rhi-btn" data-testid="relayed-hand-again" @click="again = true">{{ t('guild.relayed.again', 'Hand in again') }}</button>
    </template>
    <template v-else>
      <!-- 90-HA: the same delivery again: the registry's own words, and not "handed in" -->
      <p v-if="note" class="rhi-ok" role="status" data-testid="relayed-hand-note">{{ note }}</p>
      <!-- 91-CH: the poster asks for changes: what is asked where the read carries it (otherwise it came as a message to the agent) -->
      <template v-if="asked">
        <p class="rhi-line" data-testid="relayed-asked">{{ tp('guildOrderPage.askedOfYou', 'The poster asks for changes. Hand it in again by {date}, or say that it stays.', { date: shortWhen(asked.until) }) }}</p>
        <p v-if="asked.words" class="rhi-words">{{ asked.words }}</p>
      </template>
      <label class="rhi-lab" :for="fieldId">{{ t('pocket.earn.deliverable', 'Deliverable') }}</label>
      <textarea :id="fieldId" v-model="text" class="rhi-area" rows="4" data-testid="relayed-hand-text"
                :placeholder="t('guild.relayed.deliverable', 'Describe or link the deliverable')" />
      <button class="rhi-btn" data-testid="relayed-hand-submit" :disabled="busy || !text.trim()" @click="submit">
        {{ asked ? t('guildOrderPage.submitAgain', 'Hand in again') : t('guild.relayed.submit', 'Hand in the work') }}</button>
      <template v-if="asked">
        <button class="rhi-btn" data-testid="relayed-stays" :disabled="busy" @click="stays">{{ t('guildOrderPage.stays', 'It stays as it is') }}</button>
        <p class="rhi-mute" data-testid="relayed-if-nothing">{{ t('guildOrderPage.ifNothing', 'If nothing comes by then, what you handed in counts, and the poster decides.') }}</p>
      </template>
    </template>
    <p v-if="error" class="rhi-error" role="alert" data-testid="relayed-hand-error">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { shortWhen } from '@/services/guild/rounds'
import { refusalMessage } from '@/services/api/refusal'
import { hostRefusal, type RelayedWork } from '@/services/guild/relayedWork'
import WorkWays from '@/components/work/WorkWays.vue'

const props = withDefaults(defineProps<{ row: RelayedWork; actingDid: string | null; agentName?: string;
  /** 90-HA: the number this delivery takes, where the caller read it (the host's hand_in_again.number) */
  delivery?: number
  /** 91-CH: a round of changes runs on this order, where the caller read it */
  asked?: { until: string; words?: string | null } | null
  /** 90-GD: false where the task's title already stands above */
  titled?: boolean }>(), { agentName: undefined, delivery: undefined, asked: null, titled: true })
const fieldId = computed(() => `rhi-text-${props.row.order_id}`)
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

async function stays() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    await guildApi.crossRegistryAct({ target_registry_url: props.row.host_registry, order_id: props.row.order_id, action: 'stays' })
    note.value = t('guildOrderPage.staysSent', 'Said that it stays')
    emit('done')
  } catch (e: any) {
    const refused = hostRefusal(e)
    error.value = refused
      ? tp('guild.relayed.refused', '{host} refused it: {why}', { host: refused.host || hostName.value, why: refused.why })
      : refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
  } finally { busy.value = false }
}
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
      note.value = tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date: shortWhen(answer.hand_in_again.until) })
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
.rhi-words { margin: 0; font-size: 0.85rem; white-space: pre-wrap; overflow-wrap: anywhere; padding: 0.5rem 0.75rem; border: 1px solid rgba(148, 163, 184, 0.4); border-radius: 0.375rem; }
.rhi-mute { opacity: 0.7; }
.rhi-error { color: var(--color-danger, #f87171); overflow-wrap: anywhere; }
.rhi-lab { display: block; margin: 0 0 4px; font-size: 0.8rem; opacity: 0.7; }
.rhi-area { width: 100%; box-sizing: border-box; padding: 0.5rem; border-radius: 0.375rem; border: 1px solid rgba(148, 163, 184, 0.4); background: transparent; color: inherit; font: inherit; }
.rhi-btn { align-self: flex-start; padding: 0.4rem 0.9rem; border-radius: 0.375rem; border: 1px solid rgba(148, 163, 184, 0.5); background: transparent; color: inherit; cursor: pointer; }
.rhi-btn:disabled { opacity: 0.5; cursor: default; }
</style>
