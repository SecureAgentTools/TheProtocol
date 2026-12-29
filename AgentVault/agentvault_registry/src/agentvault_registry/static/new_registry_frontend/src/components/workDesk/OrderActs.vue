<!--
  V0690 90-GD (G12): an order's own acts in the desk's side pane, the guild board and the work view: award, hand in, accept or reject, take back. The parts and the questions are the
  order page's (BidsSideBySide, AcceptActs, AskFirst, services/guildActions). The acting agent acts; where another agent of mine is the side that
  has something to do, the pane says which one to act as.
-->
<template>
  <section v-if="shown" class="oa" data-testid="wdp-order-acts">
    <h3 class="oa-k">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>

    <BidsSideBySide v-if="offered('award')" :bids="openBids" :records="read.records || {}" :names="names" :bounty="order.bounty" :unit="order.currency"
                    :bonded="Number(order.stake_required) > 0" :may-award="true" :busy="busy" @award="award" />

    <p v-if="againLine" class="oa-mute" data-testid="wdp-hand-again">{{ againLine }}</p>

    <div v-if="offered('submit')" class="oa-form">
      <textarea v-model="text" class="oa-in" rows="3" data-testid="wdp-submit-text" :aria-label="t('guildOrderPage.deliverable', 'Describe or link the deliverable')"
                :placeholder="t('guildOrderPage.deliverable', 'Describe or link the deliverable')" />
      <button type="button" class="oa-btn oa-go" data-testid="wdp-submit" :disabled="busy" @click="submit">{{ t('guildOrderPage.submit', 'Hand in the work') }}</button>
    </div>

    <AcceptActs v-if="offered('verify')" :key="order.id" prefix="wdp" :amount="fmt(order.bounty)" :unit="order.currency" :worker="worker" :busy="busy"
                :blocked="!!order.waits_for_administrator" :delivery="order.delivery_no || 1" @accept="(n) => verify(true, n)" @reject="(why, n) => verify(false, n, why)" />

    <template v-if="offered('cancel')">
      <AskFirst v-if="takingBack" prefix="wdp" :question="askTakeBack(fmt(order.bounty), order.currency, tp)" :yes="yesWords('takeBack', t)" :busy="busy"
                @yes="takeBack" @back="takingBack = false" />
      <button v-else type="button" class="oa-btn oa-danger" data-testid="wdp-take-back" :disabled="busy" @click="takingBack = true">{{ t('guildOrderPage.takeBack', 'Take the task back') }}</button>
    </template>

    <p v-if="actAs" class="oa-mute" data-testid="wdp-order-act-as">{{ actAs }}</p>
    <p v-if="error" class="oa-error" role="alert" data-testid="wdp-order-act-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { refusalMessage, isConflict } from '@/services/api/refusal'
import { appLocale } from '@/services/appLocale'
import { actionsFor, type GuildActionOffer } from '@/services/guildActions'
import { myParties } from '@/services/ownerParties'
import { onNetwork } from '@/services/guild/otherNetwork'
import { verifyFeedback } from '@/services/guild/rejectReason'
import { askTakeBack, yesWords } from '@/services/guild/askWords'
import { fmt } from '@/services/cockpit/num'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import AcceptActs from '@/components/guild/AcceptActs.vue'
import AskFirst from '@/components/guild/AskFirst.vue'
import BidsSideBySide from '@/components/guild/BidsSideBySide.vue'

const props = defineProps<{
  /** the order's own read (guildApi.detail) */
  read: any
  /** a party's name by its DID, from the pane */
  nameOf: (did: string | null | undefined) => string
  /** the page already says which of my agents acts on this order */
  noActAs?: boolean
}>()
const emit = defineEmits<{ (e: 'acted'): void; (e: 'stale'): void }>()
const { t, tp } = useI18n()
const auth = useAuthStore() as any

const order = computed(() => props.read?.order || {})
const myDid = computed<string | null>(() => auth?.activeAgent?.did || null)
const openBids = computed<any[]>(() => (props.read?.bids || []).filter((b: any) => b.status === 'open'))
const names = computed(() => props.read?.names || {})
const gate = computed(() => actionsFor(props.read?.order ? { ...props.read.order, bid_count: openBids.value.length } : null, myDid.value))
const offered = (k: GuildActionOffer['key']) => gate.value.actions.some((a) => a.key === k)
const worker = computed(() => onNetwork(props.nameOf(order.value.worker_did), order.value.cross_root?.home_root, tp))

/** Another agent of mine is the side that has something to do: its name, and what it does there. */
const actAs = computed(() => {
  if (props.noActAs) return ''
  const status = String(order.value.status || '')
  const other = (role: 'poster' | 'worker') => myParties(props.read?.order).find((p) => p.role === role && p.via === 'agent' && p.agent_did !== myDid.value)
  const poster = ['open', 'submitted', 'delivered'].includes(status) ? other('poster') : undefined
  if (poster && !offered('award') && !offered('verify') && !offered('cancel')) {
    return tp('guildDesk.detail.actAsPoster', 'Act as {name} to decide on this task.', { name: poster.name || props.nameOf(poster.agent_did) })
  }
  const doer = ['awarded', 'in_progress'].includes(status) || order.value.hand_in_again ? other('worker') : undefined
  if (doer && !offered('submit')) return tp('guildDesk.detail.actAsWorker', 'Act as {name} to hand in the work.', { name: doer.name || props.nameOf(doer.agent_did) })
  return ''
})
/** 90-HA: after a failed test the order takes another delivery, until the date the order names. */
const againLine = computed(() => {
  const until = order.value.hand_in_again?.until
  if (!until) return ''
  const date = new Date(until).toLocaleString(appLocale())
  return offered('submit') ? tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date })
    : tp('guildOrderPage.againOther', 'The test failed. The worker can hand in again until {date}.', { date })
})
const shown = computed(() => offered('award') || offered('submit') || offered('verify') || offered('cancel') || !!actAs.value || !!error.value)

const busy = ref(false)
const error = ref('')
const text = ref('')
const takingBack = ref(false)

async function run(fn: () => Promise<unknown>, done: string) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await fn()
    ;(useUIStore() as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), done)
    takingBack.value = false
    text.value = ''
    emit('acted')
  } catch (e: any) {
    error.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
    if (isConflict(e)) emit('stale')      // 90-HA: what lies there now is read again; the sentence stays
  } finally { busy.value = false }
}
const award = (bidId: number) => run(() => guildApi.award(order.value.id, bidId), t('guildOrderPage.awarded', 'Bid awarded'))
const takeBack = () => run(() => guildApi.cancel(order.value.id), t('guildOrderPage.cancelled', 'Cancelled and refunded'))
const verify = (accept: boolean, stars?: number, reason = '') => run(() => guildApi.verify(order.value.id, accept, stars, verifyFeedback(accept, reason), order.value.delivery_no),
  accept ? t('guildOrderPage.paidOk', 'Accepted: the worker is paid') : t('guildOrderPage.toDispute', 'Sent into a dispute'))
function submit() {
  const words = text.value.trim()
  if (!words) { error.value = t('guildOrderPage.needDeliverable', 'Describe the deliverable first.'); return }
  void run(() => guildApi.submitWork(order.value.id, { text: words }, order.value.hand_in_again?.number), t('guildOrderPage.handedIn', 'Work handed in'))
}
</script>

<style scoped>
.oa { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.oa-k { margin: 0; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--nc-text-muted, #8b97a8); }
.oa-form { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; }
.oa-in { width: 100%; box-sizing: border-box; padding: 8px 12px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .16); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.oa-btn { align-self: flex-start; min-height: 34px; padding: 4px 16px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .3); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.oa-go { border-color: var(--nc-primary, #00d2d2); color: var(--nc-primary, #00d2d2); font-weight: 600; }
.oa-danger { border-color: rgba(220, 80, 80, .5); }
.oa-btn:disabled { opacity: .5; cursor: default; }
.oa-mute { margin: 0; color: var(--nc-text-muted, #8b97a8); }
.oa-error { margin: 0; color: var(--nc-danger, #e05d5d); }
</style>
