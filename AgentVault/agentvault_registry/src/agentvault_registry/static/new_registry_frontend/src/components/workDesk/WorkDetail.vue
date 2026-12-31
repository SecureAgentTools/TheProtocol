<!--
  V0677 77-W2b (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6, part W2, its detail half): the work desk's detail pane, in view beside the table. For the
  chosen row it reads, through the shared modules, the order (guildApi.detail arranged by services/guildOrderPage's orderSections, the order page's own) and the
  contract (contractsV2Api.get), and shows: the parties by name with their firm and home registry (part W1's row), the money (the escrow it holds, the fee, the
  receipt of a settled one, a hold by an organization's rule with the approval it waits for), the test and its verdict, the milestones, the bids, one timeline of
  the order's and the contract's events in time order, the room, the dispute. Never an address or a DID where a name belongs; a read that failed says so in its
  own section and the rest stays. Release and reject come with part W3.
-->
<template>
  <div class="wdp" data-testid="wdp-root">
    <section class="wdp-sec" data-testid="wdp-parties">
      <h3 class="wdp-k">{{ t('guildDesk.detail.parties', 'Parties') }}</h3>
      <dl class="wdp-facts">
        <dt>{{ t('guildDesk.pane.payer', 'Pays') }}</dt><dd><span v-for="(w, i) in words(item.parties.payer)" :key="i" :class="{ 'wdp-mute': i > 0 }">{{ w }}</span></dd>
        <dt>{{ t('guildDesk.pane.provider', 'Works') }}</dt><dd><span v-for="(w, i) in words(item.parties.provider)" :key="i" :class="{ 'wdp-mute': i > 0 }">{{ w }}</span></dd>
      </dl>
    </section>

    <section class="wdp-sec" data-testid="wdp-money" data-tour="wdp-money">
      <h3 class="wdp-k">{{ t('guildDesk.detail.money', 'Money') }}</h3>
      <p v-for="(line, i) in moneyLines" :key="i">{{ line }}</p>
      <p v-if="holdLine" class="wdp-hold" data-testid="wdp-hold" data-tour="wdp-hold">{{ holdLine }}</p>
    </section>

    <section v-if="item.test || verdict" class="wdp-sec" data-testid="wdp-test" data-tour="wdp-test">
      <h3 class="wdp-k">{{ t('guildDesk.detail.test', 'Test and verdict') }}</h3>
      <p v-if="item.test">{{ item.test.kind }} · {{ item.test.state }}</p>
      <p v-if="verdict">{{ verdict }}</p>
    </section>

    <!-- V0688 88-TD part 2: the provider's door onto a contract held on another network (the Bridge's own, components/contracts/ReplicaContractDoor):
         accept an offer, deliver a milestone, cancel; each is relayed to the registry that holds the contract, and the contract is read again after it -->
    <!-- V0688 88-TD part 1: when the contract is the mirror of a Guild order this registry's agent bid on at another registry, the hand-in is the order's
         own (relayed through this registry), not the contract's. Exactly one bid must fit; two fit: no hand-in, and each order is named by its own page. -->
    <section v-if="replicaDoorOpen && relayedMatch" class="wdp-sec" data-testid="wdp-relayed">
      <h3 class="wdp-k">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>
      <RelayedHandIn :row="relayedMatch" :acting-did="actingDid" :asked="askedOfParts((contract as any)?.milestones ?? (contract as any)?.parts)" @done="readAgain" />
    </section>
    <section v-else-if="replicaDoorOpen && relayedSeveral.length" class="wdp-sec" data-testid="wdp-relayed-several">
      <h3 class="wdp-k">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>
      <p class="wdp-mute">{{ t('guild.relayed.several', 'More than one of your bids fits this contract. Open the order you mean to hand in its work:') }}</p>
      <ul class="wdp-list">
        <li v-for="r in relayedSeveral" :key="r.order_id"><RouterLink :to="orderPagePath(r.order_id)" :data-testid="`wdp-relayed-open-${r.order_id}`">{{ r.title || r.order_id }}</RouterLink></li>
      </ul>
    </section>
    <section v-else-if="replicaDoorOpen" class="wdp-sec" data-testid="wdp-replica" data-tour="wdp-replica">
      <h3 class="wdp-k">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>
      <ReplicaContractDoor :contract="contract as any" @acted="readAgain" />
    </section>
    <p v-else-if="replicaActAs" class="wdp-mute" data-testid="wdp-act-as-provider">
      {{ tp('guildDesk.detail.actAsProvider', 'Act as {name} to accept or deliver it.', { name: replicaActAs }) }}</p>

    <p v-if="orderError" class="wdp-error" role="alert" data-testid="wdp-order-error">{{ orderError }}</p>
    <p v-if="contractError" class="wdp-error" role="alert" data-testid="wdp-contract-error">{{ contractError }}</p>
    <p v-if="loading" class="wdp-mute" role="status">{{ t('guildDesk.detail.reading', 'Reading the work') }}</p>

    <!-- V0690 90-GD: the order's own acts, where the work is chosen; after one the order, its contract and the list are read again -->
    <OrderActs v-if="orderRaw" :key="item.order_id || ''" class="wdp-sec" :read="orderRaw" :name-of="nameOf" @acted="afterAct" @stale="readOrderAgain" />

    <section v-if="contract?.milestones?.length" class="wdp-sec" data-testid="wdp-milestones" data-tour="wdp-milestones">
      <h3 class="wdp-k">{{ t('guildDesk.detail.milestones', 'Milestones') }}</h3>
      <ol class="wdp-list">
        <li v-for="m in contract.milestones" :key="m.seq" data-testid="wdp-milestone" :data-status="m.status">
          <span>{{ m.title }}</span> <span class="wdp-mute">{{ amt(m.amount) }} {{ contract.currency }} · {{ milestoneWord(m.status) }}<template v-if="m.due_at"> · {{ day(m.due_at) }}</template></span>
          <!-- V0677 77-W3: release and reject, for the acting client on a handed-in milestone (services/workDesk/milestoneDoors) -->
          <div v-if="doorsOf(m).release || doorsOf(m).reject" class="wdp-acts">
            <template v-if="doorsOf(m).release && !confirming[m.seq]">
              <button type="button" class="wdp-btn" :disabled="busy" :data-testid="`wdp-release-${m.seq}`" @click="confirming[m.seq] = true">{{ t('guildDesk.w3.release', 'Release') }}</button>
            </template>
            <span v-else-if="doorsOf(m).release" class="wdp-ask" :data-testid="`wdp-release-confirm-${m.seq}`">
              {{ tp('guildDesk.w3.releaseAsk', 'Release {amount} {cur} to {name}?', { amount: amt(m.amount), cur: contract.currency, name: nameOf(contract.provider_did) }) }}
              <button type="button" class="wdp-btn primary" :disabled="busy" :data-testid="`wdp-release-send-${m.seq}`" @click="release(m.seq)">{{ t('guildDesk.w3.release', 'Release') }}</button>
              <button type="button" class="wdp-btn" :disabled="busy" @click="confirming[m.seq] = false">{{ t('guildDesk.w3.cancel', 'Cancel') }}</button>
            </span>
            <button v-if="doorsOf(m).reject && !rejecting[m.seq]" type="button" class="wdp-btn" :disabled="busy" :data-testid="`wdp-reject-${m.seq}`" @click="rejecting[m.seq] = true">{{ t('guildDesk.w3.reject', 'Reject') }}</button>
            <div v-else-if="doorsOf(m).reject" class="wdp-reject">
              <p class="wdp-mute" :data-testid="`wdp-reject-note-${m.seq}`">{{ t('guildDesk.w3.rejectNote', "Rejecting opens a dispute: a ruling decides this milestone's money. Say why; your words open it.") }}</p>
              <textarea v-model="reasons[m.seq]" rows="2" :maxlength="MILESTONE_REJECT_MAX" :data-testid="`wdp-reject-reason-${m.seq}`"
                :aria-label="t('guildDesk.w3.rejectWhy', 'Why do you reject it?')"></textarea>
              <span>
                <button type="button" class="wdp-btn danger" :disabled="busy || !milestoneRejectReady(reasons[m.seq])" :data-testid="`wdp-reject-send-${m.seq}`"
                  @click="reject(m.seq)">{{ t('guildDesk.w3.rejectSend', 'Reject into a dispute') }}</button>
                <button type="button" class="wdp-btn" :disabled="busy" @click="rejecting[m.seq] = false">{{ t('guildDesk.w3.cancel', 'Cancel') }}</button>
              </span>
            </div>
          </div>
          <p v-else-if="m.status === 'submitted' && doorsOf(m).why === 'not_client' && ownsPayer" class="wdp-mute" :data-testid="`wdp-act-as-${m.seq}`">
            {{ tp('guildDesk.w3.actAs', 'Act as {name} to release or reject it.', { name: nameOf(contract.client_did) }) }}</p>
          <PartRound v-if="doorsOf(m).why === null" :prefix="`wdp-${m.seq}`" :part="m" :name="nameOf(contract.provider_did)" :currency="contract.currency" :deadline="contract.deadline"
                     :busy="busy" @ask="(words, until) => askChanges(m.seq, words, until)" @more-time="(until) => moreTime(m.seq, until)" />
          <!-- 91-CH: the one who does the work reads what is asked here too; the acts are on the contract's own page -->
          <div v-if="askedOfMe[m.seq] && doorsOf(m).why !== null" class="wdp-round" :data-testid="`wdp-asked-${m.seq}`">
            <p class="wdp-line"><template v-for="(s, i) in segments(tp, askedOfMe[m.seq].line)" :key="i"><strong v-if="s.strong">{{ s.text }}</strong><template v-else>{{ s.text }}</template></template></p>
            <p v-if="askedOfMe[m.seq].words" class="wdp-words">{{ askedOfMe[m.seq].words }}</p>
          </div>
          <p v-if="actError[m.seq]" class="wdp-error" role="alert" :data-testid="`wdp-act-error-${m.seq}`">{{ actError[m.seq] }}</p>
        </li>
      </ol>
    </section>

    <section v-if="sections" class="wdp-sec" data-testid="wdp-bids">
      <h3 class="wdp-k">{{ t('guildDesk.detail.bids', 'Bids') }}</h3>
      <p v-if="sections.bids.awarded">{{ tp('guildDesk.detail.awarded', 'Awarded to {name} at {price}', { name: nameOf(sections.bids.awarded.bidder_did), price: sections.bids.awarded.price }) }}</p>
      <p class="wdp-mute">{{ tp('guildDesk.detail.bidCounts', '{open} open, {others} other bids', { open: sections.bids.open.length, others: sections.bids.others.length }) }}</p>
    </section>

    <section v-if="timeline.length" class="wdp-sec">
      <h3 class="wdp-k">{{ t('guildDesk.detail.timeline', 'Timeline') }}</h3>
      <ol class="wdp-list">
        <li v-for="(e, i) in timeline" :key="i" data-testid="wdp-event" :data-source="e.source">
          <span>{{ e.word }}</span> <span class="wdp-mute">{{ nameOf(e.actor) }} · {{ e.at ? String(e.at).replace('T', ' ').slice(0, 16) : '' }}</span>
          <p v-if="e.note" class="wdp-mute" data-testid="wdp-event-note">{{ e.note }}</p>
        </li>
      </ol>
    </section>

    <p class="wdp-doors">
      <RouterLink v-if="sections?.room" :to="{ name: 'desk-ourchat-thread', params: { id: sections.room } }" class="wdp-link" data-testid="wdp-room" data-tour="wdp-room">
        {{ t('guildDesk.detail.room', 'Its room') }}</RouterLink>
      <RouterLink v-if="disputeId" :to="{ name: 'disputes', query: { dispute: disputeId } }" class="wdp-link" data-testid="wdp-dispute">
        {{ t('guildDesk.detail.dispute', 'Its dispute') }}</RouterLink>
      <RouterLink v-if="item.order_id" :to="{ name: 'guild-order', params: { id: item.order_id } }" class="wdp-link" data-testid="wd-pane-order">
        {{ t('guildDesk.pane.openOrder', 'Open the order') }}</RouterLink>
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { contractsV2Api, type ContractV2 } from '@/services/api/contractsV2'
import type { WorkItem, WorkParty } from '@/services/api/workItems'
import { orderPagePath, orderSections, type OrderSections } from '@/services/guildOrderPage'
import { contractEventWord, datesMovedLine, eventWord } from '@/services/guild/orderView'
import { appLocale } from '@/services/appLocale'
import { disputeIdOf } from '@/services/guild/disputeOf'
import { partyWords } from '@/services/workDesk/desk'
import { MILESTONE_REJECT_MAX, milestoneDoors, milestoneRejectReady } from '@/services/workDesk/milestoneDoors'
import { fmt } from '@/services/cockpit/num'
import { useAuthStore } from '@/stores/auth'
import ReplicaContractDoor from '@/components/contracts/ReplicaContractDoor.vue'
import RelayedHandIn from '@/components/guild/RelayedHandIn.vue'
import PartRound from '@/components/contracts/PartRound.vue'
import { contractFormats } from '@/services/contracts/formats'
import { askedMinePhrase, type Phrase } from '@/services/contracts/next'
import { segments } from '@/services/contracts/say'
import { askedOfParts } from '@/services/guild/rounds'
import OrderActs from '@/components/workDesk/OrderActs.vue'
import { matchesForReplica, type RelayedWork } from '@/services/guild/relayedWork'
import { isConflict } from '@/services/api/refusal'

const props = defineProps<{ item: WorkItem }>()
const emit = defineEmits<{ (e: 'acted'): void }>()
const { t, tp } = useI18n()

const sections = ref<OrderSections | null>(null)
const orderRaw = ref<any>(null)
const contract = ref<ContractV2 | null>(null)
const orderError = ref('')
const contractError = ref('')
const loading = ref(false)
const names = ref<Record<string, string | null>>({})

const sentenceOf = (e: any, fallback: string): string => {
  const d = e?.response?.data
  return (typeof d?.detail === 'string' && d.detail) || (typeof d?.error?.detail === 'string' && d.error.detail) || fallback
}

let seq = 0
async function load() {
  const mine = ++seq
  sections.value = null; orderRaw.value = null; contract.value = null; orderError.value = ''; contractError.value = ''; names.value = {}
  loading.value = true
  const it = props.item
  await Promise.all([
    it.order_id ? guildApi.detail(it.order_id).then((r: any) => {
      if (mine !== seq) return
      orderRaw.value = r
      names.value = { ...(r?.names || {}) }
      sections.value = orderSections(r, null)
    }).catch((e) => { if (mine === seq) orderError.value = sentenceOf(e, t('guildDesk.detail.orderError', 'The order could not be read.')) }) : null,
    it.contract_id ? contractsV2Api.get(it.contract_id).then((c) => { if (mine === seq) contract.value = c })
      // whoever reads the order but is no side of its contract is shown no contract part: that is not an error
      .catch((e) => { if (mine === seq && e?.response?.status !== 403) contractError.value = sentenceOf(e, t('guildDesk.detail.contractError', 'The contract could not be read.')) }) : null,
  ])
  if (mine === seq) loading.value = false
}
watch(() => props.item?.key, () => { void load() }, { immediate: true })

/** After an act: the order is read again in place (the pane does not blank), then its contract, then the desk's list. */
async function readOrderAgain(): Promise<boolean> {
  const mine = seq, oid = props.item.order_id
  if (oid) {
    try {
      const r: any = await guildApi.detail(oid)
      if (mine !== seq) return false
      orderRaw.value = r
      names.value = { ...names.value, ...(r?.names || {}) }
      sections.value = orderSections(r, null)
    } catch (e) { if (mine === seq) orderError.value = sentenceOf(e, t('guildDesk.detail.orderError', 'The order could not be read.')) }
  }
  await readAgain()
  return true
}
async function afterAct() {
  if (await readOrderAgain()) emit('acted')
}

/** A party's name: the row's parties first, then the read's names; never its DID. */
function nameOf(did: string | null | undefined): string {
  if (!did) return ''
  const { payer, provider } = props.item.parties
  for (const p of [payer, provider]) if (p?.did === did && p.name) return p.name
  const n = names.value[did]
  return typeof n === 'string' && n.trim() ? n : t('guildDesk.detail.anAgent', 'an agent')
}
function words(p: WorkParty | null): string[] {
  const w = partyWords(p)
  if (!p) return ['']
  return [w.named ? w.name : w.elsewhere ? t('guildDesk.party.unnamedElsewhere', 'an agent') : t('guildDesk.party.unnamed', 'an agent with no name'), w.firm, w.home].filter(Boolean)
}
const day = (iso: string | null | undefined) => (iso ? String(iso).slice(0, 10) : '')

// an amount as the console prints money (services/cockpit/num, four places, grouped), never the server's decimal string
const amt = (v: unknown) => (v === null || v === undefined || v === '' ? '' : fmt(v, 4))
const moneyLines = computed<string[]>(() => {
  const cur = props.item.currency || contract.value?.currency || ''
  const s = sections.value
  if (s) {
    const m = s.money
    if (m.outcome === 'held') return [tp('guildDesk.detail.held', '{amount} {cur} held in escrow', { amount: amt(m.escrowed || props.item.amount), cur })]
    if (m.outcome === 'paid') return [tp('guildDesk.detail.paid', 'Paid {amount} {cur} to the {payee}', { amount: amt(props.item.amount), cur, payee: m.payee === 'firm' ? t('guildDesk.detail.firm', 'firm') : t('guildDesk.detail.worker', 'worker') }),
      ...(m.fee ? [tp('guildDesk.detail.fee', 'Fee {fee} {cur}', { fee: amt(m.fee), cur })] : []), ...(m.settledAt ? [tp('guildDesk.detail.settledAt', 'Settled {day}', { day: day(m.settledAt) })] : [])]
    if (m.outcome === 'refunded') return [t('guildDesk.detail.refunded', 'Refunded to the one who posted it')]
    if (m.outcome === 'ruled') return [m.split ? tp('guildDesk.detail.ruled', 'Ruled: {worker} to the worker, {poster} back', { worker: amt(m.split.worker), poster: amt(m.split.poster) }) : t('guildDesk.detail.ruledPlain', 'Decided by a ruling'),
      ...(m.settledAt ? [tp('guildDesk.detail.settledAt', 'Settled {day}', { day: day(m.settledAt) })] : [])]
  }
  const c = contract.value
  if (c) {
    // V0689 89-CS: what is still held and what is paid are the registry's figures, never the whole amount once a part is released
    const paid = (amount: string) => tp('guildDesk.detail.paidContract', 'Paid {amount} {cur}', { amount: amt(amount), cur: c.currency })
    if (['agreed', 'in_progress', 'disputed'].includes(c.status)) return [tp('guildDesk.detail.held', '{amount} {cur} held in escrow', { amount: amt(c.held ?? c.total_amount), cur: c.currency }),
      ...(Number(c.paid) > 0 ? [paid(c.paid as string)] : [])]
    if (c.status === 'completed') return [paid(c.paid ?? c.total_amount),
      ...(c.fee_charged ? [tp('guildDesk.detail.fee', 'Fee {fee} {cur}', { fee: amt(c.fee_charged), cur: c.currency })] : [])]
    if (c.status === 'cancelled' || c.status === 'expired') return Number(c.paid) > 0 ? [paid(c.paid as string)]
      : [t('guildDesk.detail.refundedContract', 'Nothing is held: it ended before it was paid')]
    return [tp('guildDesk.detail.amount', '{amount} {cur}', { amount: amt(c.total_amount), cur: c.currency })]
  }
  return props.item.amount ? [tp('guildDesk.detail.amount', '{amount} {cur}', { amount: amt(props.item.amount), cur })] : []
})

const holdLine = computed(() => {
  const hd = props.item.hold || {}
  const org = hd.org?.name || t('guildDesk.pane.anOrg', 'an organization')
  const approval = hd.approval?.status ? tp('guildDesk.detail.approval', '; its approval is {status}', { status: hd.approval.status }) : ''
  if (hd.state === 'held') return tp('guildDesk.pane.held', "Held by {org}'s rule", { org }) + approval
  if (hd.state === 'released') return t('guildDesk.pane.released', 'Released by its approval')
  if (hd.state === 'would_hold') return t('guildDesk.pane.wouldHold', 'Would be held (the rule is shadowing)')
  return hd.why && hd.state !== 'none' && hd.state !== 'not_read' ? String(hd.why) : ''
})

const verdict = computed(() => {
  const v = sections.value?.verification?.state
  return v === 'waiting' ? t('guildDesk.detail.vWaiting', 'Handed in: the one who posted it decides')
    : v === 'accepted' ? t('guildDesk.detail.vAccepted', 'Accepted')
    : v === 'disputed' ? t('guildDesk.detail.vDisputed', 'Rejected into a dispute')
    : v === 'ruled' ? t('guildDesk.detail.vRuled', 'Decided by a ruling')
    : v === 'ended' ? t('guildDesk.detail.vEnded', 'Ended before a hand-in')
    : v === 'undecided' ? t('guildDesk.detail.vUndecided', 'Handed in, and ended without a decision about it') : ''
})

const MILESTONE: Record<string, () => string> = {
  pending: () => t('guildDesk.milestone.pending', 'to do'), submitted: () => t('guildDesk.milestone.submitted', 'handed in'), releasing: () => t('guildDesk.milestone.releasing', 'being paid'),
  released: () => t('guildDesk.milestone.released', 'paid'), rejected: () => t('guildDesk.milestone.rejected', 'rejected'), cancelled: () => t('guildDesk.milestone.cancelled', 'cancelled'),
}
const milestoneWord = (s: string) => (MILESTONE[s] ? MILESTONE[s]() : s)

/** One timeline: the order's events and the contract's, in time order (an event with no time keeps its own order at the end). */
const timeline = computed(() => {
  const out: Array<{ source: 'order' | 'contract'; at: string; actor: string | null; word: string; note: string; n: number }> = []
  const at = (iso: string) => new Date(iso).toLocaleString(appLocale())
  for (const e of sections.value?.history || []) out.push({ source: 'order', at: String(e.at || ''), actor: e.actor || null, word: eventWord(e.type, t), note: datesMovedLine(e, tp, at), n: out.length })
  for (const e of contract.value?.events || []) out.push({ source: 'contract', at: String(e.created_at || ''), actor: e.actor_did || null, word: contractEventWord(String(e.event_type || ''), t), note: datesMovedLine(e, tp, at), n: out.length })
  const time = (s: string) => { const n = Date.parse(s); return Number.isNaN(n) ? Number.POSITIVE_INFINITY : n }
  return out.sort((a, b) => time(a.at) - time(b.at) || a.n - b.n)
})

// V0677 77-W3: release and reject a handed-in milestone as the acting client; each act is read back from the registry (the contract read again)
const auth = useAuthStore() as any
const actingDid = computed<string | null>(() => auth?.activeAgent?.did || null)
const ownsPayer = computed(() => props.item.my_role === 'payer' || props.item.my_role === 'both')
const doorsOf = (m: any) => milestoneDoors(contract.value as any, m, actingDid.value)
// 91-CH: a round that runs on a part of this registry's own contract, as its provider reads it (a copy's door says it itself)
const askedOfMe = computed(() => {
  const c: any = contract.value
  const out: Record<number, { line: Phrase; words: string }> = {}
  if (!c || c.replica || (props.item.my_role !== 'provider' && props.item.my_role !== 'both')) return out
  for (const m of c.milestones || []) {
    const asked = askedOfParts([m])
    if (asked) out[m.seq] = { line: askedMinePhrase(nameOf(c.client_did), m, contractFormats), words: asked.words }
  }
  return out
})
const confirming = reactive<Record<number, boolean>>({})
const rejecting = reactive<Record<number, boolean>>({})
const reasons = reactive<Record<number, string>>({})
const actError = reactive<Record<number, string>>({})
const busy = ref(false)
async function act(seq: number, step: () => Promise<unknown>) {
  const cid = props.item.contract_id
  if (!cid) return
  busy.value = true
  actError[seq] = ''
  try {
    await step()
    contract.value = await contractsV2Api.get(cid)          // the read-back: what the registry now holds
    confirming[seq] = false; rejecting[seq] = false; reasons[seq] = ''
  } catch (e: any) {
    actError[seq] = sentenceOf(e, t('guildDesk.w3.actError', 'That did not go through; try again.'))
    if (isConflict(e)) {
      confirming[seq] = false; rejecting[seq] = false        // an open question would act on what was not looked at; the reason stays typed
      try { contract.value = await contractsV2Api.get(cid) } catch { /* the pane keeps what it had */ }
    }
  } finally {
    busy.value = false
  }
}
// 90-HA: both name the delivery that was looked at, so a newer one is never paid or rejected unseen
const shownDelivery = (seq: number): number | undefined => (contract.value as any)?.milestones?.find((m: any) => m.seq === seq)?.delivery
const release = (seq: number) => act(seq, () => contractsV2Api.releaseMilestone(props.item.contract_id as string, seq, undefined, shownDelivery(seq)))
const reject = (seq: number) => act(seq, () => contractsV2Api.rejectMilestone(props.item.contract_id as string, seq, (reasons[seq] || '').trim(), shownDelivery(seq)))
// 91-CH: a round of changes and more time for it; neither moves anything
const askChanges = (seq: number, words: string, until: string) => act(seq, () => {
  const delivery = shownDelivery(seq)
  return contractsV2Api.askChanges(props.item.contract_id as string, seq, { words, until, ...(delivery ? { delivery } : {}) })
})
const moreTime = (seq: number, until: string) => act(seq, () => contractsV2Api.moreTime(props.item.contract_id as string, seq, until))

// V0688 88-TD part 2: a replica is this registry's signed copy of a contract another registry holds. Its provider acts through the Bridge's door, as the acting agent:
// an open offer names no one yet (the acting agent binds), accepted work names the provider, who must be the agent acting.
const providerSide = computed(() => !!contract.value?.replica && (props.item.my_role === 'provider' || props.item.my_role === 'both'))
const providerNamed = computed(() => (contract.value as any)?.provider_did || null)
const replicaDoorOpen = computed(() => providerSide.value && (!providerNamed.value || providerNamed.value === actingDid.value))
const replicaActAs = computed(() => (providerSide.value && !replicaDoorOpen.value ? nameOf(providerNamed.value) : ''))
// V0688 88-TD part 1: this registry's own record of the bids it relayed for the caller's agents, read once the contract is known to be a mirror held elsewhere
const relayedRows = ref<RelayedWork[]>([])
watch(() => (providerSide.value ? (contract.value as any)?.id || '' : ''), (cid) => {
  relayedRows.value = []
  if (!cid) return
  const mine = seq
  void guildApi.relayedWork().then((r) => { if (mine === seq) relayedRows.value = r.orders || [] }).catch(() => { /* none: the contract's own door stays */ })
}, { immediate: true })
const relayedMatches = computed(() => (providerSide.value ? matchesForReplica(relayedRows.value, contract.value as any) : []))
const relayedMatch = computed(() => (relayedMatches.value.length === 1 ? relayedMatches.value[0] : null))
const relayedSeveral = computed(() => (relayedMatches.value.length > 1 ? relayedMatches.value : []))
async function readAgain() {
  const cid = props.item.contract_id
  if (!cid) return
  try { contract.value = await contractsV2Api.get(cid) } catch { /* the door shows the home's own answer; the next read of the drawer says what it holds */ }
}
const disputeId = computed(() => (props.item.dispute?.id != null ? String(props.item.dispute.id)
  : orderRaw.value ? disputeIdOf(orderRaw.value.events || [], orderRaw.value.order) : null))
</script>

<style scoped>
.wdp { display: grid; gap: 12px; }
.wdp-sec { display: grid; gap: 4px; padding-top: 10px; border-top: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .12); }
.wdp-sec p { margin: 0; }
.wdp-k { margin: 0; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--nc-text-muted, #8b97a8); }
.wdp-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 12px; margin: 0; }
.wdp-facts dt { color: var(--nc-text-muted, #8b97a8); }
.wdp-facts dd { margin: 0; display: grid; overflow-wrap: anywhere; }   /* V0681 80-F5: a long name wraps inside its column */
.wdp-mute { color: var(--nc-text-muted, #8b97a8); font-size: 12px; }
.wdp-hold { color: var(--nc-primary, #00d2d2); }
.wdp-error { margin: 0; color: var(--nc-danger, #ff9b8a); }
.wdp-round { margin: 6px 0 0; }
.wdp-line { margin: 0; line-height: 1.5; overflow-wrap: anywhere; }
.wdp-words { margin: 4px 0 0; padding: 8px 12px; white-space: pre-wrap; overflow-wrap: anywhere; border: 1px solid rgba(128, 128, 128, .3); border-radius: 6px; }
.wdp-list { margin: 0; padding-left: 18px; display: grid; gap: 4px; font-size: 13px; }
.wdp-doors { display: flex; flex-wrap: wrap; gap: 12px; margin: 0; }
.wdp-link { color: var(--nc-primary, #00d2d2); font-size: 13px; text-decoration: none; }
.wdp-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 4px; }
.wdp-ask { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.wdp-reject { display: grid; gap: 4px; width: 100%; }
.wdp-reject textarea { width: 100%; padding: 6px 8px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .22); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.wdp-btn { min-height: 28px; padding: 0 10px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .35); border-radius: 4px; background: none; color: var(--nc-primary, #00d2d2);
  font: inherit; font-size: 12px; cursor: pointer; }
.wdp-btn.primary { background: var(--nc-primary, #00d2d2); color: var(--nc-bg, #04141a); border-color: transparent; }
.wdp-btn.danger { border-color: var(--nc-danger, #ff9b8a); color: var(--nc-danger, #ff9b8a); }
.wdp-btn:disabled { opacity: .5; cursor: default; }
</style>
