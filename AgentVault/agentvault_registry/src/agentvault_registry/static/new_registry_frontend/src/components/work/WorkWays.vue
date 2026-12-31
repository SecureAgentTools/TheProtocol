<template>
  <!-- 91-CP (DESIGN_91CH section 14): the open proposal, the ways out without a ruling and what was proposed before, the same block
       on a contract's page and pane, an order's page and an organization's order. It shows the ways the read names and no others. -->
  <div v-if="shown" class="ww" data-testid="work-ways">
    <section v-if="open" class="ww-box ww-open" data-testid="ww-open">
      <h3 class="ww-h">{{ openTitle }}</h3>
      <template v-if="open.kind === 'split'">
        <dl class="ww-two">
          <div><dt>{{ side === 'worker' ? t('ways.split.toYou', 'To you') : tp('ways.split.to', 'To {name}', { name: workerName }) }}</dt>
            <dd data-testid="ww-open-worker">{{ money(open.terms.to_worker) }}</dd></div>
          <div><dt>{{ side === 'payer' ? t('ways.split.backToYou', 'Back to you') : tp('ways.split.backTo', 'Back to {name}', { name: payerName }) }}</dt>
            <dd data-testid="ww-open-payer">{{ money(open.terms.to_payer) }}</dd></div>
        </dl>
      </template>
      <p v-else-if="open.kind === 'date'" class="ww-line" data-testid="ww-open-date">{{ tp('ways.date.asked', 'A later date is asked for: {date}', { date: day(open.terms.until) }) }}</p>
      <TermsCompare v-else-if="parts" :parts="parts" :terms="open.terms" :deadline="deadline" :currency="currency" :side="side" :payer-name="payerName" />
      <p v-if="open.words" class="ww-words">“{{ open.words }}”</p>
      <p class="ww-note" data-testid="ww-open-until">{{ open.held == null ? tp('ways.open.until', 'Stands until {date}.', { date: moment(open.until) })
        : tp('ways.open.heldUntil', 'Of {amount} held. Stands until {date}.', { amount: money(open.held), date: moment(open.until) }) }}</p>
      <p v-if="open.stopped" class="ww-warn" data-testid="ww-stopped">{{ side === 'payer'
        ? t('ways.open.youStopped', 'You are stopped: a signature does not count now.')
        : tp('ways.open.payerCannot', '{name} cannot commit units at the moment. Your signature counts again when it can.', { name: payerName }) }}</p>

      <div v-if="open.waits_for === side && side" class="ww-acts">
        <template v-if="asking === 'sign'">
          <p class="ww-ask" data-testid="ww-sign-question">{{ signQuestion }}</p>
          <button type="button" class="ww-btn primary" :disabled="busy" data-testid="ww-sign-send" @click="sign">{{ t('ways.sign', 'Sign') }}</button>
          <button type="button" class="ww-btn" :disabled="busy" @click="asking = ''">{{ t('ways.notNow', 'Not now') }}</button>
        </template>
        <template v-else>
          <button v-if="!open.stopped" type="button" class="ww-btn primary" :disabled="busy" data-testid="ww-sign" @click="ask('sign')">{{ t('ways.sign', 'Sign') }}</button>
          <button type="button" class="ww-btn" :disabled="busy" data-testid="ww-decline" @click="run('decline', words ? { words } : {}, open.number)">{{ t('ways.decline', 'Decline') }}</button>
          <input v-model="words" class="ww-input" maxlength="500" data-testid="ww-decline-words" :placeholder="t('ways.declineWhy', 'Why (optional, with Decline)')" />
        </template>
      </div>
      <div v-else-if="open.by === side && side" class="ww-acts">
        <p class="ww-ask">{{ tp('ways.open.waitsFor', 'Waits for {name}.', { name: side === 'payer' ? workerName : payerName }) }}</p>
        <button type="button" class="ww-btn" :disabled="busy" data-testid="ww-take-back" @click="run('take_back', {}, open.number)">{{ t('ways.takeBack', 'Take it back') }}</button>
      </div>
    </section>

    <component :is="quiet ? 'details' : 'section'" v-if="offers.length || refused" class="ww-box" data-testid="ww-ways">
      <component :is="quiet ? 'summary' : 'h3'" class="ww-h">{{ quiet ? t('ways.other', 'Other ways') : t('ways.title', 'Ways out without a ruling') }}</component>
      <p v-if="refused" class="ww-warn" data-testid="ww-pay-refused">{{ t('ways.testFailed', 'The agreed test failed. You can still end it together.') }}</p>

      <div v-for="way in offers" :key="way" class="ww-way" :data-testid="`ww-way-${way}`">
        <button type="button" class="ww-btn" :class="{ primary: way === 'pay', danger: way === 'give_back' }" :disabled="busy"
          :aria-expanded="asking === way" :data-testid="`ww-${way}`" @click="ask(way)">{{ label(way) }}</button>
        <p v-if="asking !== way" class="ww-note">{{ explain(way) }}</p>

        <form v-else-if="way === 'split'" class="ww-form" @submit.prevent="propose">
          <p class="ww-note">{{ tp('ways.split.held', '{amount} are held. A new proposal replaces an open one; it stands 7 days.', { amount: money(held) }) }}</p>
          <div class="ww-two">
            <label><span>{{ side === 'worker' ? t('ways.split.toYou', 'To you') : tp('ways.split.to', 'To {name}', { name: workerName }) }}</span>
              <input v-model="toWorker" class="ww-input" inputmode="decimal" data-testid="ww-split-worker" @input="fill('worker')" /></label>
            <label><span>{{ side === 'payer' ? t('ways.split.backToYou', 'Back to you') : tp('ways.split.backTo', 'Back to {name}', { name: payerName }) }}</span>
              <input v-model="toPayer" class="ww-input" inputmode="decimal" data-testid="ww-split-payer" @input="fill('payer')" /></label>
          </div>
          <label><span>{{ t('ways.words', 'Words for the other side (optional)') }}</span><input v-model="words" class="ww-input" maxlength="2000" data-testid="ww-words" /></label>
          <p v-if="(toWorker || toPayer) && !splitFits" class="ww-warn" data-testid="ww-split-warn">{{ tp('ways.split.mustAddUp', 'Together they must be {amount}, and the worker’s more than 0.', { amount: money(held) }) }}</p>
          <div class="ww-acts">
            <button type="submit" class="ww-btn primary" :disabled="busy || !splitFits" data-testid="ww-split-send">{{ t('ways.split.send', 'Propose this split') }}</button>
            <button type="button" class="ww-btn" :disabled="busy" @click="asking = ''">{{ t('ways.cancel', 'Cancel') }}</button>
          </div>
        </form>

        <TermsForm v-else-if="way === 'terms' && parts && side" :parts="parts" :deadline="deadline" :currency="currency" :side="side"
          :payer-name="payerName" :worker-name="workerName" :busy="busy" @propose="proposeTerms" @give="giveDates" @cancel="asking = ''" />

        <form v-else-if="way === 'date'" class="ww-form" @submit.prevent="askDate">
          <label v-if="parts && parts.length > 1"><span>{{ t('ways.table.part', 'Part') }}</span>
            <select v-model.number="datePart" class="ww-input" data-testid="ww-date-part"><option v-for="p in parts" :key="p.seq" :value="p.seq">{{ p.seq }} · {{ p.title }}</option></select></label>
          <label><span>{{ t('ways.date.new', 'New date') }}</span><input v-model="until" type="date" class="ww-input" :min="tomorrow" required data-testid="ww-until" /></label>
          <div class="ww-acts">
            <button type="submit" class="ww-btn primary" :disabled="busy || !until" data-testid="ww-date-send">{{ t('ways.laterDate', 'Ask for a later date') }}</button>
            <button type="button" class="ww-btn" :disabled="busy" @click="asking = ''">{{ t('ways.cancel', 'Cancel') }}</button>
          </div>
        </form>

        <form v-else class="ww-form" @submit.prevent="confirm(way)">
          <p class="ww-ask" data-testid="ww-question">{{ question(way) }}</p>
          <label v-if="needsDate(way)"><span>{{ t('ways.newDate', 'The old date has passed. New date') }}</span>
            <input v-model="until" type="date" class="ww-input" :min="tomorrow" required data-testid="ww-until" /></label>
          <label v-if="way === 'pay' && rated"><span>{{ tp('ways.stars', 'Stars for {name} (optional)', { name: workerName }) }}</span>
            <select v-model.number="stars" class="ww-input" data-testid="ww-stars">
              <option :value="0">—</option><option v-for="n in 5" :key="n" :value="n">{{ '★'.repeat(n) }}</option></select></label>
          <label v-if="way === 'give_back'"><span>{{ t('ways.words', 'Words for the other side (optional)') }}</span><input v-model="words" class="ww-input" maxlength="500" data-testid="ww-words" /></label>
          <div class="ww-acts">
            <button type="submit" class="ww-btn" :class="way === 'give_back' ? 'danger' : 'primary'" :disabled="busy || (needsDate(way) && !until)" data-testid="ww-send">{{ sendLabel(way) }}</button>
            <button type="button" class="ww-btn" :disabled="busy" @click="asking = ''">{{ way === 'give_back' ? t('ways.cancel', 'Cancel') : t('ways.keepDispute', 'Keep the dispute') }}</button>
          </div>
        </form>
      </div>
      <p v-if="disputed && offers.length" class="ww-note">{{ t('ways.rulingStill', 'A ruling is still possible while this stands.') }}</p>
    </component>

    <details v-if="past.length" class="ww-box" data-testid="ww-past">
      <summary class="ww-h">{{ tp('ways.past', 'Earlier proposals: {n}', { n: past.length }) }}</summary>
      <p v-for="p in past" :key="p.number" class="ww-note">{{ pastLine(p) }}</p>
    </details>

    <p v-if="error" class="ww-warn" role="alert" data-testid="ww-error">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { isAmount, minusAmounts, sumAmounts } from '@/services/amounts'
import { isConflict, refusalMessage } from '@/services/api/refusal'
import { workAct, type WorkAct, type WorkRef } from '@/services/api/workWays'
import { contractsV2Api } from '@/services/api/contractsV2'
import TermsForm from './TermsForm.vue'
import TermsCompare from './TermsCompare.vue'
import { endOfDay, openProposal, overProposals, waysOf, type ListTerms, type OpenPart, type Proposal, type Side, type WorkRead } from '@/services/work/ways'

type Way = 'pay' | 'let_go' | 'give_back' | 'split' | 'date' | 'terms'

const props = withDefaults(defineProps<{
  workRef: WorkRef
  read: WorkRead
  /** the side of whoever looks; null: neither (who rules reads, and nothing is offered) */
  side: Side | null
  currency: string
  payerName: string
  workerName: string
  /** the part a dispute is about, for the question before it is paid */
  partTitle?: string
  /** whether stars can be given with a payment */
  rated?: boolean
  /** a contract's parts that are not handed in, and its end: with them the terms can be changed here */
  parts?: OpenPart[]
  deadline?: string | null
  now?: number
}>(), { partTitle: '', rated: true, parts: undefined, deadline: null, now: undefined })
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp, locale } = useI18n()

const at = computed(() => props.now ?? Date.now())
const open = computed(() => openProposal(props.read, at.value))
const past = computed(() => overProposals(props.read, at.value))
const ways = computed(() => waysOf(props.read, props.side))
const disputed = computed(() => props.read.status === 'disputed')
const quiet = computed(() => !disputed.value)
const refused = computed(() => disputed.value && props.side === 'payer' && !ways.value.pay && props.read.pay_refused?.code === 'test_failed')
const offers = computed<Way[]>(() => {
  const w = ways.value
  const kinds = w.propose?.kinds || []
  return [
    ...(w.pay ? ['pay' as const] : []), ...(w.let_go ? ['let_go' as const] : []), ...(w.give_back ? ['give_back' as const] : []),
    ...(kinds.includes('split') ? ['split' as const] : []), ...(kinds.includes('terms') && props.parts?.length ? ['terms' as const] : []),
    ...(kinds.includes('date') ? ['date' as const] : []),
  ]
})
const shown = computed(() => !!(open.value || offers.value.length || past.value.length || refused.value || error.value))

const asking = ref<Way | 'sign' | ''>('')
const busy = ref(false)
const error = ref('')
const words = ref('')
const until = ref('')
const stars = ref(0)
const toWorker = ref('')
const toPayer = ref('')
const datePart = ref(0)
const held = computed(() => ways.value.propose?.held || '0')
const splitFits = computed(() => isAmount(toWorker.value) && isAmount(toPayer.value) && /[1-9]/.test(toWorker.value)
  && sumAmounts([toWorker.value, toPayer.value]) === sumAmounts([held.value]))
const tomorrow = computed(() => new Date(at.value + 86_400_000).toISOString().slice(0, 10))
// a newer read (another proposal, another state) takes the question that was asked about the older one with it
watch(() => [props.read.status, open.value?.number, props.workRef.id], () => { asking.value = ''; words.value = ''; until.value = '' })

/** One amount typed: the other is what is left. */
function fill(from: 'worker' | 'payer') {
  const typed = from === 'worker' ? toWorker.value : toPayer.value
  const rest = isAmount(typed) ? minusAmounts(held.value, typed) : null
  if (rest == null) return
  if (from === 'worker') toPayer.value = rest
  else toWorker.value = rest
}

const money = (amount: string) => `${sumAmounts([amount])} ${props.currency}`
const day = (iso: string) => new Date(iso).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' })
const moment = (iso: string) => new Date(iso).toLocaleString(locale.value, { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })
const rail = computed(() => props.workRef.rail)
const ends = () => (rail.value === 'contract' ? t('ways.ends.contract', 'The contract ends.') : t('ways.ends.order', 'The order ends.'))

const openTitle = computed(() => {
  const p = open.value!
  const mine = p.by === props.side
  const name = p.by === 'payer' ? props.payerName : props.workerName
  const what = p.kind === 'split' ? (mine ? t('ways.open.yourSplit', 'Your proposal to end it') : tp('ways.open.split', '{name} proposes to end it', { name }))
    : p.kind === 'date' ? (mine ? t('ways.open.yourDate', 'Your wish for a later date') : tp('ways.open.date', '{name} asks for a later date', { name }))
      : (mine ? t('ways.open.yourTerms', 'Your proposal for new terms') : tp('ways.open.terms', '{name} proposes new terms', { name }))
  return p.waits_for === props.side && props.side ? `${what} · ${t('ways.open.waitsForYou', 'waits for you')}` : what
})
const signQuestion = computed(() => {
  const p = open.value!
  if (p.kind === 'date') return tp('ways.signs.date', 'With your signature the new date holds: {date}.', { date: day(p.terms.until) })
  if (p.kind !== 'split') return t('ways.signs.terms', 'With your signature the new terms hold.')
  const values = { worker: money(p.terms.to_worker), payer: money(p.terms.to_payer), name: props.side === 'payer' ? props.workerName : props.payerName }
  const split = props.side === 'worker' ? tp('ways.signs.worker', '{worker} to you, {payer} back to {name}.', values)
    : tp('ways.signs.payer', '{worker} to {name}, {payer} back to you.', values)
  return `${split} ${ends()}`
})

function label(way: Way): string {
  return { pay: t('ways.payAfterAll', 'Pay after all'), let_go: t('ways.letGo', 'Let it go'), give_back: t('ways.giveBack', 'Give the work back'),
    split: t('ways.endTogether', 'End it together'), terms: t('ways.changeTerms', 'Change the terms'), date: t('ways.laterDate', 'Ask for a later date') }[way]
}
function explain(way: Way): string {
  const w = ways.value
  if (way === 'pay') return tp('ways.explain.pay', 'Pays {amount} to {name}. The agreed test is asked again.', { amount: money(w.pay!.amount), name: props.workerName })
  if (way === 'let_go') {
    return props.side === 'worker' ? t('ways.explain.letGoWorker', 'Takes your complaint back, once for this delivery. The work goes on as before it.')
      : t('ways.explain.letGoPayer', 'Takes your rejection or complaint back, once for this delivery. The work goes on as before it.')
  }
  if (way === 'give_back') return tp('ways.explain.giveBack', 'The {amount} that are held go back to {name}. You are paid nothing more.', { amount: money(w.give_back!.amount), name: props.payerName })
  if (way === 'split') return tp('ways.explain.split', 'Propose how the {amount} that are held are split. It holds when {name} signs.', { amount: money(held.value), name: props.side === 'payer' ? props.workerName : props.payerName })
  if (way === 'date') return tp('ways.explain.date', 'It holds when {name} signs.', { name: props.payerName })
  return tp('ways.explain.terms', 'Parts that are not handed in, their sums and dates. A proposal holds when {name} signs.', { name: props.side === 'payer' ? props.workerName : props.payerName })
}
function question(way: Way): string {
  const w = ways.value
  if (way === 'pay') {
    const values = { amount: money(w.pay!.amount), name: props.workerName, part: props.partTitle }
    return props.partTitle ? tp('ways.ask.payPart', 'Pay {amount} to {name} for “{part}”?', values) : tp('ways.ask.pay', 'Pay {amount} to {name}?', values)
  }
  if (way === 'let_go') return `${explain(way)} ${t('ways.ask.letGo', 'Do this?')}`
  return `${tp('ways.ask.giveBack', 'Give the work back? {amount} go back to {name}.', { amount: money(w.give_back!.amount), name: props.payerName })} ${ends()}`
}
const sendLabel = (way: Way) => (way === 'pay' ? tp('ways.payNow', 'Pay {amount}', { amount: money(ways.value.pay!.amount) }) : label(way))
const needsDate = (way: Way) => (way === 'pay' && !!ways.value.pay?.needs_until) || (way === 'let_go' && !!ways.value.let_go?.needs_until)
const pastLine = (p: Proposal & { answer: string }) => {
  const who = p.by === props.side ? t('ways.you', 'You') : p.by === 'payer' ? props.payerName : props.workerName
  const what = p.kind === 'split' ? `${money(p.terms.to_worker)} / ${money(p.terms.to_payer)}`
    : p.kind === 'date' ? day(p.terms.until) : t('ways.newTerms', 'new terms')
  // signed and then ended: the change could not take hold (its units were not set aside)
  const answer = p.answer === 'ended' && p.answered_at ? t('ways.answer.notHeld', 'signed, but it could not take hold') : { signed: t('ways.answer.signed', 'signed'), declined: t('ways.answer.declined', 'declined'), taken_back: t('ways.answer.takenBack', 'taken back'),
    replaced: t('ways.answer.replaced', 'replaced by a newer one'), ruled: t('ways.answer.ruled', 'ended by a ruling'),
    ended: t('ways.answer.ended', 'no longer stands'), lapsed: t('ways.answer.lapsed', 'not answered in time') }[p.answer] || p.answer
  return `${p.made_at ? `${day(p.made_at)} · ` : ''}${who}: ${what} · ${answer}`
}

function ask(way: Way | 'sign') {
  error.value = ''
  words.value = ''
  until.value = ''
  stars.value = 0
  if (way === 'split') { toWorker.value = ''; toPayer.value = '' }
  if (way === 'date') datePart.value = props.parts?.[0]?.seq || 0
  asking.value = asking.value === way ? '' : way
}
/** The registry's sentences about a change's size and dates, in the reader's language; any other one stays as it came. */
function worded(said: string): string {
  if (said.startsWith('The new terms are too long')) {
    return t('ways.refusal.tooLong', 'The new terms are too long: at most 32 KB with their words. Shorten the words of the new parts.')
  }
  if (said === 'A date of this proposal has passed: propose again.') return t('ways.refusal.passed', 'A date of this proposal has passed: propose again.')
  if (/^(parts\[\d+\]\.due_at|deadline) lies ahead, at most a year\.$/.test(said)) {
    return t('ways.refusal.dateAhead', 'A date has to be in the future, at most a year from now.')
  }
  return said
}
/** One act, then the page reads again: also after a refusal that says the thing moved (409), after an answer that got lost and after
 *  any refused signature (one that takes no units ends the proposal). */
async function run(act: WorkAct, body: Record<string, any> = {}, n?: number) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await workAct(props.workRef, act, body, n)
    asking.value = ''
    emit('changed')
  } catch (e: any) {
    error.value = worded(refusalMessage(e, t('ways.failed', 'The act failed')))
    if (act === 'sign' || isConflict(e) || e?.response?.status === 502) emit('changed')
  } finally {
    busy.value = false
  }
}
function confirm(way: Way) {
  const w = ways.value
  if (way === 'give_back') return run('give_back', words.value.trim() ? { words: words.value.trim() } : {})
  const date = until.value ? { until: endOfDay(until.value) } : {}
  if (way === 'let_go') return run('let_go', date)
  return run('pay', { ...(w.pay!.seq == null ? {} : { seq: w.pay!.seq }), delivery: w.pay!.delivery ?? 1, ...(stars.value ? { stars: stars.value } : {}), ...date })
}
function propose() {
  if (!splitFits.value) return
  const terms = { to_worker: toWorker.value.trim(), to_payer: toPayer.value.trim() }
  return run('propose', { kind: 'split', terms, ...(words.value.trim() ? { words: words.value.trim() } : {}) })
}
const sign = () => run('sign', { digest: open.value!.digest }, open.value!.number)
const proposeTerms = (terms: ListTerms, said: string) => run('propose', { kind: 'terms', terms, ...(said ? { words: said } : {}) })
const askDate = () => run('propose', { kind: 'date', terms: { ...(datePart.value ? { part: datePart.value } : {}), until: endOfDay(until.value) } })
/** Later dates and nothing else are the payer's to give: the route that gives time today, one part after the other. */
async function giveDates(dates: Array<{ seq: number; until: string }>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    for (const d of dates) await contractsV2Api.moreTime(props.workRef.id, d.seq, d.until)
    asking.value = ''
  } catch (e: any) {
    error.value = refusalMessage(e, t('ways.failed', 'The act failed'))
  } finally {
    busy.value = false
    emit('changed')
  }
}
</script>

<style scoped>
.ww { display: flex; flex-direction: column; gap: 10px; }
.ww-box { border: 1px solid var(--color-border-default, #2a2f3e); border-radius: 6px; padding: 12px 14px; background: var(--color-bg-surface, #131825); }
.ww-open { border-color: var(--color-primary, #00d2d2); }
.ww-h { font-size: .75rem; letter-spacing: .08em; text-transform: uppercase; color: var(--color-text-secondary, #9aa0a6); margin: 0 0 8px; }
summary.ww-h { cursor: pointer; margin: 0; }
details[open] > summary.ww-h { margin-bottom: 8px; }
.ww-way { display: flex; gap: 12px; align-items: flex-start; padding: 8px 0; border-top: 1px solid var(--color-border-default, #2a2f3e); }
.ww-way:first-of-type { border-top: 0; }
.ww-way > .ww-btn { min-width: 11rem; }
.ww-btn { border: 1px solid var(--color-border-default, #2a2f3e); border-radius: 4px; padding: 7px 14px; background: var(--color-bg-elevated, #181f2e); color: inherit; cursor: pointer; }
.ww-btn.primary { border-color: var(--color-primary, #00d2d2); color: var(--color-primary, #00d2d2); }
.ww-btn.danger { border-color: var(--color-danger, #ff3366); color: var(--color-danger, #ff3366); }
.ww-btn:disabled { opacity: .5; cursor: default; }
.ww-form { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.ww-form label, .ww-two label { display: flex; flex-direction: column; gap: 3px; font-size: .8125rem; color: var(--color-text-secondary, #9aa0a6); }
.ww-input { border: 1px solid var(--color-border-default, #2a2f3e); background: var(--color-bg-void, #060810); color: var(--color-text-primary, #e8eaed); border-radius: 4px; padding: 7px 10px; max-width: 100%; }
.ww-two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 0; }
.ww-two dt { font-size: .8125rem; color: var(--color-text-secondary, #9aa0a6); }
.ww-two dd { margin: 0; font-weight: 600; font-variant-numeric: tabular-nums; }
.ww-acts { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 8px; }
.ww-ask { flex-basis: 100%; margin: 0; }
.ww-note { margin: 4px 0 0; font-size: .8125rem; color: var(--color-text-secondary, #9aa0a6); }
.ww-words { margin: 8px 0 0; }
.ww-warn { margin: 4px 0; color: var(--color-warning, #ff9500); font-size: .875rem; }
.ww-line { margin: 0; }
@media (max-width: 640px) {
  .ww-way { flex-direction: column; gap: 4px; }
  .ww-way > .ww-btn, .ww-acts > .ww-btn, .ww-acts > .ww-input { width: 100%; }
  .ww-two { grid-template-columns: 1fr; }
}
</style>
