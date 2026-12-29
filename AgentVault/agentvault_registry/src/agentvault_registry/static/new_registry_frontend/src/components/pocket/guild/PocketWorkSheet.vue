<!-- V0690 90-GD: a task of another registry that my agent bid on, on a phone: the bid that waits, or the work won there, with its
     hand-in (components/guild/RelayedHandIn, as on the desk). The task is read at its registry when this opens: this registry is not
     told of its own agent's hand-in, so only the host knows whether the work is in. -->
<template>
  <div class="pe-scrim" @click.self="emit('close')">
    <div class="pe-bidsheet pe-ordersheet" role="dialog" aria-modal="true" data-testid="pe-work-sheet">
      <div class="pe-grip"></div>
      <h2 class="pe-bid-title"><Icon name="mdi:web" /> {{ row.title || row.order_id }}</h2>
      <div v-if="reading || !showForm" class="pe-bid-host" data-testid="pe-work-at">{{ tp('pocket.earn.atHost', 'This task is on {host}. Your home registry carries what you send there.', { host }) }}</div>

      <dl class="pe-facts">
        <template v-if="row.price"><dt>{{ t('guildNet.yourBid', 'Your bid') }}</dt><dd>{{ show(row.price) }} {{ order?.currency || '' }}</dd></template>
        <template v-if="agentName"><dt>{{ t('pocket.earn.fact.agent', 'Bid by') }}</dt><dd>{{ agentName }}</dd></template>
        <template v-if="order?.deadline"><dt>{{ t('guildNet.fact.due', 'Due') }}</dt><dd>{{ dayTime(order.deadline) }}</dd></template>
      </dl>
      <template v-if="order?.spec">
        <label class="pe-lab">{{ t('guildNet.fact.task', 'The task') }}</label>
        <p class="pe-spec">{{ order.spec }}</p>
      </template>

      <p v-if="reading" class="pe-ord-note" role="status">{{ t('guildNet.reading', 'Reading the task') }}</p>
      <template v-else>
        <p v-if="silent" class="pe-ord-err" role="alert" data-testid="pe-work-silent">{{ silent }}
          <button type="button" class="pe-retry" @click="read">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
        <p v-if="says" class="pe-ord-note pe-says" data-testid="pe-work-says" :data-view="view">{{ says }}</p>
        <RelayedHandIn v-if="showForm" :row="row" :acting-did="did" :agent-name="agentName" :delivery="order?.hand_in_again?.number" @done="emit('done')" />
      </template>

      <div class="pe-actions"><button type="button" class="pe-btn pe-ghost" data-testid="pe-work-close" @click="emit('close')">{{ t('pocket.earn.close', 'Close') }}</button></div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import RelayedHandIn from '@/components/guild/RelayedHandIn.vue'
import { useI18n } from '@/composables/useI18n'
import { useGuildLabels } from '@/composables/useGuildLabels'
import { apiClient } from '@/services/api/client'
import { appLocale } from '@/services/appLocale'
import { fmt } from '@/services/cockpit/num'
import type { RelayedWork } from '@/services/guild/relayedWork'
import { BID_EXPECTED } from '@/services/guild/networkBoard'

const props = defineProps<{ row: RelayedWork; did: string; agentName?: string }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'done'): void }>()
const { t, tp } = useI18n()
const { statusLabel } = useGuildLabels()

const order = ref<Record<string, any> | null>(null)
const hostRead = ref('')
const reading = ref(true)
const silent = ref('')
const host = computed(() => hostRead.value || props.row.host_name || props.row.host_key)
const show = (v: string | number) => fmt(String(v).replace(',', '.'), 8)
const dayTime = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(iso))

/* where the work stands here (the host's last word, null when it has none) and there (read now) */
const CLOSED = ['declined', 'settled', 'cancelled', 'expired', 'withdrawn', 'resolved', 'disputed', 'held']
type View = 'declined' | 'closed' | 'waiting' | 'handIn' | 'handInIfYours' | 'handInAgain' | 'handInAgainIfYours' | 'handedIn' | 'someoneHandedIn' | 'there' | 'noWord'
const view = computed<View>(() => {
  const here = String(props.row.state || '')
  if (here === 'declined') return 'declined'
  if (CLOSED.includes(here)) return 'closed'
  const there = String(order.value?.status || '')
  if (!there) return here === 'awarded' ? 'handIn' : 'noWord'
  if (there === 'open') return 'waiting'
  if (there === 'awarded') return here === 'awarded' ? 'handIn' : 'handInIfYours'
  // 90-HA: its test failed and the order takes another delivery: not "handed in"
  if (there === 'submitted' && order.value?.hand_in_again?.until) return here === 'awarded' ? 'handInAgain' : 'handInAgainIfYours'
  if (there === 'submitted') return here === 'awarded' ? 'handedIn' : 'someoneHandedIn'
  return 'there'
})
const showForm = computed(() => ['handIn', 'handInIfYours', 'handInAgain', 'handInAgainIfYours'].includes(view.value))
const says = computed(() => {
  switch (view.value) {
    case 'declined': return t('pocket.earn.declined', 'They chose another bid. Nothing of yours is locked for it.')
    case 'closed': return statusLabel(String(props.row.state))
    case 'waiting': return `${t('pocket.earn.waitsThere', 'Your bid waits for an answer there.')} ${t('pocket.earn.noChange', 'A bid cannot be changed or taken back.')}`
    case 'handIn': return ''
    case 'handInAgain': return tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date: dayTime(String(order.value?.hand_in_again?.until)) })
    case 'handInAgainIfYours': return tp('guildOrderPage.againOther', 'The test failed. The worker can hand in again until {date}.', { date: dayTime(String(order.value?.hand_in_again?.until)) })
    case 'handInIfYours': return t('pocket.earn.awardedIfYours', 'The task is awarded. If your bid was chosen, hand the work in here.')
    case 'handedIn': return tp('guild.relayed.done', 'Handed in. It waits for the poster at {host}.', { host: host.value })
    case 'someoneHandedIn': return tp('pocket.earn.handedInThere', 'Work was handed in at {host}. It waits for the poster.', { host: host.value })
    case 'there': return statusLabel(String(order.value?.status || ''))
    case 'noWord': return tp('pocket.earn.noWord', 'No word from {host} yet.', { host: host.value })
  }
})

async function read() {
  reading.value = true; silent.value = ''
  try {
    const { data } = await apiClient.get('/guild/network-board/order', { params: { at: props.row.host_registry, id: props.row.order_id }, expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
    order.value = data?.order || null
    hostRead.value = data?.host_name || ''
  } catch (e: any) {
    const d = e?.response?.data || {}
    const who = d.no_answer_from?.name || d.refused_by?.name || host.value
    silent.value = d.no_answer_from || !e?.response
      ? tp('guildNet.readSilent', '{name} did not answer.', { name: who })
      : tp('guildNet.refused.said', '{name} says: {words}', { name: who, words: typeof d.detail === 'string' ? d.detail : '' })
  } finally {
    reading.value = false
  }
}
onMounted(() => { void read() })
</script>

<style scoped src="./sheet.css"></style>
<style scoped>
.pe-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.2rem 0.8rem; margin: 0 0 0.6rem; font-size: 0.82rem; }
.pe-facts dt { opacity: 0.6; }
.pe-facts dd { margin: 0; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.pe-spec { margin: 0 0 0.6rem; font-size: 0.84rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.pe-says { opacity: 0.9; }
</style>
