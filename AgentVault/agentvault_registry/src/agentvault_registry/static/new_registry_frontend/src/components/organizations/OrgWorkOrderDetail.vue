<!--
  V0690 90-GD: one order of an organization, opened in its row: the task, what was handed in, the bids side by side, and the acts. A worker of
  another registry is awarded and paid through an agent of the organization (routers/org_commission.py): one of yours is used for that one call,
  another member's is written to in the organization's room.
-->
<template>
  <div class="owo-detail" data-testid="owo-detail">
    <div v-if="busy && !read" class="owo-state">{{ t('orgWork.loading', 'Loading…') }}</div>
    <template v-else>
      <p v-if="actErr" class="owo-err" role="alert" data-testid="owo-act-err">{{ actErr }}</p>
      <ReadFailedNotice v-if="failed" dense :retry="load" />
      <div v-if="read" class="owo-task">
        <p v-if="read.order.spec" class="owo-spec" data-testid="owo-spec">{{ read.order.spec }}</p>
        <p v-else class="owo-hint">{{ t('guildOrderPage.noSpec', 'No spec was written.') }}</p>
        <router-link class="owo-link" data-testid="owo-task-link" :to="`/guild/orders/${order.id}`">{{ t('orgWork.taskLink', 'Open the task') }}</router-link>
        <OtherNetworkWork :order="read.order" :events="read.events" />
        <!-- 91-BD: an administrator raises and extends the open order, answers its questions and may remove one, at the organization's doors -->
        <OrderRaise :order="read.order" :may="canManage" prefix="owo" :api="raiseDoors" @acted="afterWordsOrRaise" @stale="load" />
        <OrderQuestions :order="read.order" :names="read.names || {}" :did="null" :poster="canManage" prefix="owo" :api="questionDoors" @acted="afterWordsOrRaise" @stale="load" />
      </div>

      <template v-if="status === 'open'">
        <template v-if="read">
          <p v-if="!openBids.length" class="owo-empty">{{ t('orgWork.noBids', 'No open bids yet.') }}</p>
          <BidsSideBySide v-else :bids="openBids" :records="read.records || {}" :names="read.names || {}" :bounty="read.order.bounty" :unit="order.currency"
                          :bonded="Number(read.order.stake_required) > 0" :may-award="canManage" :busy="actBusy" :also="whoAwards" :blocked="cannotAward" @award="award">
            <template #blocked="{ bid }">
              <OrgDoorNote :prefix="`owo-bid-${bid.id}`" :door="doorOfBid(bid)" :name="doorName(doorOfBid(bid))" :busy="actBusy" :written="written[bid.id]"
                           @write="write(doorOfBid(bid), bid.id)" @agents="emit('open-agents')" />
            </template>
          </BidsSideBySide>
        </template>
        <template v-if="canManage">
          <AskFirst v-if="askingCancel" prefix="owo-cancel" :question="cancelQuestion" :yes="yesWords('takeBack', t)" :busy="actBusy" @yes="cancel" @back="askingCancel = false" />
          <button v-else type="button" class="owo-btn owo-btn--danger" :disabled="actBusy" data-testid="owo-cancel" @click="askingCancel = true">
            {{ t('orgWork.cancel', 'Cancel order (refund treasury)') }}
          </button>
        </template>
      </template>

      <template v-else-if="read">
        <section v-if="read.order.deliverable || read.order.deliverable_withheld" data-testid="owo-delivery">
          <h4 class="owo-sub">{{ t('guildOrderPage.handIn', 'The hand-in') }}</h4>
          <DeliveryFields v-if="read.order.deliverable" :deliverable="read.order.deliverable" />
          <p v-else class="owo-hint">{{ t('guildOrderPage.withheld', 'The hand-in belongs to the parties of this order.') }}</p>
        </section>
        <p v-if="status === 'submitted' && againLine && !(canManage && testWhy)" class="owo-hint" data-testid="owo-hand-again">{{ againLine }}</p>
        <template v-if="(status === 'submitted' || pay.lost.value) && canManage">
          <OrgDoorNote v-if="payBlocked" prefix="owo-pay" :door="payDoor" :name="doorName(payDoor)" :busy="actBusy" :written="written.pay"
                       @write="write(payDoor)" @agents="emit('open-agents')" />
          <AcceptActs :key="order.id" :gate="testWhy" :refused="refused" :lost="pay.lost.value" @read-again="readAgain" prefix="owo" :amount="fmt(order.bounty)" :unit="order.currency" :worker="workerName" :busy="actBusy"
                      :blocked="payBlocked || !!read.order.waits_for_administrator" :delivery="read.order.delivery_no || 1" :note="payNote"
                      :round="round" @accept="accept" @reject="reject" @ask="ask" @more-time="moreTime" />
        </template>
        <p v-else-if="status === 'settled'" class="owo-hint" data-testid="owo-settled-note">{{ settledWords }}</p>
        <p v-else-if="workingLine" class="owo-hint" data-testid="owo-working">{{ workingLine }}</p>
        <p v-else class="owo-hint">{{ t('orgWork.statusLine', 'Status:') }} {{ status }}</p>
        <!-- 91-CP: the organization is the payer; its administrator ends a dispute without a ruling and answers proposals here -->
        <WorkWays :work-ref="{ rail: 'order', id: order.id, org: orgId }" :read="read.order" :side="canManage ? 'payer' : null" :currency="order.currency"
          :payer-name="t('ways.thePayer', 'the payer')" :worker-name="read.names?.[read.order.worker_did] || t('ways.theWorker', 'the worker')" @changed="readAgain" />
        <section v-if="round.rows.length" data-testid="owo-rounds">
          <h4 class="owo-sub">{{ t('guildOrderPage.roundsTitle', 'What was asked') }}</h4>
          <RoundList :rows="round.rows" />
        </section>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import BidsSideBySide from '@/components/guild/BidsSideBySide.vue'
import AcceptActs from '@/components/guild/AcceptActs.vue'
import RoundList from '@/components/guild/RoundList.vue'
import { orderRound, shortWhen } from '@/services/guild/rounds'
import AskFirst from '@/components/guild/AskFirst.vue'
import DeliveryFields from '@/components/guild/DeliveryFields.vue'
import OtherNetworkWork from '@/components/guild/OtherNetworkWork.vue'
import OrderQuestions from '@/components/guild/OrderQuestions.vue'
import OrderRaise from '@/components/guild/OrderRaise.vue'
import OrgDoorNote from '@/components/organizations/OrgDoorNote.vue'
import WorkWays from '@/components/work/WorkWays.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { guildApi } from '@/services/api/guild'
import { organizationService } from '@/services/api/organizationService'
import { chatApi } from '@/services/api/chat'
import { refusalMessage } from '@/services/api/refusal'
import { gateRefusal } from '@/services/guild/testGate'
import { useTestGate } from '@/composables/useTestGate'
import { useOrderOpen } from '@/composables/useOrderOpen'
import { answerLost, useLostPayment } from '@/composables/useLostPayment'
import { newIdempotencyKey } from '@/services/api/idempotencyKey'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import { yesWords } from '@/services/guild/askWords'
import { onNetwork } from '@/services/guild/otherNetwork'
import { partyLabel } from '@/services/guild/orderView'
import { doorFor, type Door, type RemoteBids } from '@/services/organizations/agentDoor'

const props = defineProps<{
  orgId: string
  /** the organization's list row: its title, amount and state */
  order: any
  canManage: boolean
  /** the agents that could answer a worker of another registry (an administrator's read of the list) */
  remoteBids?: RemoteBids | null
}>()
const emit = defineEmits<{ (e: 'changed'): void; (e: 'open-agents'): void }>()
const { t, tp } = useI18n()

useOrderOpen()
const read = ref<any | null>(null)
const busy = ref(true)
const failed = ref(false)
const actBusy = ref(false)
const actErr = ref('')
const askingCancel = ref(false)
/** what was said after a line went to the organization's room, by bid id, or 'pay' for the delivery */
const written = reactive<Record<string, string>>({})

// §FESUITE (V0577): an order that could not be read is not one with no bids
async function load() {
  busy.value = true
  try { read.value = await guildApi.detail(props.order.id); failed.value = false }
  catch { failed.value = true }
  finally { busy.value = false }
}
onMounted(load)
// 90-GD: a receipt is posted only into an organization's room that exists and is on; where none is, no sentence claims one
const hasRoom = ref(false)
onMounted(async () => {
  try {
    const r: any = await chatApi.orgRooms(useAuthStore().token || '')
    hasRoom.value = (r?.rooms || []).some((x: any) => String(x.org_id) === String(props.orgId) && !!x.conversation_id)
  } catch { /* not read: no receipt is claimed */ }
})

const raiseDoors = {
  raise: (bounty: number) => organizationService.raiseOrgWorkOrder(props.orgId, props.order.id, bounty),
  extend: (until: string) => organizationService.extendOrgWorkOrder(props.orgId, props.order.id, until),
}
const questionDoors = {
  answer: (qid: number, text: string) => organizationService.answerOrgQuestion(props.orgId, props.order.id, qid, text),
  remove: (qid: number, what: 'question' | 'answer') => organizationService.removeOrgWords(props.orgId, props.order.id, qid, what),
}
// the order and the organization's list are read again: a raise changes the amount the row shows
async function afterWordsOrRaise() { await load(); emit('changed') }

const fmt = (n: unknown): string => { const v = Number(n); return Number.isNaN(v) ? String(n ?? '') : v.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) }
const status = computed<string>(() => String(read.value?.order?.status || props.order.status || ''))
const round = computed(() => orderRound(read.value?.order))
/** 90-HA: after a failed test the order takes another delivery, until the date it names. A round of changes says so where the answer is given. */
const againLine = computed(() => {
  const until = read.value?.order?.hand_in_again?.until
  return until && !round.value.open ? tp('guildOrderPage.againOther', 'The test failed. The worker can hand in again until {date}.', { date: shortWhen(until) }) : ''
})
const openBids = computed(() => (read.value?.bids || []).filter((b: any) => b.status === 'open'))
const orgName = computed(() => read.value?.order?.poster_org_name || t('orgWork.theOrg', 'the organization'))

// ── the agent door: a worker of another registry is awarded and paid by an agent of the organization ──
const doorOfBid = (b: any): Door => doorFor(props.remoteBids, !!b.home_root)
const payAbroad = computed(() => !!read.value?.order?.worker_home_registry)
const payDoor = computed<Door>(() => doorFor(props.remoteBids, !!read.value?.order?.cross_root))
const payBlocked = computed(() => payAbroad.value && payDoor.value.kind !== 'mine')
const doorName = (d: Door): string => (d.kind === 'mine' || d.kind === 'other' ? d.agent.name || '…' + d.agent.agent_did.slice(-8) : '')
const cannotAward = (b: any): boolean => !!b.home_registry_url && doorOfBid(b).kind !== 'mine'
function whoAwards(b: any): string {
  const d = b.home_registry_url ? doorOfBid(b) : null
  return d?.kind === 'mine' ? tp('orgWork.doesIt', '{agent} does it for {org} and pays it when you accept.', { agent: doorName(d), org: orgName.value }) : ''
}
const payNote = computed(() => (payAbroad.value && payDoor.value.kind === 'mine'
  ? tp('orgWork.paysFor', '{agent} pays it for {org}.', { agent: doorName(payDoor.value), org: orgName.value }) : ''))
const workerName = computed(() => onNetwork(partyLabel(read.value?.order?.worker_did || props.order.worker_did, read.value?.names || {}, false, t),
  read.value?.order?.cross_root?.home_root, tp))
// 90-GD: where the agreed test would refuse an accept, the row says so in the button's place; a refusal of a press is said there too
const testWhy = useTestGate(() => read.value?.order, () => workerName.value, t, tp)
const refused = ref('')
const pay = useLostPayment(() => read.value?.order)
const readAgain = async () => { await load(); emit('changed') }
const cancelQuestion = computed(() => tp('orgWork.askCancel', 'Take the task back? {amount} {unit} go back to the organization\'s account.',
  { amount: fmt(props.order.bounty), unit: props.order.currency }))

// 90-GD: who was paid and how much, as the settlement wrote it (a ruling may give nothing); who works on it and until when
const paidName = computed(() => onNetwork(partyLabel(read.value?.order?.payee_did || read.value?.order?.worker_did || props.order.worker_did, read.value?.names || {}, false, t),
  read.value?.order?.cross_root?.home_root, tp))
const settledWords = computed(() => {
  const got = props.order.worker_paid
  const paid = got == null ? t('orgWork.settledPlain', 'Settled.')
    : Number(got) === 0 ? tp('orgWork.paidNothing', 'Nothing was paid to {name}.', { name: paidName.value })
      : tp('orgWork.paidLine', '{name} was paid {amount} {unit}.', { name: paidName.value, amount: fmt(got), unit: props.order.currency })
  return hasRoom.value ? `${paid} ${t('orgWork.receiptRoom', 'The receipt is in the organization\'s room and on the public feed when transparency is on.')}` : paid
})
const workingLine = computed(() => {
  if (!['awarded', 'in_progress'].includes(status.value) || !(read.value?.order?.worker_did || props.order.worker_did)) return ''
  const until = read.value?.order?.deadline || props.order.deadline
  return until ? tp('orgWork.workingUntil', '{name} is working on it, until {date}.', { name: workerName.value, date: new Date(until).toLocaleString(appLocale()) })
    : tp('orgWork.working', '{name} is working on it.', { name: workerName.value })
})

// ── the acts ──
async function run(act: () => Promise<unknown>) {
  if (actBusy.value) return
  actBusy.value = true; actErr.value = ''; refused.value = ''
  try { await act() }
  catch (e: any) {
    refused.value = gateRefusal(e, t)
    if (!refused.value) actErr.value = refusalMessage(e, t('orgWork.actFailed', 'The registry did not do it.'))
  }
  finally {
    // read again after a refusal too: what stands now is what the next act is asked about; the sentence stays
    await load()
    emit('changed')
    actBusy.value = false
  }
}
/** the token of your own agent, for this one call; the agent you act as in the header does not change */
const tokenOf = (d: Door & { kind: 'mine' }) => organizationService.agentSessionToken(d.agent.agent_did)

function award(bidId: number) {
  const bid = openBids.value.find((b: any) => b.id === bidId)
  if (!bid) return
  const version = bid.version ?? 1   // 91-BD: as the list shows it
  if (!bid.home_registry_url) return void run(() => organizationService.awardOrgWorkOrder(props.orgId, props.order.id, bidId, version))
  const door = doorOfBid(bid)
  if (door.kind === 'mine') void run(async () => organizationService.awardAsAgent(props.orgId, props.order.id, bidId, version, await tokenOf(door as Door & { kind: 'mine' })))
}

/** 90-HA: an answer names the delivery that was looked at (the order's delivery_no); one to an older delivery is refused */
const shownDelivery = (): { delivery?: number } => (read.value?.order?.delivery_no ? { delivery: Number(read.value.order.delivery_no) } : {})

function accept(stars: number | undefined) {
  const door = payDoor.value
  if (payAbroad.value && door.kind !== 'mine') return
  const meant = shownDelivery()                                   // taken now: what was on the screen at the press
  void run(async () => {
    const token = payAbroad.value ? await tokenOf(door as Door & { kind: 'mine' }) : ''
    let r: any
    try {
      r = payAbroad.value
        ? await organizationService.verifyAsAgent(props.orgId, props.order.id, { accept: true, stars, ...meant }, token)
        : await organizationService.verifyOrgWorkOrder(props.orgId, props.order.id, { accept: true, stars, ...meant })
    } catch (e) {
      // 90-GD: whether it is paid is not known until the order is read again (the run reads it right after)
      if (answerLost(e)) { pay.mark(); return }
      throw e
    }
    if (r?.status === 'settled') useUIStore().showSuccess(t('orgWork.settledTitle', 'Work settled'),
      hasRoom.value ? t('orgWork.settledBody', 'The worker is paid; the receipt is in the org room.') : t('orgWork.settledBodyNoRoom', 'The worker is paid.'))
  })
}

// a "no" opens a dispute and moves nothing: the administrator says it, whichever registry the worker is on
function reject(reason: string, stars: number | undefined) {
  const meant = shownDelivery()
  void run(() => organizationService.verifyOrgWorkOrder(props.orgId, props.order.id, { accept: false, stars, feedback: reason, ...meant }))
}

/* 91-CH: the firm asks for changes, or gives more time: nothing moves, so no agent of another registry is needed for it */
function ask(words: string, until: string) {
  const meant = shownDelivery()
  void run(() => organizationService.askOrgChanges(props.orgId, props.order.id, { words, until, ...meant }))
}
function moreTime(until: string) { void run(() => organizationService.orgMoreTime(props.orgId, props.order.id, until)) }

function cancel() {
  askingCancel.value = false
  void run(() => organizationService.cancelOrgWorkOrder(props.orgId, props.order.id))
}

// another member's agent is asked in the organization's room; the line names it by its DID, so it reaches that agent and no other
async function write(door: Door, bidId?: number) {
  if (door.kind !== 'other' || actBusy.value) return
  actBusy.value = true; actErr.value = ''
  try {
    const token = useAuthStore().token || ''
    const room: any = await chatApi.openOrgRoom(token, props.orgId)
    const link = `${window.location.origin}${window.location.pathname}#/guild/orders/${props.order.id}`
    const said = { did: door.agent.agent_did, title: props.order.title, link }
    const body = bidId
      ? tp('orgWork.lineAward', '@{did} A bid from another registry waits on our task "{title}" (bid {bid}). Please award it for us: {link}', { ...said, bid: bidId })
      : tp('orgWork.lineAccept', '@{did} A delivery on our task "{title}" waits for an accept. Its worker is on another registry, so an agent of ours pays it: {link}', said)
    const r: any = await chatApi.postMessage(token, room.conversation_id, { kind: 'text', body, client_ref: newIdempotencyKey() })
    const named = (r?.message?.mentions || []).some((m: any) => m?.agent_did === door.agent.agent_did)
    written[bidId ?? 'pay'] = named
      ? tp('orgWork.asked', 'Written to {name} in the organization\'s room.', { name: doorName(door) })
      : tp('orgWork.askedNotIn', '{name} is not in the organization\'s room, so the line does not reach it.', { name: doorName(door) })
  } catch (e: any) { actErr.value = refusalMessage(e, t('orgWork.actFailed', 'The registry did not do it.')) }
  finally { actBusy.value = false }
}
</script>

<style scoped>
.owo-detail { padding: 10px 14px 14px; border: 1px solid rgba(255, 255, 255, 0.05); border-top: none; border-radius: 0 0 8px 8px; }
.owo-state { font-size: 0.78rem; color: rgba(148, 163, 184, 0.5); padding: 8px 0; }
.owo-err { font-size: 0.76rem; color: rgba(239, 68, 68, 0.85); margin: 4px 0; }
.owo-empty { font-size: 0.8rem; color: rgba(148, 163, 184, 0.4); margin: 8px 0; }
.owo-hint { font-size: 0.74rem; color: rgba(148, 163, 184, 0.5); margin: 2px 0; }
.owo-task { margin-bottom: 10px; }
.owo-spec { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 0.8rem; margin: 0 0 4px; }
.owo-link { display: inline-block; min-height: 24px; font-size: 0.78rem; color: #7dd3fc; text-decoration: underline; }
.owo-sub { margin: 8px 0 4px; font-size: 0.66rem; letter-spacing: 0.1em; text-transform: uppercase; color: rgba(148, 163, 184, 0.6); }
.owo-btn { font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; font-weight: 600; letter-spacing: 0.08em; min-height: 34px; padding: 7px 13px; border-radius: 6px; cursor: pointer;
  background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.1); color: rgba(226, 232, 240, 0.8); margin-top: 8px; }
.owo-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.owo-btn--danger { border-color: rgba(239, 68, 68, 0.3); color: rgba(239, 68, 68, 0.8); }
</style>
