<!--
  91-IN: everything that waits for the person, one list (DESIGN_91IN section 3). The same component on every place that
  shows it; the store behind it holds the one answer and the one number. A row opens the page that has the button, taking
  the right side by itself first; the link of a delivery opens the delivery.
-->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ClaimSheet from '@/components/payments/ClaimSheet.vue'
import { useI18n } from '@/composables/useI18n'
import { usePrivacy } from '@/composables/usePrivacy'
import { useAuthStore } from '@/stores/auth'
import { useWaitingStore } from '@/stores/waiting'
import { rememberUiMode } from '@/services/uiMode'
import { agentCredentialsStore } from '@/services/agentCredentialsStore'
import { humanLeft } from '@/services/bridge/attention'
import { doorOf, needsSomeAgent } from '@/services/waiting/doors'
import { KIND_WORDS } from '@/services/memory/words'
import type { WaitingGroup, WaitingRow } from '@/services/api/waiting'
import { appLocale } from '@/services/appLocale'

const props = defineProps<{
  /** the host is the phone layout: a row whose page is in the full console says so, and takes the person there */
  inPocket?: boolean
}>()
const emit = defineEmits<{ (e: 'opened'): void }>()

const { t, tp } = useI18n()
const { money } = usePrivacy()
const router = useRouter()
const auth = useAuthStore() as any
const store = useWaitingStore()

/* the registry's clock decides what is left, not the device's */
const tick = ref(Date.now())
let clock: ReturnType<typeof setInterval> | null = null
onMounted(() => { store.start(); clock = setInterval(() => { tick.value = Date.now() }, 30_000) })
onUnmounted(() => { if (clock) clearInterval(clock); store.stop() })
const now = computed(() => {
  const read = store.readAt
  const there = store.answer ? Date.parse(store.answer.server_time) : NaN
  return read && Number.isFinite(there) ? tick.value + (there - read) : tick.value
})

const items = computed<WaitingRow[]>(() => store.answer?.items || [])
const of = (g: WaitingGroup) => items.value.filter(r => r.group === g)
/* questions stand with the votes (neither counts as a decision about units); the heading names what is there */
const votesTitle = computed(() => {
  const there = of('votes')
  if (!there.some(r => r.kind === 'question')) return t('waiting.group.votes', 'Votes')
  return there.every(r => r.kind === 'question') ? t('waiting.group.questions', 'Questions')
    : t('waiting.group.votesQuestions', 'Votes and questions')
})
const sections = computed(() => ([
  { id: 'now' as const, title: t('waiting.group.now', 'Ends within the hour') },
  { id: 'holds' as const, title: t('waiting.group.holds', 'Holds something up') },
  { id: 'rest' as const, title: t('waiting.group.rest', 'Waiting for you') },
  { id: 'votes' as const, title: votesTitle.value },
]).map(s => ({ ...s, rows: of(s.id) })).filter(s => s.rows.length))
const good = computed(() => of('know'))
const vaultLocked = computed(() => {
  void tick.value
  try { return agentCredentialsStore.isSealedLocked() } catch { return false }
})
/** nothing waits for a decision here (ballots and notes may still stand below) */
const nothingRead = computed(() => !!store.answer && !store.failed && store.answer.number === 0 && !store.foreignTotal
  && !store.answer.not_read.length && store.foreignDone)
/** ... and everything there is to ask was asked: anything less never reads as "nothing waits for you" */
const nothing = computed(() => nothingRead.value && !store.foreignFailed.length && !vaultLocked.value)

const KINDS: Record<string, [string, string]> = {
  card: ['waiting.kind.card', 'Approval asked'], plan_stopped: ['waiting.kind.planStopped', 'Plan stopped'],
  plan_change: ['waiting.kind.planChange', 'Change asked'], spend: ['waiting.kind.spend', 'Spend request'],
  confirm: ['waiting.kind.confirm', 'Confirmation'], bids: ['waiting.kind.bids', 'Bids to award'],
  question: ['waiting.kind.question', 'Question asked'],
  delivery: ['waiting.kind.delivery', 'Work handed in'], part: ['waiting.kind.part', 'Part handed in'],
  offer: ['waiting.kind.offer', 'Offer'], join: ['waiting.kind.join', 'Wants to join'], dispute: ['waiting.kind.dispute', 'Dispute'],
  step: ['waiting.kind.step', 'Run needs you'], funding: ['waiting.kind.funding', 'Funding requests'],
  vote: ['waiting.kind.vote', 'Vote'], code_vote: ['waiting.kind.codeVote', 'Code change ballot'], look_vote: ['waiting.kind.lookVote', 'Look to vote on'],
  work: ['waiting.kind.work', 'Work to hand in'], claim: ['waiting.kind.claim', 'Asks for payment'],
  proposal: ['waiting.kind.proposal', 'Proposal to answer'], memory: ['waiting.kind.memory', 'Memory'],
}
function kindOf(r: WaitingRow): string {
  if (r.kind === 'lapses') {
    if (r.opens.page === 'attestation') return t('waiting.kind.attestation', 'Attestation expires')
    if (r.opens.page === 'staking') return t('waiting.kind.payout', 'Payout to claim')
    return t('waiting.kind.offerEnds', 'Your offer runs out')
  }
  const k = KINDS[r.kind]
  return k ? t(k[0], k[1]) : r.kind
}
const didEnd = (did: string) => `…${did.slice(-8)}`
const fromName = (r: WaitingRow) => r.from?.name || (r.from?.did ? didEnd(r.from.did) : '')
/* whom a spend request pays: a name is chosen freely, so the end of the DID stands beside it */
function receiverOf(r: WaitingRow): string {
  if (!r.to) return r.title
  return r.title && r.title !== r.to ? `${r.title} (${didEnd(r.to)})` : didEnd(r.to)
}
function titleOf(r: WaitingRow): string {
  switch (r.kind) {
    case 'join': return tp('waiting.title.join', '{who} asks to join', { who: fromName(r) })
    case 'spend': return receiverOf(r) ? tp('waiting.title.spend', 'Pay {who}', { who: receiverOf(r) }) : kindOf(r)
    case 'funding': return tp('waiting.title.funding', '{n} funding requests', { n: r.count || 0 })
    case 'dispute': return tp('waiting.title.dispute', 'Dispute {ref}', { ref: r.title })
    case 'claim': return (r.count || 0) > 1 ? tp('waiting.title.claim', '{who} asks for {n} payments', { who: fromName(r), n: r.count })
      : tp('waiting.title.claimOne', '{who} asks for a payment', { who: fromName(r) })
    case 'lapses': return r.opens.page === 'staking' ? t('waiting.title.payout', 'Payout on locked units') : r.title
    // a marked proposal comes without its title: a stranger's words never stand without their mark
    case 'memory': return r.memory?.marked ? t('waiting.title.marked', 'Holds a stranger\'s words') : r.title
    default: return r.title
  }
}
function whoOf(r: WaitingRow): string {
  const parts: string[] = []
  const whose = r.for.agent_name || r.for.org_name || (r.for.agent_did ? `…${r.for.agent_did.slice(-8)}` : '')
  if (whose) parts.push(tp('waiting.who.for', 'for {name}', { name: whose }))
  // the organization's owner is asked about a member's agent: the organization stands beside its name
  if (r.kind === 'spend' && r.for.agent_name && r.for.org_name) parts.push(r.for.org_name)
  if (r.kind === 'bids') parts.push(r.count === 1 ? tp('waiting.who.bidsOne', '1 bid', {}) : tp('waiting.who.bids', '{n} bids', { n: r.count || 0 }))
  else if (r.kind === 'question' && (r.count || 0) > 1) parts.push(tp('waiting.who.questions', '{n} questions', { n: r.count || 0 }))
  else if (r.kind === 'vote' || r.kind === 'code_vote') parts.push(t('waiting.who.ballot', 'open to your agents'))
  else if (r.kind === 'claim') {
    // the service stands in the title; here, what silence does
    const date = r.until ? new Date(r.until).toLocaleString(appLocale(), { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) : '—'
    parts.push((r.count || 0) > 1 ? tp('waiting.who.claim', 'the first is paid on {date} if nobody answers', { date })
      : tp('waiting.who.claimOne', 'paid on {date} if nobody answers', { date }))
  }
  else if (r.kind === 'memory' && r.memory) {
    const what = KIND_WORDS[r.memory.kind]
    parts.push(tp('waiting.who.memory', '{kind} in {lane}', { kind: t(what[0], what[1]), lane: r.memory.lane }))
    if (r.from) parts.push(r.memory.replaces ? tp('waiting.who.memoryChange', '{name} wants to change it', { name: fromName(r) })
      : tp('waiting.who.memoryNew', '{name} proposes it', { name: fromName(r) }))
  }
  else if (r.kind === 'look_vote') parts.push(t('waiting.who.lookVote', 'you vote as an owner or admin'))
  else if (r.from && r.kind !== 'join' && r.kind !== 'spend') parts.push(tp('waiting.who.from', 'from {name}', { name: fromName(r) }))
  return parts.join(' · ')
}
function left(r: WaitingRow): { text: string; tone: '' | 'soon' | 'near' } {
  if (!r.until) return { text: '', tone: '' }
  const ms = Date.parse(r.until) - now.value
  if (!Number.isFinite(ms)) return { text: '', tone: '' }
  if (ms <= 0) return { text: t('waiting.ended', 'time is up'), tone: 'soon' }
  const tone = ms <= 3600_000 ? 'soon' : ms <= 48 * 3600_000 ? 'near' : ''
  return { text: tp('waiting.left', '{time} left', { time: humanLeft(ms) || '1m' }), tone }
}
const shortLink = (url: string) => url.replace(/^https?:\/\//i, '').replace(/\/$/, '').slice(0, 60)
const console_ = (r: WaitingRow) => !!props.inPocket && doorOf(r, true).console
const readClock = computed(() => store.readAt ? new Date(store.readAt).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' }) : '')
const notReadNames = computed(() => (store.answer?.not_read || []).map(x => kindOf({ kind: x.kind, opens: { page: '' } } as any)).join(', '))
const hidden = computed(() => Object.entries(store.answer?.more || {}).map(([kind, n]) =>
  tp('waiting.more', '{n} more: {kind}', { n: n as number, kind: kindOf({ kind, opens: { page: '' } } as any) })))

const note = ref('')
const opening = ref('')
// 91-PD: "Pay" and "Do not pay" on a row of payments being collected: the sheet, as the agent that pays
const claim = ref<{ row: WaitingRow; refusing: boolean } | null>(null)
async function answerClaim(r: WaitingRow, refusing: boolean) {
  note.value = ''
  if (!r.opens.act_as || !(await actAs(r.opens.act_as))) {
    note.value = tp('waiting.cannotAct', 'This browser cannot act as {name} now, so nothing was opened.', {
      name: r.for.agent_name || `…${String(r.opens.act_as || '').slice(-8)}` })
    return
  }
  claim.value = { row: r, refusing }
}
/** Acts as `did` from here on; false when this browser cannot, and then nothing is opened. */
async function actAs(did: string): Promise<boolean> {
  if (auth.activeAgent?.did === did) return true
  if (!(auth.availableAgents || []).some((a: any) => a.did === did)) await auth.fetchAvailableAgents?.()
  return !!(await auth.switchAgent(did))
}
async function open(r: WaitingRow) {
  if (opening.value) return
  opening.value = r.id
  note.value = ''
  try {
    if (r.opens.act_as && !(await actAs(r.opens.act_as))) {
      note.value = tp('waiting.cannotAct', 'This browser cannot act as {name} now, so nothing was opened.', {
        name: r.for.agent_name || `…${r.opens.act_as.slice(-8)}` })
      return
    }
    if (needsSomeAgent(r) && !auth.activeAgent?.did) {
      if (!(auth.availableAgents || []).length) await auth.fetchAvailableAgents?.()
      const any = (auth.availableAgents || [])[0]?.did
      if (!any || !(await actAs(any))) { note.value = t('waiting.noAgent', 'A ballot is cast by one of your agents, and this browser can act as none now.'); return }
    }
    const door = doorOf(r, !!props.inPocket)
    if (door.console && props.inPocket) rememberUiMode('advanced')
    emit('opened')
    await Promise.resolve(router.push(door.to)).catch(() => {})
  } finally {
    opening.value = ''
  }
}
</script>

<template>
  <div class="wl" data-testid="waiting-list" :data-ready="store.ready ? 'true' : 'false'">
    <p v-if="!store.readOnce" class="wl-note" data-testid="wl-loading">{{ t('waiting.reading', 'Reading what waits for you…') }}</p>
    <template v-else>
      <p v-if="store.failed" class="wl-warn" role="status" data-testid="wl-failed">
        {{ store.answer
          ? tp('waiting.failedOld', 'The list could not be read just now. Shown: what was read at {time}.', { time: readClock })
          : t('waiting.failed', 'The list could not be read.') }}
        <button type="button" class="wl-again" data-testid="wl-again" :disabled="store.loading" @click="store.load()">{{ t('waiting.again', 'Read again') }}</button>
      </p>
      <p v-if="store.answer?.not_read.length" class="wl-warn" role="status" data-testid="wl-notread">
        {{ tp('waiting.notRead', 'Could not read: {kinds}. The number counts what was read.', { kinds: notReadNames }) }}
        <button type="button" class="wl-again" :disabled="store.loading" @click="store.load()">{{ t('waiting.again', 'Read again') }}</button>
      </p>
      <p v-if="note" class="wl-warn" role="alert" data-testid="wl-note">{{ note }}</p>
      <p v-if="nothing" class="wl-clear" data-testid="wl-clear"><Icon name="mdi:check-circle-outline" />{{ t('waiting.nothing', 'Nothing is waiting for your decision.') }}</p>
      <p v-else-if="nothingRead" class="wl-note" data-testid="wl-clear-partial">{{ t('waiting.nothingHere', 'Nothing is waiting here. Not every registry could be checked.') }}</p>

      <section v-for="s in sections" :key="s.id" class="wl-sec" :data-testid="'wl-group-' + s.id">
        <h2 class="wl-head" :class="'wl-head-' + s.id">{{ s.title }}</h2>
        <div v-for="r in s.rows" :key="r.id" class="wl-row" :class="{ 'wl-row-now': r.group === 'now' }" :data-testid="'wl-row-' + r.kind">
          <button type="button" class="wl-open" :data-testid="'wl-open-' + r.id" :disabled="opening === r.id" @click="open(r)">
            <span class="wl-what">{{ kindOf(r) }}</span>
            <span class="wl-main">
              <span class="wl-title">{{ titleOf(r) }}<span v-if="r.memory?.only_you" class="wl-tag" data-testid="wl-only-you">{{ t('waiting.onlyYou', 'Only you') }}</span></span>
              <span class="wl-who">{{ whoOf(r) }}</span>
              <span v-if="r.says" class="wl-says">{{ r.says }}</span>
              <span v-if="console_(r)" class="wl-console">{{ t('waiting.console', 'opens the full console') }}</span>
            </span>
            <span class="wl-right">
              <span v-if="r.amount" class="wl-sum">{{ money(r.amount) }}&#32;{{ r.currency }}</span>
              <span v-if="left(r).text" class="wl-left" :class="left(r).tone ? 'wl-' + left(r).tone : ''">{{ left(r).text }}</span>
            </span>
            <Icon name="mdi:chevron-right" class="wl-go" />
          </button>
          <a v-if="r.link" class="wl-link" :href="r.link" target="_blank" rel="noopener noreferrer" data-testid="wl-link">{{ shortLink(r.link) }}</a>
          <div v-if="r.kind === 'claim' && r.opens.act_as" class="wl-acts">
            <button type="button" class="wl-act" :data-testid="'wl-refuse-' + r.id" @click="answerClaim(r, true)">{{ t('waiting.doNotPay', 'Do not pay') }}</button>
            <button type="button" class="wl-act wl-act-yes" :data-testid="'wl-pay-' + r.id" @click="answerClaim(r, false)">{{ t('waiting.pay', 'Pay') }}</button>
          </div>
        </div>
      </section>

      <p v-for="line in hidden" :key="line" class="wl-note" data-testid="wl-more">{{ line }}</p>

      <details v-if="good.length" class="wl-good" data-testid="wl-good">
        <summary>{{ tp('waiting.good', 'Good to know ({n})', { n: good.length }) }}</summary>
        <div v-for="r in good" :key="r.id" class="wl-row wl-row-quiet" :data-testid="'wl-row-' + r.kind">
          <button type="button" class="wl-open" :data-testid="'wl-open-' + r.id" :disabled="opening === r.id" @click="open(r)">
            <span class="wl-what">{{ kindOf(r) }}</span>
            <span class="wl-main">
              <span class="wl-title">{{ titleOf(r) }}</span>
              <span class="wl-who">{{ whoOf(r) }}</span>
              <span v-if="console_(r)" class="wl-console">{{ t('waiting.console', 'opens the full console') }}</span>
            </span>
            <span class="wl-right">
              <span v-if="r.amount" class="wl-sum">{{ money(r.amount) }}&#32;{{ r.currency }}</span>
              <span v-if="left(r).text" class="wl-left">{{ left(r).text }}</span>
            </span>
            <Icon name="mdi:chevron-right" class="wl-go" />
          </button>
        </div>
      </details>

      <p v-for="f in store.foreign" :key="f.host" class="wl-away" data-testid="wl-foreign">
        {{ tp('waiting.elsewhere', '{n} waiting at {host}', { n: f.count, host: f.host }) }}
      </p>
      <p v-if="store.foreignFailed.length" class="wl-note" data-testid="wl-foreign-failed">
        {{ tp('waiting.unreached', 'Could not reach: {hosts}', { hosts: store.foreignFailed.join(', ') }) }}
      </p>
      <p v-if="vaultLocked" class="wl-note" data-testid="wl-vault">{{ t('waiting.vault', 'Your credential vault is locked, so other registries are not checked.') }}</p>
    </template>
    <ClaimSheet v-if="claim" :service="claim.row.opens.id || ''" :service-name="claim.row.from?.name" :refusing="claim.refusing"
                @close="claim = null" @done="store.load()" />
  </div>
</template>

<style scoped>
/* laid out by the room it has, not by the window's: it also stands in a narrow Cockpit pane */
.wl { display: flex; flex-direction: column; gap: 0.4rem; width: 100%; min-width: 0; container-type: inline-size; }
.wl-note { margin: 0.2rem 0; font-size: 0.78rem; color: var(--nc-text-muted); }
.wl-warn { margin: 0.2rem 0; padding: 0.5rem 0.7rem; border: 1px solid var(--nc-warning); border-radius: 6px; font-size: 0.8rem; color: var(--nc-warning); }
.wl-clear { margin: 0.4rem 0; display: flex; align-items: center; gap: 0.45rem; font-size: 0.95rem; color: var(--nc-success); }
.wl-again { margin-left: 0.5rem; min-height: 32px; padding: 0 0.7rem; border-radius: 8px; border: 1px solid var(--nc-border); background: transparent;
  color: var(--nc-text-primary); font-size: 0.76rem; font-weight: 600; cursor: pointer; }
.wl-sec { display: flex; flex-direction: column; gap: 0.35rem; }
.wl-head { display: flex; align-items: center; gap: 0.6rem; margin: 0.8rem 0 0.2rem; font-size: 0.7rem; letter-spacing: 0.09em;
  text-transform: uppercase; color: var(--nc-text-secondary); }
.wl-head::after { content: ''; flex: 1; height: 1px; background: var(--nc-border-subtle); }
.wl-head-now { color: var(--nc-danger); }
.wl-row { border: 1px solid var(--nc-border); border-radius: 8px; background: var(--nc-surface); }
.wl-row-now { border-color: var(--nc-danger); }
.wl-row-quiet { margin-top: 0.35rem; }
.wl-open { display: grid; grid-template-columns: 9.5rem minmax(0, 1fr) auto 1.1rem; gap: 0.8rem; align-items: start; width: 100%;
  min-height: 48px; padding: 0.65rem 0.8rem; background: transparent; border: 0; border-radius: 8px; color: var(--nc-text-primary);
  text-align: left; cursor: pointer; }
.wl-open:hover, .wl-open:focus-visible { background: var(--nc-elevated); }
.wl-open:disabled { opacity: 0.6; cursor: progress; }
.wl-what { font-size: 0.7rem; letter-spacing: 0.03em; text-transform: uppercase; color: var(--nc-primary); padding-top: 0.15rem; }
.wl-main { display: flex; flex-direction: column; gap: 0.1rem; min-width: 0; }
.wl-title { font-weight: 600; font-size: 0.9rem; overflow-wrap: anywhere; }
.wl-tag { display: inline-block; margin-left: 0.5rem; padding: 0 8px; border: 1px solid var(--nc-warning); border-radius: 999px; font-size: 0.64rem; font-weight: 400; letter-spacing: 0.08em; text-transform: uppercase; color: var(--nc-warning); white-space: nowrap; }
.wl-who { font-size: 0.78rem; color: var(--nc-text-secondary); overflow-wrap: anywhere; }
.wl-says { font-size: 0.8rem; color: var(--nc-text-secondary); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; overflow-wrap: anywhere; }
.wl-console { font-size: 0.68rem; color: var(--nc-text-muted); }
.wl-right { display: flex; flex-direction: column; align-items: flex-end; gap: 0.15rem; }
.wl-sum { font-variant-numeric: tabular-nums; font-weight: 600; font-size: 0.88rem; white-space: nowrap; }
.wl-left { font-size: 0.76rem; color: var(--nc-text-muted); white-space: nowrap; }
.wl-soon { color: var(--nc-danger); font-weight: 600; }
.wl-near { color: var(--nc-warning); }
.wl-go { color: var(--nc-text-muted); align-self: center; }
.wl-acts { display: flex; flex-wrap: wrap; gap: 0.5rem; margin: -0.2rem 0.8rem 0.5rem 11.1rem; }
.wl-act { min-height: 36px; padding: 0 0.9rem; border-radius: 6px; border: 1px solid var(--nc-border); background: transparent; color: inherit; font: inherit; font-size: 0.82rem; cursor: pointer; }
.wl-act-yes { border-color: var(--nc-success); color: var(--nc-success); font-weight: 600; }
.wl-link { display: flex; align-items: center; width: fit-content; max-width: calc(100% - 11.9rem); margin: -0.3rem 0.8rem 0.3rem 11.1rem; min-height: 32px;
  font-size: 0.78rem; color: var(--nc-primary); overflow-wrap: anywhere; }
.wl-good { margin-top: 1rem; border: 1px solid var(--nc-border-subtle); border-radius: 8px; padding: 0.55rem 0.8rem; color: var(--nc-text-secondary); }
.wl-good summary { min-height: 32px; display: flex; align-items: center; cursor: pointer; font-size: 0.82rem; }
.wl-away { margin: 0.6rem 0 0; padding: 0.6rem 0.8rem; border: 1px dashed var(--nc-border); border-radius: 8px; font-size: 0.82rem; color: var(--nc-text-secondary); }
@container (max-width: 36rem) {
  .wl-open { grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'what right' 'main main'; row-gap: 0.25rem; }
  .wl-what { grid-area: what; }
  .wl-right { grid-area: right; flex-direction: row; align-items: baseline; gap: 0.6rem; }
  .wl-main { grid-area: main; }
  .wl-go { display: none; }
  .wl-link { max-width: calc(100% - 1.6rem); margin-left: 0.8rem; min-height: 44px; }
  .wl-acts { margin-left: 0.8rem; }
  .wl-act { flex: 1 1 8rem; min-height: 44px; }
}
</style>
