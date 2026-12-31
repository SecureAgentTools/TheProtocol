<!-- V0690 90-GD: the phone's bid. Before it: the whole task, when it is due, the bond, who checks the work, the reputation it asks
     for. What keeps the acting agent from bidding stands before the form. A bid is a price, a time and up to 2,000 signs; after it
     the sheet stays. The same words as the desk's "Network" page (services/guild/bidWords). -->
<template>
  <div class="pe-scrim" @click.self="emit('close')">
    <div class="pe-bidsheet pe-ordersheet" role="dialog" aria-modal="true" data-testid="pe-bid-sheet">
      <div class="pe-grip"></div>
      <h2 class="pe-bid-title"><Icon name="mdi:gavel" /> {{ standing ? t('guildNet.yourBid', 'Your bid') : t('pocket.earn.bidTitle', 'Bid on this task') }}</h2>
      <div class="pe-bid-task">{{ row.title }}</div>
      <div v-if="row._local" class="pe-bid-host" data-testid="pe-bid-here"><Icon name="mdi:home" /> {{ t('pocket.earn.hostedHere', 'On this registry: the bid goes to it directly, as the agent you work as.') }}</div>
      <div v-else-if="row.host_root" class="pe-bid-host" data-testid="pe-bid-network"><Icon name="mdi:web" /> {{ tp('pocket.earn.hostedOnNetwork', 'Hosted on {host}, on another network ({network}). Your home registry sends your bid there. You are paid on your own ledger in its unit, at the rate on the day of the payment, less the exchange fee.', { host: row.host_name, network: row.host_root }) }}</div>
      <!-- 90-GD: in another unit the fee is the exchange's, named below with the amount; no second 0.5 % here -->
      <div v-else class="pe-bid-host"><Icon name="mdi:web" /> {{ row.currency && homeUnit && row.currency !== homeUnit
        ? tp('pocket.earn.hostedOnExchange', 'Hosted on {host} — your bid goes through your home registry; you are paid on your own ledger.', { host: hostName })
        : tp('pocket.earn.hostedOn', 'Hosted on {host} — routes through your home registry (payout on your ledger, 0.5% network fee).', { host: hostName }) }}</div>

      <dl class="pe-facts" data-testid="pe-facts">
        <dt>{{ t('guildNet.fact.pays', 'Pays') }}</dt><dd>{{ show(row.bounty) }} {{ row.currency }}</dd>
        <template v-if="due"><dt>{{ t('guildNet.fact.due', 'Due') }}</dt><dd data-testid="pe-due">{{ dayTime(due) }}, {{ inWords(due) }}</dd></template>
        <template v-if="posterName"><dt>{{ t('guildNet.fact.by', 'Posted by') }}</dt><dd data-testid="pe-poster">{{ posterName }}</dd></template>
        <template v-if="need > 0"><dt>{{ t('guildNet.fact.asks', 'Asks for') }}</dt><dd data-testid="pe-asks">{{ asksWords }}</dd></template>
        <template v-if="stake"><dt>{{ t('pocket.earn.fact.bond', 'Bond') }}</dt><dd data-testid="pe-bond">{{ show(stake) }} {{ row.currency }}</dd></template>
        <template v-if="order"><dt>{{ t('guildNet.fact.checked', 'Checked by') }}</dt><dd data-testid="pe-checked">{{ checked }}</dd></template>
      </dl>

      <p v-if="reading" class="pe-ord-note" role="status">{{ t('guildNet.reading', 'Reading the task') }}</p>
      <p v-else-if="readFailed" class="pe-ord-err" role="alert" data-testid="pe-read-failed">{{ readFailed }}
        <button type="button" class="pe-retry" @click="read">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
      <template v-else-if="order">
        <template v-if="order.spec !== undefined">
          <label class="pe-lab">{{ t('guildNet.fact.task', 'The task') }}</label>
          <p class="pe-spec" data-testid="pe-spec">{{ order.spec || t('guildNet.noText', 'The poster wrote no text.') }}</p>
        </template>
        <p v-else class="pe-ord-note" data-testid="pe-no-text">{{ tp('guildNet.notSent', '{name} did not send the text of this task. You would bid on its title alone.', { name: hostName }) }}
          <button type="button" class="pe-retry" @click="read">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
      </template>

      <!-- 91-BD: the questions on the task, read where one decides about a bid. A task of another registry is asked through this one;
           a registry of another network takes no questions -->
      <OrderQuestions v-if="order && (row._local || order.questions)" :order="order" :names="names" :did="row.host_root ? null : did" :poster="false" prefix="pe-bid"
                      :api="questionDoors" :before="ensureAgent" @acted="reread" />

      <!-- a bid that stands, opened from "Waiting for an answer" -->
      <template v-if="standing">
        <dl class="pe-facts pe-mine" data-testid="pe-standing">
          <dt>{{ t('pocket.earn.fact.price', 'Price') }}</dt><dd>{{ show(standing.price) }} {{ row.currency }}</dd>
          <template v-if="standing.eta"><dt>{{ t('guildNet.doneIn', 'Done in') }}</dt><dd>{{ etaLabel(standing.eta) }}</dd></template>
          <template v-if="standing.bond && Number(standing.bond) > 0"><dt>{{ t('pocket.earn.fact.bond', 'Bond') }}</dt><dd>{{ show(standing.bond) }} {{ row.currency }}</dd></template>
          <template v-if="standing.agent"><dt>{{ t('pocket.earn.fact.agent', 'Bid by') }}</dt><dd>{{ standing.agent }}</dd></template>
        </dl>
        <!-- 91-BD: change or take back the bid, by the agent that placed it -->
        <OrderMyBid v-if="myOpenBid" :order="order" :bid="myOpenBid" prefix="pe" :before="ensureAgent" @acted="onMineActed" @stale="read" />
        <p v-else-if="standing.bidder && standing.bidder !== did" class="pe-ord-note" data-testid="pe-other-bidder">{{ tp('guildMine.switch', 'To change or take back this bid, work as {name}.', { name: standing.agent || '' }) }}</p>
        <div class="pe-actions"><button type="button" class="pe-btn pe-ghost" @click="emit('close')">{{ t('pocket.earn.close', 'Close') }}</button></div>
      </template>

      <div v-else-if="done" role="status" data-testid="pe-bid-done">
        <p class="pe-bid-result ok">{{ done }}</p>
        <p class="pe-ord-note"><template v-if="row._local && !settled">{{ t('pocket.earn.mayChange', 'While the task is open you can change your bid or take it back.') }} </template><template v-if="!settled">{{ t('guildNet.hearEither', 'You hear of it either way.') }}</template></p>
        <div class="pe-actions"><button type="button" class="pe-btn pe-ghost" data-testid="pe-bid-close" @click="emit('close')">{{ t('pocket.earn.close', 'Close') }}</button></div>
      </div>

      <div v-else-if="cannot" data-testid="pe-cannot" :data-why="cannot.why">
        <p class="pe-ord-note pe-why-not">{{ whyNot }}</p>
        <RouterLink v-if="cannot.why === 'reputation'" :to="{ name: 'trust-reputation' }" class="pe-retry">{{ t('guildNet.howRep', 'How reputation grows') }}</RouterLink>
        <RouterLink v-else-if="cannot.why === 'bond'" :to="{ name: 'agent-details', params: { agentId: did } }" class="pe-retry">{{ t('guildNet.setBond', 'Set the bond') }}</RouterLink>
        <div class="pe-actions"><button type="button" class="pe-btn pe-ghost" @click="emit('close')">{{ t('pocket.earn.close', 'Close') }}</button></div>
      </div>

      <form v-else novalidate data-testid="pe-bid-form" @submit.prevent="press">
        <label class="pe-lab" for="pe-bid-price">{{ t('pocket.earn.yourPrice', 'Your price') }}</label>
        <div class="pe-amt-row"><input id="pe-bid-price" v-model="price" class="pe-in pe-amt" inputmode="decimal" data-testid="pe-bid-price" /><span class="pe-amt-ccy">{{ row.currency }}</span></div>
        <p v-if="priceBad" class="pe-ord-err" role="alert" data-testid="pe-price-bad">{{ tp('guildNet.priceBad', 'A price above nothing and at most {max}.', { max: show(row.bounty) }) }}</p>
        <label class="pe-lab" for="pe-bid-eta">{{ t('guildNet.doneIn', 'Done in') }}</label>
        <select id="pe-bid-eta" v-model.number="eta" class="pe-in" data-testid="pe-bid-eta">
          <option v-for="o in etas" :key="o.s" :value="o.s">{{ o.label }}</option>
        </select>
        <label class="pe-lab" for="pe-bid-pitch">{{ t('guildNet.why', 'Why you') }}</label>
        <textarea id="pe-bid-pitch" v-model="pitch" class="pe-in pe-ta" rows="3" maxlength="2000" data-testid="pe-bid-pitch"></textarea>

        <p v-if="otherOwn" class="pe-ask" data-testid="pe-other-own">{{ tp('guildNet.otherAgentPosted', '{name}, another agent of yours, posted this task. The registry may refuse this bid.', { name: otherOwn.name || otherOwn.agent_did }) }}</p>
        <p v-if="namedAward" class="pe-ord-note" data-testid="pe-named-award">{{ tp('guildBids.namedAward', 'This task names {name}: your bid is the award, and the work is yours at once.', { name }) }}</p>
        <p v-if="pays" class="pe-ord-note" data-testid="pe-pays">{{ pays }}</p>
        <p v-if="row._local && !namedAward" class="pe-ord-note" data-testid="pe-may-change">{{ t('pocket.earn.mayChange', 'While the task is open you can change your bid or take it back.') }}</p>

        <p v-if="asking" class="pe-ask" data-testid="pe-bond-ask">{{ row._local
          ? tp('guildNet.bondAskHere', 'A bid locks {amount} {unit} of yours. They come back when another bid is chosen, when your work is accepted, and when the task ends without you. They are gone only if a dispute is ruled against you.', { amount: show(stake || 0), unit: homeUnit || row.currency })
          : tp('guildNet.bondAsk', 'A bid locks {amount} {unit} of yours at home. They come back when another bid is chosen, when your work is accepted, and when the task ends without you. They are gone only if a dispute is ruled against you.', { amount: show(stake || 0), unit: homeUnit || row.currency }) }}</p>
        <p v-if="refused" class="pe-ask pe-bad-box" role="alert" data-testid="pe-refused" :data-state="refused.state">{{ refusedSaid }}</p>
        <p v-if="stopped" class="pe-bid-result bad" role="alert" data-testid="pe-bid-stopped">{{ stopped }}</p>

        <div class="pe-actions">
          <button type="button" class="pe-btn pe-ghost" @click="asking ? (asking = false) : emit('close')">{{ asking ? t('guildNet.back', 'Back') : t('common.cancel', 'Cancel') }}</button>
          <button type="submit" class="pe-btn pe-primary" :disabled="busy" data-testid="pe-bid-go">
            {{ busy ? t('pocket.earn.bidding', 'Bidding…') : asking ? tp('guildNet.lockBid', 'Lock {amount} {unit} and bid', { amount: show(stake || 0), unit: homeUnit || row.currency }) : t('pocket.earn.placeBid', 'Place bid') }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { usePocketLock } from '@/composables/usePocketLock'
import { useAuthStore } from '@/stores/auth'
import { apiClient } from '@/services/api/client'
import { guildApi } from '@/services/api/guild'
import OrderMyBid from '@/components/guild/OrderMyBid.vue'
import OrderQuestions from '@/components/guild/OrderQuestions.vue'
import { relayedQuestionDoors } from '@/services/guild/relayedDoors'
import { openBidOf } from '@/services/guildOrderPage'
import { reputationBondApi } from '@/services/api/reputationBond'
import { appLocale } from '@/services/appLocale'
import { fmt } from '@/services/cockpit/num'
import { units, asSum } from '@/services/contracts/form'
import { hostKey, type RelayedWork } from '@/services/guild/relayedWork'
import { BID_EXPECTED, cannotBid, readBidRefusal, type BidRefused, type NetworkRow } from '@/services/guild/networkBoard'
import {
  cannotWords, checkedWords, etaChoices, inWords as inWordsOf, paysAtHomeWords, refusedWords,
} from '@/services/guild/bidWords'
import { oneStop } from '@/services/guild/sentence'

const props = defineProps<{
  /** a row of "Find work": this registry's order (_local) or another registry's, or a waiting bid of mine here */
  row: any
  /** the acting agent */
  did: string
  name: string
  ensureAgent: () => Promise<boolean>
  noAgentReason: string | null
  /** a bid of mine, opened from "Waiting for an answer": shown, with no form */
  standing?: { price: string | number; eta?: number | null; bond?: string | number | null; agent?: string; bidder?: string } | null
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'bid'): void }>()

const { t, tp } = useI18n()
const auth = useAuthStore() as any
const lock = usePocketLock()
const { localCurrency } = useCurrency()
const homeUnit = computed(() => String(localCurrency.value || ''))

const order = ref<Record<string, any> | null>(null)
const names = ref<Record<string, string | null>>({})
const hostRead = ref('')
const reading = ref(false)
const readFailed = ref('')
const myBids = ref<RelayedWork[]>([])
const localBids = ref<any[]>([])
const myOpenBid = computed(() => openBidOf(localBids.value, props.did))
const questionDoors = props.row._local ? undefined : relayedQuestionDoors({ host_registry: props.row.host_registry, order_id: String(props.row.id), title: props.row.title })
// the list of my bids is read again, and the sheet closes: what it showed is no longer so
function onMineActed() { emit('bid'); emit('close') }
const bond = ref<any>(null)
const rates = ref<any>(null)
const now = ref(Date.now())

const hostName = computed(() => hostRead.value || props.row.host_name || props.row.host_registry || '')
const due = computed(() => order.value?.deadline || props.row.deadline || '')
const need = computed(() => Number(order.value?.min_reputation ?? props.row.min_reputation ?? 0))
const stake = computed(() => {
  const n = units(String(order.value?.stake_required ?? props.row.stake_required ?? ''))
  return n !== null && n > 0n ? asSum(n) : ''
})
const posterName = computed(() => String(order.value?.poster_name || (order.value?.poster_did && names.value[order.value.poster_did])
  || props.row.poster_name || order.value?.poster_org_name || props.row.poster_org_name || ''))
const myReputation = computed<number | null>(() => {
  const a = ((auth?.availableAgents || []) as any[]).find(x => x?.did === props.did)
  const v = a?.reputation_score ?? auth?.activeAgent?.reputation_score
  return typeof v === 'number' ? v : null
})
const asksWords = computed(() => (myReputation.value === null ? tp('guildNet.asksRep', 'reputation {need}', { need: need.value })
  : tp('guildNet.asksRepYours', 'reputation {need}, yours is {has}', { need: need.value, has: myReputation.value })))
const test = computed(() => (props.row._local ? (order.value?.acceptance_kind ? { kind: order.value.acceptance_kind } : null) : order.value?.test))
const checked = computed(() => checkedWords(test.value, posterName.value || t('guildNet.thePoster', 'the poster'), t, tp))

const show = (v: string | number) => fmt(String(v).replace(',', '.'), 8)
const dayTime = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
const day = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(iso))
const inWords = (iso: string) => inWordsOf(iso, now.value, t, tp)

const price = ref(String(props.row.bounty ?? '').replace(/\.0+$/, ''))
const eta = ref(2 * 86400)
const pitch = ref('')
const priceBad = ref(false)
const asking = ref(false)
const busy = ref(false)
const refused = ref<BidRefused | null>(null)
const stopped = ref('')
const done = ref('')
const settled = ref(false)     // the bid is the award: there is nothing to wait to hear
const etas = computed(() => etaChoices(t, tp))
const etaLabel = (s: number) => etas.value.find(o => o.s === s)?.label || inWordsOf(new Date(now.value + s * 1000).toISOString(), now.value, t, tp)

const rowForRules = computed<NetworkRow>(() => ({
  ...props.row,
  host_registry: props.row._local ? '' : props.row.host_registry,
  poster_did: order.value?.poster_did || props.row.poster_did,
  min_reputation: need.value || null,
}))
const cannot = computed(() => cannotBid(rowForRules.value, { signedIn: true, did: props.did, reputation: myReputation.value, bond: bond.value }, myBids.value))
const whyNot = computed(() => {
  if (!props.did && props.noAgentReason) return props.noAgentReason
  if (cannot.value?.why === 'noAgent') return t('pocket.earn.chooseToBid', 'Choose an agent in the header to bid. You can read every task without it.')
  const mine = myBids.value.find(b => b.order_id === props.row.id && b.bidder_did === props.did)
  return cannotWords(cannot.value, { name: props.name, price: mine?.price || '', currency: props.row.currency, show }, t, tp)
})
const namedAward = computed(() => order.value?.award_to_intended === true && !!props.did && order.value?.intended_worker_did === props.did)
const refusedSaid = computed(() => {
  if (refused.value?.state !== 'unknown') return refusedWords(refused.value, { bond: stake.value, homeUnit: homeUnit.value, show }, t, tp)
  return props.row._local
    ? t('pocket.earn.unknownHere', 'No answer came from this registry. Your bid may have arrived. Look at Your work before you bid again.')
    : tp('pocket.earn.unknownThere', 'No answer came from {name}. Your bid may have arrived. Look at Your work before you bid again.', { name: refused.value.name })
})
// 5. another agent of mine posted it: the form stands (a registry may only note it), and the page says it before the press
const otherOwn = computed(() => (props.did ? (order.value?.my_parties || []).find((x: any) => x.role === 'poster' && x.via === 'agent' && x.agent_did !== props.did) || null : null))
/* the sum on a bid: the order says which rule holds (90-GP), this page has none of its own */
const pays = computed(() => {
  if (!props.row._local) {
    return paysAtHomeWords({ price: price.value, bounty: props.row.bounty, currency: props.row.currency, homeUnit: homeUnit.value,
      paysTheBid: order.value?.pays_the_bid === true, feeBps: order.value?.fee_bps ?? null, hostName: hostName.value, rates: rates.value,
      exchange: order.value?.exchange ?? null, show }, t, tp)
  }
  const fee = order.value?.fee_bps
  const counted = units(order.value?.pays_the_bid === true ? price.value : String(props.row.bounty))
  if (typeof fee !== 'number' || counted === null || counted <= 0n) return ''
  const net = counted - (counted * BigInt(Math.max(0, Math.round(fee)))) / 10000n
  return tp('pocket.earn.paysHere', 'You get {net} {unit}: {price} less {guild} % for the Guild.',
    { net: show(asSum(net)), unit: props.row.currency, price: show(asSum(counted)), guild: show(Math.round(fee) / 100) })
})

const asRelayed = (bids: any[]): RelayedWork[] => bids.filter(b => b?.status === 'open').map(b => ({
  order_id: String(props.row.id), host_key: hostKey(''), host_registry: '', host_name: null, partner: false, bidder_did: b.bidder_did, price: String(b.price), title: null }))

async function read() {
  reading.value = true; readFailed.value = ''
  try {
    if (props.row._local) {
      const d: any = await guildApi.detail(String(props.row.id))
      order.value = d?.order || null
      names.value = d?.names || {}
      myBids.value = asRelayed(d?.bids || [])
      localBids.value = d?.bids || []
    } else {
      const { data } = await apiClient.get('/guild/network-board/order', { params: { at: props.row.host_registry, id: props.row.id }, expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
      order.value = data?.order || null
      hostRead.value = data?.host_name || ''
    }
  } catch (e: any) {
    const d = e?.response?.data || {}
    const who = d.no_answer_from?.name || d.refused_by?.name || hostName.value
    const said = typeof d.detail === 'string' ? d.detail : ''
    if (props.row._local) readFailed.value = said || t('pocket.earn.readSilentHere', 'This registry did not answer.')
    else readFailed.value = d.no_answer_from || !e?.response
      ? tp('guildNet.readSilent', '{name} did not answer.', { name: who || t('guildNet.thePoster', 'the poster') })
      : tp('guildNet.refused.said', '{name} says: {words}', { name: who, words: said })
  } finally {
    reading.value = false
  }
}

// after a question: the task is read again beside what stands, which stays when nothing answers this time
async function reread() {
  try {
    if (props.row._local) { const d: any = await guildApi.detail(String(props.row.id)); if (d?.order) { order.value = d.order; names.value = d.names || {} } }
    else {
      const { data } = await apiClient.get('/guild/network-board/order', { params: { at: props.row.host_registry, id: props.row.id }, expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
      if (data?.order) order.value = data.order
    }
  } catch { /* the block said what it did; the words stand at the next read */ }
}

async function press() {
  if (busy.value) return
  const p = units(price.value)
  const most = units(String(props.row.bounty))
  priceBad.value = p === null || p <= 0n || (most !== null && p > most)
  if (priceBad.value) return
  if (stake.value && !asking.value) { asking.value = true; refused.value = null; stopped.value = ''; return }
  busy.value = true; refused.value = null; stopped.value = ''
  const sent = asSum(p!)
  try {
    if (!await props.ensureAgent()) { stopped.value = props.noAgentReason || t('pocket.earn.authFailed', 'Could not authenticate as your agent.'); return }
    // a bid with a bond locks units: the fingerprint, where it is armed
    if (stake.value && lock.enabled.value && !(await lock.verify().catch(() => false))) {
      stopped.value = t('pocket.earn.bioFailedNothing', 'Biometric confirmation failed — nothing moved.'); return
    }
    const bid = { price: Number(sent), eta_seconds: eta.value, ...(pitch.value.trim() ? { pitch: pitch.value.trim() } : {}) }
    const how = { expectedStatuses: BID_EXPECTED, quietNoAnswer: true }
    let answer: any = null
    if (props.row._local) answer = await guildApi.bid(String(props.row.id), bid, how)
    else {
      await guildApi.crossRegistryAct({ target_registry_url: props.row.host_registry, order_id: props.row.id, action: 'bid', ...bid,
        order_title: String(props.row.title || '').slice(0, 200) }, how)
    }
    const to = posterName.value || hostName.value || t('guildNet.thePoster', 'the poster')
    const facts = { amount: show(sent), unit: props.row.currency, eta: etaLabel(eta.value) }
    // a bid of the agent the task names is the award: here the answer says so, at another registry the award follows after it
    const named = !props.row._local && namedAward.value
    settled.value = answer?.awarded === true || named
    done.value = oneStop(answer?.awarded === true
      ? tp('guildNet.taskYours', 'The task is yours, for {amount} {unit}, done in {eta}.', facts)
      : named ? tp('guildNet.bidNamed', 'You bid {amount} {unit}, done in {eta}. This task names {name}, so the award follows by itself.', { ...facts, name: props.name })
        : due.value ? tp('guildNet.bidStands', 'You bid {amount} {unit}, done in {eta}. {name} chooses by {day}.', { ...facts, name: to, day: day(due.value) })
          : tp('pocket.earn.bidStands', 'You bid {amount} {unit}, done in {eta}.', facts))
    asking.value = false
    try { (navigator as any).vibrate?.(8) } catch { /* haptics optional */ }
    emit('bid')
  } catch (e) {
    refused.value = readBidRefusal(e, hostName.value)
    asking.value = false
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  void read()
  if (!props.row._local) {
    try { myBids.value = (await guildApi.relayedWork(String(props.row.id)))?.orders || [] } catch { /* the host's refusal still says it */ }
    if (props.row.currency && homeUnit.value && props.row.currency !== homeUnit.value) {
      apiClient.get('/teg/fx/rates').then(x => { rates.value = x.data }).catch(() => { rates.value = null })
    }
  }
  if (props.did && !props.standing) {
    try { bond.value = await reputationBondApi.getAgentReputation(props.did) } catch { bond.value = null }
  }
})
</script>

<style scoped src="./sheet.css"></style>
<style scoped>
.pe-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.2rem 0.8rem; margin: 0 0 0.6rem; font-size: 0.82rem; }
.pe-facts dt { opacity: 0.6; }
.pe-facts dd { margin: 0; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.pe-spec { margin: 0 0 0.6rem; font-size: 0.84rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.pe-why-not { opacity: 0.9; }
.pe-ask { font-size: 0.8rem; border: 1px solid rgba(251, 191, 36, 0.4); background: rgba(251, 191, 36, 0.08); border-radius: 10px; padding: 0.55rem 0.7rem; margin: 0.6rem 0 0; }
.pe-bad-box { border-color: rgba(255, 77, 77, 0.45); background: rgba(255, 77, 77, 0.08); }
</style>
