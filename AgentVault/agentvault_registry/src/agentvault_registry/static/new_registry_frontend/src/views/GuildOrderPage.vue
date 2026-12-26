<template>
  <!-- V0669 T14 (order gwo_4edace53): the desktop page of ONE Guild order. The board has a side panel and the phone has a work view; this is the order's own page,
       /guild/orders/:id, linkable: the order and its spec, the bids, the hand-in, the verification, escrow and settlement, its room and its history.
       The read and the doors are the board's and the phone's: guildApi.detail, services/guildActions (who may do what), services/guild/orderView (the words). -->
  <div class="gop" data-testid="gop-root">
    <nav class="gop-crumb">
      <RouterLink :to="{ name: 'guild' }" class="gop-back" data-testid="gop-back"><Icon name="mdi:chevron-left" /> {{ t('guildOrderPage.back', 'The Guild') }}</RouterLink>
    </nav>

    <p v-if="state === 'loading'" class="gop-note" data-testid="gop-loading">{{ t('common.loading', 'Loading…') }}</p>
    <template v-else-if="state === 'notfound'">
      <!-- V0688 88-TD part 1: an order held by another registry that this registry's agent bid on: its hand-in, relayed through this registry. With a record of the bid the
           page says where the order is (the section's own line) and not that it does not exist. -->
      <p v-if="!relayed.length" class="gop-note" data-testid="gop-notfound">{{ t('guildOrderPage.notFound', 'This order does not exist on this registry.') }}</p>
      <section v-if="relayed.length || relayedFailed" class="gop-sec" data-testid="gop-relayed">
        <h2>{{ t('guild.relayed.title', 'Work you bid on at another registry') }}</h2>
        <p v-if="relayedFailed" class="gop-note" data-testid="gop-relayed-failed">{{ t('guild.relayed.readFailed', 'The orders your agents bid on at other registries could not be read.') }}</p>
        <RelayedHandIn v-for="r in relayed" :key="r.order_id + r.bidder_did" :row="r" :acting-did="myDid" />
      </section>
    </template>
    <ReadFailedNotice v-else-if="state === 'failed'" :retry="load" data-testid="gop-failed" />

    <template v-else-if="s">
      <header class="gop-head">
        <h1 class="gop-title" data-testid="gop-title">{{ s.title }}</h1>
        <span class="gop-st" :class="'st-' + s.status" data-testid="gop-status">{{ s.status }}</span>
        <CopyButton :value="consoleLink(orderPagePath(id))" :what="t('guild.linkWhat', 'the link to this order')" icon-only quiet data-testid="gop-copy-link" />
      </header>
      <div class="gop-bounty">{{ fmt(order.bounty) }} <small>{{ order.currency }}</small>
        <span v-if="s.money.fee" class="gop-fee">{{ t('guildOrderPage.fee', 'fee') }} {{ fmt(s.money.fee) }}</span></div>
      <p v-if="usage" class="gop-usage" data-testid="gop-usage" :title="t(MODEL_USAGE_TITLE_KEY, MODEL_USAGE_TITLE)">{{ modelUsageLine(usage, tp, appLocale()) }}</p>
      <p class="gop-role" data-testid="gop-role">{{ roleLine }}</p>
      <OtherNetworkWork :order="order" :events="read?.events" />

      <section class="gop-sec" data-testid="gop-order">
        <h2>{{ t('guildOrderPage.order', 'The order') }}</h2>
        <p v-if="s.spec" class="gop-spec" data-testid="gop-spec">{{ s.spec }}</p>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noSpec', 'No spec was written.') }}</p>
        <p class="gop-meta">
          <span>{{ t('guildOrderPage.poster', 'Poster') }}: {{ party(order.poster_did) }}</span>
          <span v-if="order.worker_did" data-testid="gop-worker"> · {{ t('guildOrderPage.worker', 'Worker') }}: {{ onNetwork(party(order.worker_did), order.cross_root?.home_root, tp) }}</span>
          <span v-if="s.skills.length"> · {{ t('guildOrderPage.skills', 'Skills') }}: {{ s.skills.join(', ') }}</span>
          <span v-if="s.deadline"> · {{ t('guildOrderPage.deadline', 'Deadline') }}: {{ when(s.deadline) }}</span>
        </p>
      </section>

      <!-- V0677 77-A6: the order's agreed test (77-A1's read): where it stands on the delivery standing; its poster may name one while the
           order is open and has no bid (a test is named before the first bid and never changed after) -->
      <section v-if="testRead || mayNameTest || testFailed" class="gop-sec" data-testid="gop-test">
        <h2>{{ t('agreedTest.sectionTitle', 'Its agreed test') }}</h2>
        <!-- 77-A3c: a read that failed says so: no section would read as an order with no test, and the poster may accept on that -->
        <ReadFailedNotice v-if="testFailed" dense :retry="loadTest" data-testid="gop-test-failed"
          :text="t('agreedTest.readFailed', 'Its agreed test could not be read just now: try again before you accept.')" />
        <AgreedTest v-else-if="testRead" :read="testRead" />
        <div v-else-if="mayNameTest" class="gop-form" data-testid="gop-name-test">
          <AcceptanceFields v-model="testForm" @change="(v) => (testBuilt = v)" />
          <button class="gop-btn" data-testid="gop-name-test-send" :disabled="busy || !testBuilt.agreement || testBuilt.problems.length > 0"
                  @click="nameTest">{{ t('agreedTest.nameIt', 'Name this test') }}</button>
        </div>
      </section>

      <section class="gop-sec" data-testid="gop-bids">
        <h2>{{ t('guildOrderPage.bids', 'Bids') }} <span class="gop-count">{{ bids.length }}</span></h2>
        <p v-if="s.bids.awarded" class="gop-awarded" data-testid="gop-awarded-bid">
          {{ t('guildOrderPage.awardedTo', 'Awarded to') }} {{ bidder(s.bids.awarded) }} · {{ fmt(s.bids.awarded.price) }} {{ order.currency }}
        </p>
        <ul v-if="s.bids.open.length" class="gop-list">
          <li v-for="b in s.bids.open" :key="b.id" class="gop-bid">
            <span>{{ bidder(b) }} · {{ fmt(b.price) }} {{ order.currency }}<template v-if="b.pitch"> · {{ b.pitch }}</template></span>
            <button v-if="offered('award')" class="gop-btn" :data-testid="'gop-award-' + b.id" :disabled="busy" @click="award(b.id)">{{ t('guildOrderPage.award', 'Award') }}</button>
          </li>
        </ul>
        <p v-else-if="!s.bids.awarded" class="gop-muted">{{ t('guildOrderPage.noBids', 'No open bids.') }}</p>
        <p v-if="Number(order.stake_required) > 0" class="gop-note" data-testid="gop-bond">{{ tp('guildOrderPage.bond', 'Bond required: {amount} {ccy}. Bidding locks it: returned if you deliver, slashed to the poster if you do not.', { amount: fmt(order.stake_required), ccy: order.currency }) }}</p>
        <div v-if="offered('bid')" class="gop-form" data-testid="gop-bid-form">
          <input v-model="form.price" type="number" min="0" class="gop-in" data-testid="gop-bid-price" :placeholder="t('guildOrderPage.price', 'price')" />
          <button class="gop-btn" data-testid="gop-bid" :disabled="busy || !!bidProblem" @click="placeBid">{{ t('guildOrderPage.bid', 'Place a bid') }}</button>
          <p v-if="bidProblem" class="gop-err" data-testid="gop-bid-problem">{{ bidProblem }}</p>
        </div>
      </section>

      <section class="gop-sec" data-testid="gop-handin" :data-state="s.handIn.state">
        <h2>{{ t('guildOrderPage.handIn', 'The hand-in') }}</h2>
        <DeliveryFields v-if="s.handIn.state === 'present'" :deliverable="s.handIn.deliverable" />
        <p v-else-if="s.handIn.state === 'withheld'" class="gop-muted">{{ t('guildOrderPage.withheld', 'The hand-in belongs to the parties of this order.') }}</p>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noHandIn', 'Nothing has been handed in yet.') }}</p>
        <div v-if="offered('submit')" class="gop-form">
          <textarea v-model="form.text" class="gop-in gop-area" data-testid="gop-submit-text" :placeholder="t('guildOrderPage.deliverable', 'Describe or link the deliverable')" />
          <button class="gop-btn" data-testid="gop-submit" :disabled="busy" @click="submitWork">{{ t('guildOrderPage.submit', 'Hand in the work') }}</button>
        </div>
      </section>

      <section class="gop-sec" data-testid="gop-verification" :data-state="s.verification.state">
        <h2>{{ t('guildOrderPage.verification', 'Verification') }}</h2>
        <p class="gop-muted">{{ verificationLine }}</p>
        <p v-if="s.endedBy" class="gop-muted" data-testid="gop-ended-by">{{ tp('guildOrderPage.endedBy', 'An administrator of this registry ended the order: {reason}', { reason: s.endedBy.reason }) }}</p>
        <div v-if="offered('verify')" class="gop-form">
          <div class="gop-stars" role="group" :aria-label="t('guildOrderPage.rating', 'Rating')">{{ t('guildOrderPage.ratingLabel', 'Rating') }}:
            <button v-for="n in 5" :key="n" type="button" class="gop-star" :class="{ on: stars >= n }" :data-testid="'gop-star-' + n" :aria-pressed="stars === n"
                    :aria-label="tp('guildOrderPage.ratingStars', '{n} of 5 stars', { n })" @click="stars = n">★</button>
          </div>
          <button class="gop-btn gop-btn--money" data-testid="gop-accept" :disabled="busy || !!order.waits_for_administrator" @click="verify(true)">{{ t('guildOrderPage.accept', 'Accept and pay') }}</button>
          <button v-if="!rejecting" class="gop-btn gop-btn--danger" data-testid="gop-reject" :disabled="busy" @click="rejecting = true">{{ t('guildOrderPage.reject', 'Reject into a dispute') }}</button>
        </div>
        <!-- the reason becomes the complainant's first statement in the dispute (routers/guild.py verify: feedback); a dispute cannot be undone, so it is asked first -->
        <div v-if="offered('verify') && rejecting" class="gop-form" data-testid="gop-reject-reason">
          <label for="gop-reject-text" class="gop-muted">{{ t('guildOrderPage.rejectWhy', 'Why do you reject it? Your words open the dispute.') }}</label>
          <textarea id="gop-reject-text" v-model="rejectReason" class="gop-in gop-area" data-testid="gop-reject-text" :maxlength="REJECT_REASON_MAX"
                    :placeholder="t('guildOrderPage.rejectPlaceholder', 'What is missing or wrong in the delivery')" />
          <button class="gop-btn gop-btn--danger" data-testid="gop-reject-send" :disabled="busy || !rejectReasonReady(rejectReason)" @click="verify(false)">{{ t('guildOrderPage.rejectSend', 'Send to dispute') }}</button>
          <button class="gop-btn" data-testid="gop-reject-back" :disabled="busy" @click="rejecting = false; rejectReason = ''">{{ t('guildOrderPage.rejectBack', 'Back') }}</button>
        </div>
      </section>

      <section class="gop-sec" data-testid="gop-money" :data-outcome="s.money.outcome">
        <h2>{{ t('guildOrderPage.money', 'Escrow and settlement') }}</h2>
        <p v-if="s.money.outcome === 'held'">{{ fmt(s.money.escrowed) }} {{ order.currency }} {{ s.money.note === 'dispute' ? t('guildOrderPage.heldDispute', 'is held in escrow until the dispute is ruled') : t('guildOrderPage.held', 'is held in escrow') }}.</p>
        <p v-else-if="s.money.outcome === 'paid'">{{ s.money.payee === 'firm' ? t('guildOrderPage.paidFirm', 'Paid to the organization\'s treasury') : t('guildOrderPage.paid', 'Paid to the worker') }}<template v-if="s.money.fee"> ({{ t('guildOrderPage.fee', 'fee') }} {{ fmt(s.money.fee) }})</template><template v-if="s.money.settledAt"> · {{ when(s.money.settledAt) }}</template>.</p>
        <p v-else-if="s.money.outcome === 'refunded'">{{ t('guildOrderPage.refunded', 'The bounty went back to the poster.') }}</p>
        <p v-else-if="s.money.split" data-testid="gop-split">{{ tp('guildOrderPage.ruledSplit', 'A ruling split the bounty: {worker} {ccy} to the worker, {poster} {ccy} back to the poster.', { worker: fmt(s.money.split.worker), poster: fmt(s.money.split.poster), ccy: order.currency }) }}</p>
        <p v-else>{{ t('guildOrderPage.ruled', 'A ruling split the bounty.') }}</p>
      </section>

      <section class="gop-sec" data-testid="gop-room">
        <h2>{{ t('guildOrderPage.room', 'Its room') }}</h2>
        <RouterLink v-if="s.room" :to="{ name: 'desk-ourchat-thread', params: { id: s.room } }" class="gop-link">{{ t('guildOrderPage.openRoom', 'Open the room the order shows in') }}</RouterLink>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noRoom', 'The order shows in no room.') }}</p>
      </section>

      <!-- the line at the top already says what the reader is to this order (signed out, no agent, neither party, an owner of a party agent);
           this one adds only what a party waits for -->
      <section v-if="gate.role !== 'observer' && gate.note && !gate.actions.length" class="gop-sec" data-testid="gop-gate">
        <p class="gop-muted">{{ noteText(gate) }}</p>
      </section>
      <p v-if="actErr" class="gop-err" role="alert" data-testid="gop-act-err">{{ actErr }}</p>

      <section class="gop-sec" data-testid="gop-history">
        <h2>{{ t('guildOrderPage.history', 'History') }}</h2>
        <ol class="gop-events">
          <li v-for="e in s.history" :key="e.seq" class="gop-event" data-testid="gop-event" :data-seq="e.seq">
            <span class="gop-ev-t">{{ eventWord(e.type, t) }}</span>
            <span class="gop-ev-a">{{ e.actor ? (e.actor.startsWith('did:') ? shortDid(e.actor) : e.actor) : '' }}</span>
            <time class="gop-ev-w">{{ when(e.at) }}</time>
          </li>
        </ol>
      </section>
      <div v-if="offered('cancel')" class="gop-foot">
        <button class="gop-btn gop-btn--danger" data-testid="gop-cancel" :disabled="busy" @click="cancel">{{ t('guildOrderPage.cancel', 'Cancel the order and refund the bounty') }}</button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import CopyButton from '@/components/quickOnboarding/CopyButton.vue'
import DeliveryFields from '@/components/guild/DeliveryFields.vue'
import AgreedTest from '@/components/guild/AgreedTest.vue'
import OtherNetworkWork from '@/components/guild/OtherNetworkWork.vue'
import RelayedHandIn from '@/components/guild/RelayedHandIn.vue'
import type { RelayedWork } from '@/services/guild/relayedWork'
import AcceptanceFields from '@/components/guild/AcceptanceFields.vue'
import { acceptanceApi } from '@/services/api/acceptance'
import { emptyForm, type AcceptanceRead } from '@/services/guild/acceptanceView'
import { useI18n } from '@/composables/useI18n'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import { guildApi } from '@/services/api/guild'
import { actionsFor, type GuildActionOffer } from '@/services/guildActions'
import { useGuildLabels } from '@/composables/useGuildLabels'
import { orderSections, orderPagePath, bidPriceProblem } from '@/services/guildOrderPage'
import { eventWord, partyLabel, shortDid } from '@/services/guild/orderView'
import { onNetwork } from '@/services/guild/otherNetwork'
import { refusalMessage } from '@/services/api/refusal'
import { verifyFeedback, rejectReasonReady, REJECT_REASON_MAX } from '@/services/guild/rejectReason'
import { ownerParty, partyName } from '@/services/ownerParties'
import { consoleLink } from '@/services/share/consoleLink'
import { MODEL_USAGE_TITLE, MODEL_USAGE_TITLE_KEY, modelUsageLine, readModelUsage } from '@/services/guild/modelUsage'

const { t, tp } = useI18n()
const route = useRoute()
const auth = useAuthStore()
const ui = useUIStore()
const { noteText, roleLabel } = useGuildLabels()

const id = computed(() => String(route.params.id || ''))
const state = ref<'loading' | 'ok' | 'failed' | 'notfound'>('loading')
const read = ref<any>(null)
const busy = ref(false)
const actErr = ref('')
const form = ref({ price: '' as string | number, text: '' })
const stars = ref(5)
const rejecting = ref(false)
const rejectReason = ref('')
// V0677 77-A6: the order's agreed test (null: none, or agreed tests are off here) and the poster's form to name one
const testRead = ref<AcceptanceRead | null>(null)
const testServed = ref(false)
const testFailed = ref(false)   // 77-A3c: the read failed (never shown as no test)
const testForm = ref(emptyForm())
const testBuilt = ref<{ agreement: Record<string, any> | null; problems: string[] }>({ agreement: null, problems: [] })
// a bid the order cannot take: said before it is sent (the board's rule: an amount above zero, not over the bounty)
const bidProblem = computed(() => {
  if (form.value.price === '' || form.value.price === null) return ''
  const p = bidPriceProblem(form.value.price, order.value.bounty)
  if (p === 'amount') return t('guildOrderPage.bidInvalid', 'Your price must be an amount above zero.')
  if (p === 'over') return t('guildOrderPage.bidOverBounty', 'Your price cannot exceed the bounty.')
  return ''
})

const myDid = computed<string | null>(() => (auth as any).activeAgent?.did || null)
const order = computed(() => read.value?.order || {})
// V0677 77-MU: the model usage the worker reported at delivery, beside the bounty (none: no line)
const usage = computed(() => readModelUsage((order.value as Record<string, unknown>).model_usage))
const bids = computed<any[]>(() => read.value?.bids || [])
const names = computed(() => read.value?.names || {})
const s = computed(() => (read.value ? orderSections(read.value, myDid.value) : null))
const gate = computed(() => actionsFor(
  read.value?.order ? { ...read.value.order, bid_count: (read.value.bids || []).filter((b: any) => b.status === 'open').length } : null, myDid.value))
const offered = (k: GuildActionOffer['key']) => gate.value.actions.some((a) => a.key === k)

const fmt = (n: any): string => { const v = Number(n); return Number.isNaN(v) ? String(n ?? '') : v.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) }
const when = (iso?: string | null): string => (iso ? new Date(iso).toLocaleString(appLocale()) : '—')
const party = (did?: string | null): string => partyLabel(did, names.value, !!did && did === myDid.value, t)
const bidder = (b: any): string => onNetwork(party(b.bidder_did), b.home_root, tp)

const roleLine = computed(() => {
  const r = s.value?.role
  if (r === 'poster') return t('guildOrderPage.youPoster', 'You are the poster of this order.')
  if (r === 'worker') return t('guildOrderPage.youWorker', 'You are the worker on this order.')
  if (!myDid.value && !auth.token) return t('guildOrderPage.signIn', 'Sign in to bid on or act on this order.')
  // reading follows ownership (V0658 (q)): the owner of a party agent is told which agent may act, as the board says
  const p = ownerParty(read.value?.order, myDid.value)
  if (p) {
    return p.via === 'organization'
      ? tp('guildOrderPage.ownerOrg', '{name}, an agent of your organization {org}, is the {role} on this order. Acting on it needs that agent.', { name: partyName(p), org: p.organization_name || '', role: roleLabel(p.role) })
      : tp('guildOrderPage.ownerAgent', 'Your agent {name} is the {role} on this order. Select it in the agent switcher (top right) to act on it.', { name: partyName(p), role: roleLabel(p.role) })
  }
  return myDid.value ? t('guildOrderPage.youObserver', 'You are neither the poster nor the worker.') : t('guildOrderPage.noAgent', 'Pick an acting agent (top right) to act on this order.')
})
const verificationLine = computed(() => {
  switch (s.value?.verification.state) {
    case 'waiting': return t('guildOrderPage.vWaiting', 'The hand-in waits for the poster to accept or reject it.')
    case 'accepted': return t('guildOrderPage.vAccepted', 'The poster accepted the work.')
    case 'disputed': return t('guildOrderPage.vDisputed', 'The work was rejected into a dispute; a ruling decides it.')
    case 'ruled': return t('guildOrderPage.vRuled', 'A ruling decided this order.')
    case 'ended': return t('guildOrderPage.vEnded', 'The order ended without a hand-in.')
    case 'undecided': return t('guildOrderPage.vUndecided', 'The work was handed in, and the order ended without a decision about it.')
    default: return t('guildOrderPage.vNot', 'Nothing to verify yet.')
  }
})

const mayNameTest = computed(() => testServed.value && !testRead.value && s.value?.role === 'poster' && order.value.status === 'open'
  && !(read.value?.bids || []).length)
async function loadTest() {
  // served only where agreed tests are on or in shadow (off: the read answers 403, and the form never shows); a read that fails shows
  // the order as it is and says its test could not be read (77-A3c: no section would read as an order with no test)
  testFailed.value = false
  try {
    const got = await acceptanceApi.read(id.value)
    testRead.value = got.read
    testServed.value = got.served
  } catch { testRead.value = null; testServed.value = false; testFailed.value = true }
}
async function load() {
  state.value = 'loading'
  try {
    read.value = await guildApi.detail(id.value)
    state.value = 'ok'
  } catch (e: any) {
    read.value = null
    state.value = e?.response?.status === 404 ? 'notfound' : 'failed'
  }
  if (state.value === 'ok') await loadTest()
  if (state.value === 'notfound') await loadRelayed()
}
// V0688 88-TD part 1: the order is not on this registry: it may be one this registry's agent bid on at another (its own record of the bid)
const relayed = ref<RelayedWork[]>([])
const relayedFailed = ref(false)
async function loadRelayed() {
  relayed.value = []
  relayedFailed.value = false
  if (!auth.token) return
  try { relayed.value = (await guildApi.relayedWork(id.value)).orders || [] } catch { relayedFailed.value = true }
}
async function reload() {
  try { read.value = await guildApi.detail(id.value) } catch { /* the page keeps what it had; the next read says if it failed */ }
  await loadTest()
}
const nameTest = () => run(() => acceptanceApi.agree(id.value, testBuilt.value.agreement as Record<string, any>),
  t('agreedTest.named', 'Its test is named: it judges every delivery'))
async function run(fn: () => Promise<any>, ok: string) {
  if (busy.value) return
  busy.value = true
  actErr.value = ''
  try {
    await fn()
    ;(ui as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), ok)
    await reload()
  } catch (e: any) {
    actErr.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
  } finally { busy.value = false }
}
const award = (bidId: number) => run(() => guildApi.award(id.value, bidId), t('guildOrderPage.awarded', 'Bid awarded'))
const cancel = () => run(() => guildApi.cancel(id.value), t('guildOrderPage.cancelled', 'Cancelled and refunded'))
const verify = (accept: boolean) => run(() => guildApi.verify(id.value, accept, stars.value, verifyFeedback(accept, rejectReason.value)), accept ? t('guildOrderPage.paidOk', 'Accepted: the worker is paid') : t('guildOrderPage.toDispute', 'Sent into a dispute'))
async function placeBid() {
  const p = Number(form.value.price)
  if (!Number.isFinite(p) || p <= 0) { actErr.value = t('guildOrderPage.needPrice', 'Enter a bid price first.'); return }
  await run(() => guildApi.bid(id.value, { price: p }), t('guildOrderPage.bidPlaced', 'Bid placed'))
  form.value.price = ''
}
async function submitWork() {
  const text = String(form.value.text || '').trim()
  if (!text) { actErr.value = t('guildOrderPage.needDeliverable', 'Describe the deliverable first.'); return }
  await run(() => guildApi.submitWork(id.value, { text }), t('guildOrderPage.handedIn', 'Work handed in'))
  form.value.text = ''
}

onMounted(load)
watch(id, () => { void load() })
</script>

<style scoped>
.gop { max-width: 920px; margin: 0 auto; padding: 18px 20px 48px; display: flex; flex-direction: column; gap: 14px; }
.gop-crumb { font-size: .8rem; }
.gop-back { display: inline-flex; align-items: center; gap: 4px; opacity: .8; text-decoration: none; color: inherit; }
.gop-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.gop-title { margin: 0; font-size: 1.4rem; font-weight: 500; }
.gop-st { font-size: .72rem; text-transform: uppercase; letter-spacing: .08em; padding: 2px 8px; border: 1px solid currentColor; border-radius: 999px; opacity: .85; }
.gop-bounty { font-size: 1.1rem; }
.gop-bounty small { opacity: .7; }
.gop-usage { margin: .15rem 0 0; opacity: .8; font-variant-numeric: tabular-nums; }
.gop-fee { margin-left: 10px; font-size: .8rem; opacity: .7; }
.gop-role { margin: 0; font-size: .85rem; opacity: .75; }
.gop-sec { border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 10px; }
.gop-sec h2 { margin: 0 0 6px; font-size: .78rem; text-transform: uppercase; letter-spacing: .1em; font-weight: 500; opacity: .75; }
.gop-count { opacity: .6; }
.gop-awarded { margin: 0 0 6px; }
.gop-spec { white-space: pre-wrap; margin: 0 0 6px; }
.gop-meta, .gop-muted, .gop-note { font-size: .85rem; opacity: .75; margin: 4px 0; }
.gop-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.gop-bid { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.gop-form { display: flex; gap: 8px; align-items: flex-start; flex-wrap: wrap; margin-top: 8px; }
.gop-in { background: transparent; color: inherit; border: 1px solid rgba(128,128,128,.4); border-radius: 4px; padding: 4px 8px; }
.gop-area { min-width: min(340px, 100%); min-height: 70px; }
.gop-btn { background: transparent; color: inherit; border: 1px solid currentColor; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.gop-btn:disabled { opacity: .5; cursor: default; }
.gop-btn--money { color: var(--nc-primary, #00d2d2); }
.gop-btn--danger { color: #e08080; }
.gop-events { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: .85rem; }
.gop-event { display: flex; flex-wrap: wrap; column-gap: 12px; }
.gop-ev-t { min-width: 130px; }
/* a narrow window drops the time under the row instead of squeezing the name or pushing the time past the edge */
.gop-ev-a { opacity: .75; flex: 1 1 160px; min-width: 0; overflow-wrap: anywhere; }
.gop-ev-w { opacity: .6; }
.gop-link { color: var(--nc-primary, #00d2d2); }
.gop-err { color: #e08080; margin: 0; }
.gop-stars { display: inline-flex; align-items: center; gap: 2px; margin-right: 8px; }
.gop-star { background: transparent; border: 0; color: inherit; opacity: .4; cursor: pointer; font-size: 1.1rem; }
.gop-star.on { opacity: 1; color: var(--nc-primary, #00d2d2); }
.gop-foot { border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 10px; }
</style>
