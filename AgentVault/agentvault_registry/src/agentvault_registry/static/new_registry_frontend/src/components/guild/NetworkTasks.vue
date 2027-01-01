<template>
  <!--
    90-GW: "Network" (/guild?view=network): the other registries' open tasks as a list with a pane that holds the whole task and your bid
    (?order=<id>&at=<registry>). A registry that did not answer is named; a refusal arrives in the words of the registry that said it.
  -->
  <section class="gn" :class="{ chosen: !!chosenRow }" data-testid="gn-root">
    <header class="gn-head">
      <div>
        <h1>{{ t('guildNet.title', 'Network') }}</h1>
        <p class="gn-mute">{{ t('guildNet.lead', 'Open tasks of the other registries. You bid from here and are paid at home.') }}</p>
      </div>
    </header>

    <!-- 92-FN: the same bar as the open tasks of this registry -->
    <TaskSearch :model-value="ask" :agent="fitsAble ? actingName : ''" @update:model-value="setAsk" />
    <p v-if="fitsRefused" class="gn-silent" data-testid="gn-fits-refused">{{ fitsRefused }}</p>
    <FitWatch v-if="fitsDid" :key="fitsDid" :agent="fitsDid" :name="actingName" />

    <div class="gn-filters">
      <label>{{ t('guildNet.filter.where', 'Where') }}
        <select v-model="f.where" data-testid="gn-f-where">
          <option value="">{{ registries.length > 1 ? tp('guildNet.filter.all', 'all {n}', { n: registries.length }) : t('guildNet.filter.any', 'any') }}</option>
          <option v-for="r in registries" :key="r.key" :value="r.key">{{ r.name }}</option>
        </select></label>
      <label>{{ t('guildNet.filter.due', 'Due') }}
        <select v-model.number="f.days" data-testid="gn-f-due">
          <option :value="0">{{ t('guildNet.filter.anyTime', 'any time') }}</option>
          <option :value="1">{{ t('guildNet.filter.day', 'within a day') }}</option>
          <option :value="3">{{ t('guildNet.filter.threeDays', 'within 3 days') }}</option>
          <option :value="7">{{ t('guildNet.filter.week', 'within 7 days') }}</option>
        </select></label>
      <span v-if="readAt" class="gn-mute gn-read" data-testid="gn-read-at">{{ tp('guildNet.readAt', 'Read {time}', { time: readAt }) }}</span>
    </div>

    <div class="gn-body">
      <div class="gn-list">
        <p v-for="s in silent" :key="s.host" class="gn-silent" role="status" :data-testid="`gn-silent-${s.name}`">
          {{ tp('guildNet.silent', '{name} did not answer at {time}. Its orders are missing here.', { name: s.name, time: clock(s.asked_at) }) }}
          <button type="button" class="gn-link" :disabled="loading" @click="load()">{{ t('guildNet.askAgain', 'Ask again') }}</button>
        </p>
        <p v-if="failed" class="gn-silent" role="alert" data-testid="gn-failed">{{ failed }}
          <button type="button" class="gn-link" @click="load()">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
        <p v-if="loading && !rows.length && !failed" class="gn-mute" role="status">{{ t('guildNet.loading', 'Asking the other registries') }}</p>
        <p v-else-if="!groups.length && !failed" class="gn-mute" data-testid="gn-empty">{{ rows.length ? t('guildNet.noMatch', 'No task matches these filters.') : t('guildNet.none', 'No open task on another registry right now.') }}</p>

        <section v-for="g in groups" :key="g.group" :data-testid="`gn-group-${g.group}`">
          <h2 v-if="g.group === 'cannot'" class="gn-k"><button type="button" class="gn-link" :aria-expanded="showRefused ? 'true' : 'false'" data-testid="gn-cannot-toggle"
            @click="showRefused = !showRefused">{{ tp('guildFit.cannot', '{n} more that {agent} cannot take', { n: cannotTake.length, agent: actingName }) }}</button></h2>
          <h2 v-else class="gn-k">{{ groupWord(g.group) }} <span>{{ g.rows.length }}</span></h2>
          <ul>
            <li v-for="r in g.rows" :key="rowKey(r)">
              <RouterLink class="gn-row" :class="{ on: chosenKey === rowKey(r) }" :to="to(r)" :data-testid="`gn-row-${r.id}`" :aria-current="chosenKey === rowKey(r) ? 'true' : undefined">
                <span class="gn-where">{{ r.host_name || r.host_registry }}<small v-if="r.host_root">{{ t('guildNet.otherNetwork', 'another network') }}</small></span>
                <span class="gn-what"><span class="gn-title">{{ r.title }}</span><small>{{ rowWords(r) }}</small></span>
                <span class="gn-pay"><b>{{ show(r.bounty) }} {{ r.currency }}</b><small>{{ bidsWord(r.bid_count) }}</small><small v-if="r.deadline" class="gn-due-s">{{ t('guildNet.fact.due', 'Due') }} {{ day(r.deadline) }}</small></span>
                <span class="gn-due"><template v-if="r.deadline">{{ inWords(r.deadline) }}<small>{{ day(r.deadline) }}</small></template></span>
              </RouterLink>
              <!-- outside the row's link: it holds a door of its own -->
              <FitWhy v-if="fitsDid" class="gn-fit" :fit="r.fit" :agent="fitsDid" elsewhere />
            </li>
          </ul>
        </section>
      </div>

      <aside v-if="chosenKey" class="gn-pane" data-testid="gn-pane">
        <RouterLink class="gn-link gn-back" :to="{ name: 'guild', query: { view: 'network' } }">‹ {{ t('guildNet.title', 'Network') }}</RouterLink>
        <p v-if="!chosenRow && !loading && quietHost" class="gn-silent" role="status" data-testid="gn-quiet">{{ tp('guildNet.readSilent', '{name} did not answer.', { name: quietHost.name }) }}</p>
        <p v-else-if="!chosenRow && !loading && !failed" class="gn-mute" data-testid="gn-gone">{{ t('guildNet.gone', 'This task is no longer open.') }}</p>
        <template v-else-if="chosenRow">
          <p class="gn-status"><i class="gn-shape" aria-hidden="true"></i>{{ t('guildNet.open', 'Open') }}
            <span class="gn-mute">{{ tp('guildNet.on', 'on {name}, {bids}', { name: hostName, bids: bidsWord(order?.bid_count ?? chosenRow.bid_count) }) }}</span></p>
          <h2 class="gn-ptitle">{{ chosenRow.title }}</h2>
          <dl class="gn-facts">
            <dt>{{ t('guildNet.fact.pays', 'Pays') }}</dt><dd>{{ show(chosenRow.bounty) }} {{ chosenRow.currency }}</dd>
            <template v-if="chosenRow.deadline"><dt>{{ t('guildNet.fact.due', 'Due') }}</dt><dd>{{ dayTime(chosenRow.deadline) }}, {{ inWords(chosenRow.deadline) }}</dd></template>
            <dt>{{ t('guildNet.fact.by', 'Posted by') }}</dt><dd data-testid="gn-poster">{{ posterWords }}</dd>
            <template v-if="Number(chosenRow.min_reputation) > 0"><dt>{{ t('guildNet.fact.asks', 'Asks for') }}</dt><dd>{{ asksWords }}</dd></template>
            <template v-if="order"><dt>{{ t('guildNet.fact.checked', 'Checked by') }}</dt><dd data-testid="gn-checked">{{ checkedWords }}</dd></template>
          </dl>

          <p v-if="reading" class="gn-mute" role="status">{{ t('guildNet.reading', 'Reading the task') }}</p>
          <p v-else-if="readFailed" class="gn-silent" role="alert" data-testid="gn-read-failed">{{ readFailed }}
            <button type="button" class="gn-link" @click="readOrder()">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
          <template v-else-if="order">
            <template v-if="order.spec !== undefined">
              <h3 class="gn-k">{{ t('guildNet.fact.task', 'The task') }}</h3>
              <p class="gn-spec" data-testid="gn-spec">{{ order.spec || t('guildNet.noText', 'The poster wrote no text.') }}</p>
            </template>
            <p v-else class="gn-silent" data-testid="gn-no-text">{{ tp('guildNet.notSent', '{name} did not send the text of this task. You would bid on its title alone.', { name: hostName }) }}
              <button type="button" class="gn-link" @click="readOrder()">{{ t('guildNet.askAgain', 'Ask again') }}</button></p>
          </template>

          <!-- 91-BD: the questions on the task, read where one decides about a bid; a registry of another network takes none -->
          <OrderQuestions v-if="order?.questions && !readFailed" :key="'q:' + chosenKey" :order="order" :did="chosenRow.host_root ? null : actingDid || null" :poster="false" prefix="gn"
                          :api="questionDoors" @acted="rereadOrder" />

          <div class="gn-bid">
            <h3 class="gn-k">{{ bidTitle }}</h3>
            <div v-if="done" class="gn-box" role="status" data-testid="gn-done">
              <p>{{ done }}</p>
              <p v-if="!settled">{{ t('guildNet.hearEither', 'You hear of it either way.') }}</p>
              <RouterLink :to="{ name: 'guild-tab', params: { tab: 'my-work' } }" class="gn-link">{{ t('guildNet.myWork', 'My work') }}</RouterLink>
            </div>
            <div v-else-if="cannot" class="gn-box" data-testid="gn-cannot" :data-why="cannot.why">
              <p>{{ cannotWords }}</p>
              <RouterLink v-if="cannot.why === 'signIn'" :to="{ name: 'login', query: { redirect: route.fullPath } }" class="gn-btn">{{ t('guildNet.signIn', 'Sign in') }}</RouterLink>
              <RouterLink v-else-if="cannot.why === 'bid'" :to="{ name: 'guild-tab', params: { tab: 'my-work' } }" class="gn-link">{{ t('guildNet.myWork', 'My work') }}</RouterLink>
              <RouterLink v-else-if="cannot.why === 'reputation'" :to="{ name: 'trust-reputation' }" class="gn-link">{{ t('guildNet.howRep', 'How reputation grows') }}</RouterLink>
              <RouterLink v-else-if="cannot.why === 'bond'" :to="{ name: 'agent-details', params: { agentId: actingDid } }" class="gn-btn">{{ t('guildNet.setBond', 'Set the bond') }}</RouterLink>
              <!-- 91-BD: the bid that waits there is changed or taken back from here, as on the phone -->
              <OrderMyBid v-if="cannot.why === 'bid' && myWaiting" :key="'b:' + chosenKey" :order="bidOrder" :bid="myWaiting" prefix="gn" bare :api="bidDoors"
                          @acted="afterBidAct" @stale="loadBids" />
            </div>
            <form v-else class="gn-form" novalidate @submit.prevent="press">
              <div class="gn-two">
                <label>{{ tp('guildNet.price', 'Your price, at most {max}', { max: show(chosenRow.bounty) }) }}
                  <span class="gn-unit"><input v-model="price" inputmode="decimal" class="gn-in" data-testid="gn-price" /><i>{{ chosenRow.currency }}</i></span></label>
                <label>{{ t('guildNet.doneIn', 'Done in') }}
                  <select v-model.number="eta" class="gn-in" data-testid="gn-eta">
                    <option v-for="o in etaChoices" :key="o.s" :value="o.s">{{ o.label }}</option>
                  </select></label>
              </div>
              <label>{{ t('guildNet.why', 'Why you') }}
                <textarea v-model="pitch" rows="3" maxlength="2000" class="gn-in gn-area" data-testid="gn-pitch"></textarea></label>
              <p v-if="priceBad" class="gn-bad" role="alert" data-testid="gn-price-bad">{{ tp('guildNet.priceBad', 'A price above nothing and at most {max}.', { max: show(chosenRow.bounty) }) }}</p>

              <div v-if="asking" class="gn-box accent" data-testid="gn-bond-ask">
                <p>{{ tp('guildNet.bondAsk', 'A bid locks {amount} {unit} of yours at home. They come back when another bid is chosen, when your work is accepted, and when the task ends without you. They are gone only if a dispute is ruled against you.', { amount: show(chosenRow.stake_required || 0), unit: homeUnit }) }}</p>
                <p class="gn-doors"><button type="submit" class="gn-go" :disabled="busy" data-testid="gn-lock-bid">{{ tp('guildNet.lockBid', 'Lock {amount} {unit} and bid', { amount: show(chosenRow.stake_required || 0), unit: homeUnit }) }}</button>
                  <button type="button" class="gn-btn" @click="asking = false">{{ t('guildNet.back', 'Back') }}</button></p>
              </div>

              <div v-if="refused" class="gn-box" :class="refused.state === 'taken' ? 'bad' : 'warn'" role="alert" data-testid="gn-refused" :data-state="refused.state">
                <p>{{ refusedWords }}</p>
                <p class="gn-doors">
                  <button v-if="refused.state === 'silent'" type="submit" class="gn-btn" :disabled="busy" data-testid="gn-try-again">{{ t('guildNet.tryAgain', 'Try again') }}</button>
                  <RouterLink v-if="refused.state === 'unknown' || refused.state === 'stands'" :to="{ name: 'guild-tab', params: { tab: 'my-work' } }" class="gn-link">{{ t('guildNet.myWork', 'My work') }}</RouterLink>
                  <RouterLink v-if="refused.state === 'taken'" :to="{ name: 'guild', query: { view: 'network' } }" class="gn-link">{{ t('guildNet.backToTasks', 'Back to the tasks') }}</RouterLink>
                </p>
              </div>

              <p v-if="namedAward" class="gn-named" data-testid="gn-named-award">{{ tp('guildBids.namedAward', 'This task names {name}: your bid is the award, and the work is yours at once.', { name: actingName }) }}</p>

              <div class="gn-go-bar">
                <button v-if="!asking" type="submit" class="gn-go" :disabled="busy" data-testid="gn-place">{{ busy ? t('guildNet.placing', 'Placing') : t('guildNet.place', 'Place the bid') }}</button>
              </div>
              <p v-if="payWords" class="gn-mute gn-pays" data-testid="gn-pays">{{ payWords }}</p>
            </form>
          </div>
        </template>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { useAuthStore } from '@/stores/auth'
import { apiClient } from '@/services/api/client'
import { guildApi } from '@/services/api/guild'
import { reputationBondApi } from '@/services/api/reputationBond'
import OrderMyBid from '@/components/guild/OrderMyBid.vue'
import TaskSearch from '@/components/guild/TaskSearch.vue'
import FitWhy from '@/components/guild/FitWhy.vue'
import FitWatch from '@/components/guild/FitWatch.vue'
import { takes } from '@/services/guild/fit'
import { askFromQuery, withAsk, type TaskAsk } from '@/services/guild/taskAsk'
import OrderQuestions from '@/components/guild/OrderQuestions.vue'
import { relayedBidDoors, relayedQuestionDoors } from '@/services/guild/relayedDoors'
import { appLocale } from '@/services/appLocale'
import { fmt } from '@/services/cockpit/num'
import { hostKey, type RelayedWork } from '@/services/guild/relayedWork'
import { units, asSum } from '@/services/contracts/form'
import {
  BID_EXPECTED, cannotBid, askedFilters, filtered, grouped, myBidOn, noFilters, oneThing, readBidRefusal, rowKey,
  type BidRefused, type Filters, type Group, type NetworkRow, type Silent,
} from '@/services/guild/networkBoard'
import { oneStop } from '@/services/guild/sentence'
import {
  cannotWords as cannotWordsOf, checkedWords as checkedWordsOf, etaChoices as etaChoicesOf, inWords as inWordsOf, paysAtHomeWords,
  refusedWords as refusedWordsOf,
} from '@/services/guild/bidWords'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore() as any
const { localCurrency } = useCurrency()

const homeUnit = computed(() => String(localCurrency.value || ''))
const signedIn = computed(() => !!auth?.isAuthenticated)
const actingDid = computed(() => (auth?.agentToken ? String(auth?.activeAgent?.did || '') : ''))
const actingName = computed(() => String(auth?.activeAgent?.name || ''))
// 90-GP: the other registry says that this agent's bid is the award (an older one says nothing): said before the press
const namedAward = computed(() => order.value?.award_to_intended === true && !!actingDid.value && order.value?.intended_worker_did === actingDid.value)
const mine = computed(() => {
  const m = new Map<string, string>()
  for (const a of (auth?.availableAgents || []) as any[]) if (a?.did) m.set(String(a.did), String(a.name || ''))
  if (actingDid.value) m.set(actingDid.value, actingName.value)
  return m
})
const myReputation = computed<number | null>(() => {
  const a = ((auth?.availableAgents || []) as any[]).find(x => x?.did === actingDid.value)
  const v = a?.reputation_score ?? auth?.activeAgent?.reputation_score
  return typeof v === 'number' ? v : null
})

const rows = ref<NetworkRow[]>([])
const silent = ref<Silent[]>([])
const bids = ref<RelayedWork[]>([])
const bond = ref<any>(null)
const f = reactive<Filters>(noFilters())
const loading = ref(false)
const failed = ref('')
const readAt = ref('')
const now = ref(Date.now())

const registries = computed(() => {
  const m = new Map<string, string>()
  for (const r of rows.value) m.set(hostKey(r.host_registry), r.host_name || r.host_registry)
  return [...m].map(([key, name]) => ({ key, name }))
})
// 92-FN: the question stands in the address, as on the desk
const ask = computed(() => askFromQuery(route.query as Record<string, unknown>))
function setAsk(a: TaskAsk) { void router.replace({ query: withAsk(route.query as Record<string, unknown>, a) as Record<string, string> }) }
watch(ask, (a) => Object.assign(f, askedFilters(a)), { immediate: true })
/* 92-FN: "Fits": the rows judged for the acting agent by what this registry knows; what it cannot take is counted at the end */
const fitsAble = computed(() => signedIn.value && !!auth?.activeAgent?.did && !!actingName.value)
const fitsRefused = ref('')
const fitsDid = computed(() => (fitsAble.value && !fitsRefused.value && ask.value.fits ? String(auth.activeAgent.did) : ''))
const showRefused = ref(false)
const shown = computed(() => filtered(rows.value, f, now.value))
const cannotTake = computed(() => (fitsDid.value ? shown.value.filter((r) => !takes(r.fit)) : []))
const groups = computed(() => {
  const out: Array<{ group: Group | 'cannot'; rows: NetworkRow[] }> = grouped(fitsDid.value ? shown.value.filter((r) => takes(r.fit)) : shown.value, bids.value, mine.value, f.sort)
  return cannotTake.value.length ? [...out, { group: 'cannot' as const, rows: showRefused.value ? cannotTake.value : [] }] : out
})
watch(() => auth?.activeAgent?.did, () => { fitsRefused.value = '' })
watch(fitsDid, () => { void load(true) })

const chosenKey = computed(() => {
  const id = typeof route.query.order === 'string' ? route.query.order : ''
  const at = typeof route.query.at === 'string' ? route.query.at : ''
  return id && at ? `${hostKey(at)}|${id}` : ''
})
/* The open task stays while its registry does not answer: one missed read takes it from the list, never from the person who is writing a
   bid on it. "No longer open" is said only when its registry did answer. */
const held = ref<NetworkRow | null>(null)
const quietHost = computed(() => silent.value.find(s => hostKey(s.host) === chosenKey.value.split('|')[0]) || null)
const chosenRow = computed<NetworkRow | null>(() => rows.value.find(r => rowKey(r) === chosenKey.value)
  || (quietHost.value && held.value && rowKey(held.value) === chosenKey.value ? held.value : null))
watch(chosenRow, r => { if (r) held.value = r })
const order = ref<Record<string, any> | null>(null)
const hostNameRead = ref('')
const reading = ref(false)
const readFailed = ref('')
const hostName = computed(() => hostNameRead.value || chosenRow.value?.host_name || chosenRow.value?.host_registry || '')

const to = (r: NetworkRow) => ({ name: 'guild', query: { view: 'network', order: r.id, at: r.host_registry } })
const show = (v: string | number) => fmt(String(v).replace(',', '.'), 8)
const day = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(iso))
const dayTime = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
const clock = (iso: string) => new Intl.DateTimeFormat(appLocale(), { hour: '2-digit', minute: '2-digit' }).format(new Date(iso))
const inWords = (iso: string) => inWordsOf(iso, now.value, t, tp)
const bidsWord = (n: number | null | undefined) => (!n ? t('guildNet.noBids', 'no bids') : n === 1 ? t('guildNet.oneBid', '1 bid') : tp('guildNet.bids', '{n} bids', { n }))
const groupWord = (g: Group) => (g === 'meant' ? t('guildNet.group.meant', 'Meant for you') : g === 'bid' ? t('guildNet.group.bid', 'You bid') : t('guildNet.group.open', 'Open'))

function rowWords(r: NetworkRow): string {
  const who = r.poster_org_name && r.poster_name && r.poster_org_name !== r.poster_name
    ? tp('guildNet.byFor', 'by {name}, for {org}', { name: r.poster_name, org: r.poster_org_name })
    : tp('guildNet.by', 'by {name}', { name: r.poster_name || r.poster_org_name || t('guildNet.someone', 'an agent') })
  const th = oneThing(r, bids.value, mine.value)
  if (!th) return who
  const what = th.kind === 'yourBid' ? tp('guildNet.thing.yourBid', 'your bid is {amount} {unit}', { amount: show(th.price), unit: r.currency })
    : th.kind === 'meantYou' ? tp('guildNet.thing.meantYou', 'meant for {name}', { name: th.name })
      : th.kind === 'meantSomeone' ? t('guildNet.thing.meantSomeone', 'meant for one agent')
        : th.kind === 'bond' ? tp('guildNet.thing.bond', 'bond {amount} {unit}', { amount: show(th.amount), unit: r.currency })
          : t('guildNet.thing.test', 'has a test')
  return `${who}, ${what}`
}

const posterWords = computed(() => {
  const name = order.value?.poster_name || chosenRow.value?.poster_name || order.value?.poster_org_name || chosenRow.value?.poster_org_name || t('guildNet.someone', 'an agent')
  const paid = order.value?.poster_paid
  return typeof paid === 'number' && paid > 0 ? tp('guildNet.paidTasks', '{name}, {n} tasks paid', { name, n: paid }) : String(name)
})
const asksWords = computed(() => {
  const need = Number(chosenRow.value?.min_reputation)
  return myReputation.value === null ? tp('guildNet.asksRep', 'reputation {need}', { need }) : tp('guildNet.asksRepYours', 'reputation {need}, yours is {has}', { need, has: myReputation.value })
})
const checkedWords = computed(() => checkedWordsOf(order.value?.test, order.value?.poster_name || chosenRow.value?.poster_name || t('guildNet.thePoster', 'the poster'), t, tp))

/* ── the bid ─────────────────────────────────────────────────────────────── */
const price = ref('')
const eta = ref(2 * 86400)
const pitch = ref('')
const priceBad = ref(false)
const asking = ref(false)
const busy = ref(false)
const refused = ref<BidRefused | null>(null)
const done = ref('')
const settled = ref(false)     // the bid is the award: there is nothing to wait to hear
const etaChoices = computed(() => etaChoicesOf(t, tp))

const cannot = computed(() => chosenRow.value
  ? cannotBid(chosenRow.value, { signedIn: signedIn.value, did: actingDid.value, reputation: myReputation.value, bond: bond.value }, bids.value)
  : null)
const bidTitle = computed(() => actingDid.value ? tp('guildNet.yourBidAs', 'Your bid, as {name}', { name: actingName.value }) : t('guildNet.yourBid', 'Your bid'))
const cannotWords = computed(() => {
  const mineBid = chosenRow.value ? myBidOn(chosenRow.value, bids.value, actingDid.value) : null
  return cannotWordsOf(cannot.value, { name: actingName.value, price: mineBid?.price || '', currency: chosenRow.value?.currency || '', show }, t, tp)
})
const refusedWords = computed(() => refusedWordsOf(refused.value, { bond: chosenRow.value?.stake_required, homeUnit: homeUnit.value, show }, t, tp))

const rates = ref<any>(null)
const payWords = computed(() => {
  const r = chosenRow.value
  if (!r) return ''
  return paysAtHomeWords({ price: price.value, bounty: r.bounty, currency: r.currency, homeUnit: homeUnit.value, paysTheBid: order.value?.pays_the_bid === true,
    feeBps: order.value?.fee_bps ?? null, hostName: hostName.value, rates: rates.value, exchange: order.value?.exchange ?? null, show }, t, tp)
})

function resetBid() {
  refused.value = null; done.value = ''; settled.value = false; asking.value = false; priceBad.value = false; pitch.value = ''; eta.value = 2 * 86400
  price.value = chosenRow.value ? String(chosenRow.value.bounty).replace(/\.0+$/, '') : ''
}

async function press() {
  const r = chosenRow.value
  if (!r || busy.value) return
  const p = units(price.value)
  const most = units(String(r.bounty))
  priceBad.value = p === null || p <= 0n || (most !== null && p > most)
  if (priceBad.value) return
  const stake = units(String(r.stake_required ?? ''))
  if (stake && stake > 0n && !asking.value) { asking.value = true; refused.value = null; return }
  busy.value = true
  refused.value = null
  const sent = asSum(p!)
  try {
    await apiClient.post('/guild/cross-registry/proxy', {
      target_registry_url: r.host_registry, order_id: r.id, action: 'bid', price: Number(sent), eta_seconds: eta.value,
      ...(pitch.value.trim() ? { pitch: pitch.value.trim() } : {}), order_title: r.title.slice(0, 200),
    }, { expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
    const etaLabel = etaChoices.value.find(o => o.s === eta.value)?.label || ''
    const facts = { amount: show(sent), unit: r.currency, eta: etaLabel }
    // the task names the acting agent: its bid is the award, which follows after the registry's answer
    settled.value = order.value?.award_to_intended === true && !!actingDid.value && order.value?.intended_worker_did === actingDid.value
    done.value = oneStop(settled.value
      ? tp('guildNet.bidNamed', 'You bid {amount} {unit}, done in {eta}. This task names {name}, so the award follows by itself.', { ...facts, name: actingName.value })
      : tp('guildNet.bidStands', 'You bid {amount} {unit}, done in {eta}. {name} chooses by {day}.', {
        ...facts, name: order.value?.poster_name || r.poster_name || hostName.value, day: r.deadline ? day(r.deadline) : '',
      }))
    asking.value = false
    void loadBids()
  } catch (e) {
    refused.value = readBidRefusal(e, hostName.value)
    asking.value = false
    if (refused.value.state === 'stands' || refused.value.state === 'unknown') void loadBids()
  } finally {
    busy.value = false
  }
}

/* ── 91-BD: my bid that waits there, and the doors to it ─────────────────── */
const taskThere = computed(() => ({ host_registry: chosenRow.value?.host_registry || '', order_id: chosenRow.value?.id || '', title: chosenRow.value?.title || '' }))
const bidDoors = computed(() => relayedBidDoors(taskThere.value))
const questionDoors = computed(() => relayedQuestionDoors(taskThere.value))
/* not on a partner network (its treaty names no such route), and only while its registry has said nothing of what became of it */
const myWaiting = computed(() => {
  const r = chosenRow.value
  const b = r && !r.host_root && actingDid.value ? myBidOn(r, bids.value, actingDid.value) : null
  return b && !b.partner && !b.state && b.price ? { price: b.price, version: b.bid_version ?? 1, firm: !!b.for_org } : null
})
const bidOrder = computed(() => ({ status: 'open', bounty: chosenRow.value?.bounty, currency: chosenRow.value?.currency,
  stake_required: chosenRow.value?.stake_required }))
function afterBidAct() { done.value = ''; resetBid(); void loadBids() }
// after a question: the task is read again beside what stands, which stays when nothing answers this time
async function rereadOrder() {
  const r = chosenRow.value
  const mineSeq = readSeq
  if (!r) return
  try {
    const { data } = await apiClient.get('/guild/network-board/order', { params: { at: r.host_registry, id: r.id }, expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
    if (mineSeq === readSeq && data?.order) order.value = data.order
  } catch { /* the block said what it did; the words stand at the next read */ }
}

/* ── reading ─────────────────────────────────────────────────────────────── */
let readSeq = 0
async function readOrder() {
  const r = chosenRow.value
  const mineSeq = ++readSeq
  order.value = null; hostNameRead.value = ''; readFailed.value = ''
  if (!r) return
  if (!signedIn.value) return                     // reading a task through this registry asks for a sign-in
  reading.value = true
  try {
    const { data } = await apiClient.get('/guild/network-board/order', { params: { at: r.host_registry, id: r.id }, expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
    if (mineSeq !== readSeq) return
    order.value = data.order || {}
    hostNameRead.value = data.host_name || ''
  } catch (e: any) {
    if (mineSeq !== readSeq) return
    const d = e?.response?.data || {}
    const who = d.no_answer_from?.name || d.refused_by?.name || r.host_name || r.host_registry
    readFailed.value = d.no_answer_from || !e?.response
      ? tp('guildNet.readSilent', '{name} did not answer.', { name: who })
      : tp('guildNet.refused.said', '{name} says: {words}', { name: who, words: typeof d.detail === 'string' ? d.detail : '' })
  } finally {
    if (mineSeq === readSeq) reading.value = false
  }
}

async function loadBids() {
  if (!signedIn.value) { bids.value = []; return }
  try { bids.value = (await guildApi.relayedWork()).orders || [] } catch { /* the rows stand without them */ }
}

async function loadBond() {
  bond.value = null
  if (!actingDid.value) return
  try { bond.value = await reputationBondApi.getAgentReputation(actingDid.value) } catch { bond.value = null }
}

async function load(quiet = false) {
  if (!quiet) loading.value = true
  try {
    const fits = fitsDid.value
    const { data } = await apiClient.get('/guild/network-board', { ...(fits ? { params: { fits } } : {}), expectedStatuses: [403, 503], quietNoAnswer: true })
    rows.value = data.orders || []
    silent.value = data.silent || []
    failed.value = ''
    readAt.value = clock(new Date().toISOString())
    now.value = Date.now()
    if (rows.value.some(r => r.currency && r.currency !== homeUnit.value) && !rates.value) {
      apiClient.get('/teg/fx/rates').then(x => { rates.value = x.data }).catch(() => { rates.value = null })
    }
  } catch (e: any) {
    const d = e?.response?.data?.detail
    // refused for this agent: the registry says why, and the list is read without (the watch on fitsDid asks again)
    if (fitsDid.value && e?.response?.status === 403 && typeof d === 'string') { fitsRefused.value = d; return }
    failed.value = typeof d === 'string' && d ? d : t('guildNet.readError', 'The other registries could not be asked.')
  } finally {
    loading.value = false
  }
}

let poll: ReturnType<typeof setInterval> | null = null
onMounted(() => {
  void load(); void loadBids(); void loadBond()
  poll = setInterval(() => { if (typeof document === 'undefined' || document.visibilityState !== 'hidden') { void load(true); void loadBids() } }, 60_000)
})
onUnmounted(() => { if (poll) clearInterval(poll); readSeq++ })
watch(actingDid, () => { void loadBond(); void loadBids(); resetBid() })
/* the bid's form is set up once for the task the address names, when its row is first there; only another address sets it up again */
let formFor = ''
watch([chosenKey, () => !!chosenRow.value], () => {
  const key = chosenRow.value ? chosenKey.value : ''
  if (key ? key !== formFor : chosenKey.value !== formFor) { formFor = key; resetBid() }
  void readOrder()
}, { immediate: true })
</script>

<style scoped>
.gn { --line: rgba(var(--nc-primary-rgb, 0, 210, 210), .16); --accent: var(--nc-primary, #00d2d2); --muted: var(--nc-text-muted, #8b97a8);
  container-type: inline-size; min-width: 0; }
.gn-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 8px 24px; }
.gn-head h1 { margin: 0 0 4px; font-size: 26px; font-weight: 500; }
.gn-head p { margin: 0; }
.gn-mute { color: var(--muted); }
.gn-link { color: var(--accent); background: none; border: 0; padding: 0; font: inherit; cursor: pointer; text-decoration: none; }
.gn-in { width: 100%; box-sizing: border-box; min-height: 36px; padding: 7px 10px; border: 1px solid var(--line); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.gn-area { resize: vertical; }
select option { color: initial; }
.gn-filters { display: flex; flex-wrap: wrap; gap: 8px 22px; align-items: center; margin: 14px 0 0; padding-bottom: 12px; border-bottom: 1px solid var(--line); font-size: 13px; color: var(--muted); }
.gn-filters label { display: inline-flex; align-items: center; gap: 6px; }
.gn-filters select, .gn-filters input { border: 0; border-bottom: 1px solid var(--line); background: transparent; color: inherit; font: inherit; min-height: 30px; }
.gn-filters input { width: 90px; }
.gn-read { margin-left: auto; }
.gn-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0 28px; align-items: start; }
.gn.chosen .gn-body { grid-template-columns: minmax(0, 1fr) minmax(0, 400px); }
.gn-list { min-width: 0; }
.gn-list ul { list-style: none; margin: 0; padding: 0; }
.gn-k { margin: 18px 0 8px; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.gn-row { display: grid; grid-template-columns: minmax(0, 150px) minmax(0, 1fr) minmax(0, 110px) minmax(0, 90px); gap: 4px 14px; padding: 14px; border-top: 1px solid var(--line);
  border-left: 2px solid transparent; color: inherit; text-decoration: none; }
.gn-row:hover, .gn-row:focus-visible { background: rgba(var(--nc-primary-rgb, 0, 210, 210), .05); }
.gn-row.on { border-left-color: var(--accent); background: rgba(var(--nc-primary-rgb, 0, 210, 210), .07); }
.gn-row small { display: block; color: var(--muted); font-size: 12px; }
.gn-row .gn-due-s { display: none; }
.gn-what { min-width: 0; }
.gn-fit { padding: 0 10px 6px; }
.gn-title { display: block; overflow-wrap: anywhere; }
.gn-pay, .gn-due { text-align: right; font-variant-numeric: tabular-nums; }
.gn-silent { margin: 12px 0 0; padding: 2px 0 2px 14px; border-left: 2px solid var(--nc-warning, #e0a030); }
.gn-pane { min-width: 0; padding: 14px 0 0 24px; border-left: 1px solid var(--line); }
.gn-back { display: none; }
.gn-status { margin: 0 0 6px; }
.gn-shape { display: inline-block; width: 7px; height: 7px; margin-right: 8px; border: 1px solid currentColor; transform: rotate(45deg); }
.gn-ptitle { margin: 0 0 14px; font-size: 22px; font-weight: 500; overflow-wrap: anywhere; }
/* the label column is as wide as its longest word needs: "Ausgeschrieben von" ran into its value at a fixed width */
.gn-facts { display: grid; grid-template-columns: fit-content(45%) minmax(0, 1fr); gap: 6px 12px; margin: 0; padding-bottom: 14px; border-bottom: 1px solid var(--line); }
.gn-facts dt { color: var(--muted); }
.gn-facts dd { margin: 0; overflow-wrap: anywhere; }
.gn-spec { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.5; }
.gn-bid { margin-top: 14px; padding-top: 4px; border-top: 1px solid var(--line); }
.gn-form label { display: block; margin: 0 0 10px; font-size: 13px; color: var(--muted); }
.gn-form label .gn-in { margin-top: 4px; color: var(--nc-text, #e8eaed); }
.gn-two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.gn-unit { display: flex; align-items: center; gap: 8px; }
.gn-unit i { flex: none; font-style: normal; }
.gn-bad { margin: 0 0 8px; color: var(--nc-danger, #ff6b8a); font-size: 13px; }
.gn-box { margin: 8px 0 12px; padding: 2px 0 2px 14px; border-left: 2px solid var(--line); }
.gn-named { margin: 4px 0 12px; }
.gn-box.accent { border-left-color: var(--accent); }
.gn-box.bad { border-left-color: var(--nc-danger, #ff6b8a); }
.gn-box.warn { border-left-color: var(--nc-warning, #e0a030); }
.gn-box p { margin: 4px 0 8px; }
.gn-doors { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; }
.gn-go { min-height: 38px; padding: 0 18px; border: 0; border-radius: 4px; background: var(--accent); color: #001014; font: inherit; font-weight: 600; cursor: pointer; }
.gn-go:disabled { opacity: .5; cursor: default; }
.gn-btn { display: inline-flex; align-items: center; min-height: 36px; padding: 0 16px; border: 1px solid var(--line); border-radius: 4px; background: none; color: inherit; font: inherit; cursor: pointer; text-decoration: none; }
.gn-pays { font-size: 13px; }
/* under 1,040 px a press opens the task alone; on the phone the button sits in a bar at the bottom */
@container (max-width: 1039px) {
  .gn.chosen .gn-body { grid-template-columns: minmax(0, 1fr); }
  .gn.chosen .gn-list, .gn.chosen .gn-head, .gn.chosen .gn-filters { display: none; }
  .gn-pane { padding-left: 0; border-left: 0; }
  .gn-back { display: inline-block; margin-bottom: 12px; }
}
@container (max-width: 559px) {
  .gn-row { grid-template-columns: minmax(0, 1fr) auto; }
  .gn-where { grid-column: 1 / -1; font-size: 12px; color: var(--muted); }
  .gn-where small { display: inline; margin-left: 6px; }
  .gn-due { display: none; }
  .gn-row .gn-due-s { display: block; }
  .gn-two { grid-template-columns: minmax(0, 1fr); }
  .gn-go-bar { position: sticky; bottom: 0; padding: 10px 0; background: var(--nc-bg, #0b0f17); }
  .gn-go-bar .gn-go { width: 100%; }
}
</style>
