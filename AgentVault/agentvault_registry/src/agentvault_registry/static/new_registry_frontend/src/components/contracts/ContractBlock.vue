<template>
  <!-- V0689 89-CP: one contract, the same in the pane of a wide window, on its own page and as the preview of a new one. -->
  <article class="cb" :class="{ 'cb--pane': compact }" data-testid="contract-block">
    <header class="cb-head">
      <p class="cb-state" data-testid="cb-state">
        <span class="cb-shape" :class="['cb-shape--' + next.shape, 'cb-tone--' + next.tone]" aria-hidden="true"></span>
        <span class="cb-label">{{ say(tp, next.label) }}</span>
        <span v-if="next.when" class="cb-when">{{ say(tp, next.when) }}</span>
      </p>
      <component :is="compact ? 'h2' : 'h1'" class="cb-title" data-testid="cb-title">{{ contract.title }}</component>
    </header>

    <ContractNext :contract="contract" :next="shown" :viewer="viewer" :off="preview" @changed="emit('changed')" @go="b => emit('go', b)" />

    <!-- 91-CP: the ways out of a dispute without a ruling and the proposals, for the side that acts with its agent -->
    <template v-if="!preview">
      <WorkWays :work-ref="{ rail: 'contract', id: contract.id }" :read="workRead" :side="waySide" :currency="contract.currency || ''"
        :payer-name="nameOfSide('payer')" :worker-name="nameOfSide('worker')" :part-title="disputedPart?.title || ''" :parts="openParts(partsOf(contract))" :deadline="(contract as any).deadline ?? null" @changed="emit('changed')" />
      <p v-if="mustActAs" class="cb-line" data-testid="cb-act-as">{{ tp('ways.actAs', 'Act as {name} to use these ways or answer a proposal.', { name: mustActAs }) }}</p>
    </template>
    <!-- V0688 88-TD part 1: a mirror of a Guild order this registry's agent bid on elsewhere takes its hand-in through the order, never through
         the contract. Exactly one bid must fit; two fit: no hand-in here, and each order is named by its own page. -->
    <section v-if="relayed.length === 1" class="cb-sec" data-testid="cb-relayed">
      <h3 class="cb-h">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>
      <RelayedHandIn :row="relayed[0]" :acting-did="viewer.acting" :agent-name="viewer.actingName || undefined" :asked="askedOfParts(contract.milestones ?? contract.parts)" @done="emit('changed')" />
    </section>
    <section v-else-if="relayed.length > 1" class="cb-sec" data-testid="cb-relayed-several">
      <h3 class="cb-h">{{ t('guildDesk.detail.yourSide', 'Your side') }}</h3>
      <p class="cb-line">{{ t('guild.relayed.several', 'More than one of your bids fits this contract. Open the order you mean to hand in its work:') }}</p>
      <ul class="cb-steps">
        <li v-for="r in relayed" :key="r.order_id"><RouterLink :to="orderPagePath(r.order_id)">{{ r.title || r.order_id }}</RouterLink></li>
      </ul>
    </section>

    <section v-if="parts.length" class="cb-sec" data-testid="cb-parts" data-tour="wdp-milestones">
      <h3 class="cb-h">{{ t('contracts.parts.title', 'Parts') }}</h3>
      <div class="cb-bar" role="img" :aria-label="say(tp, line)">
        <span v-for="piece in bar" :key="piece.seq" class="cb-piece" :class="'cb-piece--' + piece.kind" :style="{ flex: piece.flex }"></span>
      </div>
      <p class="cb-line" data-testid="cb-parts-line">{{ say(tp, line) }}</p>
      <ol class="cb-parts">
        <li v-for="m in parts" :key="m.seq" class="cb-part" data-testid="cb-part">
          <div class="cb-part-head">
            <span class="cb-part-n">{{ m.seq }}</span>
            <span class="cb-part-title">{{ m.title }}</span>
            <span class="cb-part-sum">{{ contractFormats.sum(m.amount, contract.currency) }}</span>
          </div>
          <p class="cb-part-state">{{ say(tp, partState(m, contract.status)) }}<span v-if="dateOf(m)"> · {{ say(tp, dateOf(m)!) }}</span></p>
          <ul v-if="fields(m).length" class="cb-deliv" data-testid="cb-delivery">
            <li v-for="f in fields(m)" :key="f.key">
              <span class="cb-deliv-label">{{ f.label }}</span>
              <a v-if="f.href" :href="safeExternalUrl(f.href)" target="_blank" rel="noopener noreferrer">{{ f.value }}</a>
              <span v-else class="cb-deliv-value">{{ f.value }}</span>
              <span v-if="f.detail" class="cb-deliv-label">{{ f.detail }}</span>
            </li>
          </ul>
          <!-- 91-CH: the test agreed for this part, as whoever reads the contract may read it -->
          <div v-if="m.seq in tests" class="cb-test" data-testid="cb-test">
            <ReadFailedNotice v-if="!tests[m.seq]" dense :retry="() => loadTest(m.seq)" data-testid="cb-test-failed"
              :text="t('agreedTest.readFailedPart', 'Its agreed test could not be read just now: try again before you release.')" />
            <AgreedTest v-else :read="tests[m.seq]!" />
          </div>
          <!-- 91-CH: what the client asked to change on this part, and how each time was answered -->
          <RoundList v-if="roundsOf(m).length" :rows="roundsOf(m)" class="cb-rounds" />
          <!-- 90-HA: the deliveries a newer one replaced, for whoever reads this one -->
          <details v-if="m.earlier_deliveries?.length" data-testid="cb-earlier">
            <summary class="cb-part-state">{{ tp('contracts.part.earlier', 'Earlier deliveries: {n}', { n: m.earlier_deliveries.length }) }}</summary>
            <ul v-for="d in m.earlier_deliveries" :key="d.number" class="cb-deliv">
              <li><span class="cb-deliv-label">{{ tp('contracts.part.earlierOne', 'Delivery {n}', { n: d.number }) }}</span></li>
              <li v-for="f in earlierFields(d.deliverable)" :key="f.key">
                <span class="cb-deliv-label">{{ f.label }}</span>
                <a v-if="f.href" :href="safeExternalUrl(f.href)" target="_blank" rel="noopener noreferrer">{{ f.value }}</a>
                <span v-else class="cb-deliv-value">{{ f.value }}</span>
              </li>
            </ul>
          </details>
        </li>
      </ol>
    </section>

    <section v-if="terms.words || terms.lines.length" class="cb-sec" data-testid="cb-terms">
      <h3 class="cb-h">{{ t('contracts.terms.title', 'What was agreed') }}</h3>
      <p v-if="terms.words" class="cb-terms" :class="{ clamp: compact && !allTerms }">{{ terms.words }}</p>
      <dl v-if="terms.lines.length && (!compact || allTerms || !terms.words)" class="cb-dl">
        <template v-for="l in terms.lines" :key="l.label"><dt>{{ l.label }}</dt><dd>{{ l.value }}</dd></template>
      </dl>
      <button v-if="compact && !allTerms && (terms.words.length > 160 || terms.lines.length)" type="button" class="cb-more" data-testid="cb-terms-all" @click="allTerms = true">
        {{ t('contracts.terms.all', 'Show all') }}
      </button>
    </section>

    <section v-if="other" class="cb-sec" data-testid="cb-with">
      <h3 class="cb-h">{{ t('contracts.with.title', 'With') }}</h3>
      <p class="cb-with-name">{{ partyName(other) || other.did }}<span v-if="other.home && !other.home.here && other.home.network" class="cb-net">{{ other.home.network }}</span></p>
      <p v-if="!preview" class="cb-line">{{ recordOf(other).map(r => say(tp, r)).join(', ') }}</p>
      <RouterLink v-if="!preview && writeTo" :to="writeTo" class="cb-link" data-testid="cb-write">{{ t('contracts.with.write', 'Write to them') }}</RouterLink>
    </section>

    <section v-if="steps.length" class="cb-sec" data-testid="cb-steps">
      <h3 class="cb-h">{{ t('contracts.steps.title', 'Last steps') }}</h3>
      <ul class="cb-steps">
        <li v-for="s in (allSteps ? steps : steps.slice(0, compact ? 2 : 6))" :key="s.seq" data-testid="cb-step">
          <span class="cb-step-at">{{ dayOrClock(s.at, contractFormats, now) }}</span>
          <span>{{ say(tp, s.phrase) }}</span>
        </li>
      </ul>
      <button v-if="!allSteps && steps.length > (compact ? 2 : 6)" type="button" class="cb-more" data-testid="cb-steps-all" @click="allSteps = true">
        {{ tp('contracts.steps.all', 'All {n}', { n: steps.length }) }}
      </button>
    </section>

    <footer v-if="$slots.doors" class="cb-doors"><slot name="doors" /></footer>
  </article>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import ContractNext from './ContractNext.vue'
import WorkWays from '@/components/work/WorkWays.vue'
import { openParts, type Side as WaySide, type WorkRead } from '@/services/work/ways'
import RelayedHandIn from '@/components/guild/RelayedHandIn.vue'
import AgreedTest from '@/components/guild/AgreedTest.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import RoundList from '@/components/guild/RoundList.vue'
import { acceptanceApi } from '@/services/api/acceptance'
import type { AcceptanceRead } from '@/services/guild/acceptanceView'
import { askedOfParts, listedRounds } from '@/services/guild/rounds'
import { guildApi } from '@/services/api/guild'
import { orderPagePath } from '@/services/guildOrderPage'
import { matchesForReplica, type RelayedWork } from '@/services/guild/relayedWork'
import { useI18n } from '@/composables/useI18n'
import { barOf, dayOrClock, nextOf, otherOf, partsOf, partyName, sideOf, stepsOf, type Button, type ContractLike, type Part, type Phrase,
  type Viewer } from '@/services/contracts/next'
import { deliveryOfPart, partState, partsLine, recordOf, termsOf } from '@/services/contracts/block'
import { contractFormats } from '@/services/contracts/formats'
import { say } from '@/services/contracts/say'
import { deliveryFields } from '@/services/guild/orderView'
import { safeExternalUrl } from '@/utils/safeUrl'

const props = withDefaults(defineProps<{ contract: ContractLike; viewer: Viewer; compact?: boolean; preview?: boolean; now?: number }>(),
  { compact: false, preview: false, now: undefined })
const emit = defineEmits<{ (e: 'changed'): void; (e: 'go', button: Button): void }>()
const { t, tp } = useI18n()

const now = computed(() => props.now ?? Date.now())
const next = computed(() => nextOf(props.contract, props.viewer, contractFormats, now.value))
/** A preview shows the buttons the other side will see, and none of them does anything. Where the order takes the hand-in, the contract offers none. */
const shown = computed(() => {
  if (props.preview) return { ...next.value, links: [] }
  return relayed.value.length ? { ...next.value, buttons: next.value.buttons.filter(b => b.act !== 'hand_in' && b.act !== 'stays') } : next.value
})
const parts = computed<Part[]>(() => partsOf(props.contract) || [])
const bar = computed(() => barOf(props.contract))
const line = computed(() => partsLine(props.contract, contractFormats.num))
const terms = computed(() => termsOf(props.contract.terms))
const side = computed(() => sideOf(props.contract, props.viewer).side)
// 91-CP: an act is the party's own agent's, so ways are offered to the agent that acts; who only owns a party reads and is told whom to act as
const waySide = computed<WaySide | null>(() => !props.viewer.acting ? null
  : props.viewer.acting === props.contract.client_did ? 'payer' : props.viewer.acting === props.contract.provider_did ? 'worker' : null)
const disputedPart = computed(() => {
  const all: any[] = partsOf(props.contract) || []
  return all.find(m => m.status === 'rejected') || all.find(m => m.status === 'submitted') || null
})
const workRead = computed<WorkRead>(() => {
  const c: any = props.contract
  return { status: c.status, proposals: c.proposals, ways: c.ways, ended_as: c.ended_as, pay_refused: c.pay_refused ?? (disputedPart.value as any)?.pay_refused }
})
const nameOfSide = (who: WaySide) => partyName((props.contract as any).parties?.[who === 'payer' ? 'payer' : 'provider'])
  || props.viewer.mine[(who === 'payer' ? props.contract.client_did : props.contract.provider_did) || ''] || t(who === 'payer' ? 'ways.thePayer' : 'ways.theWorker', who === 'payer' ? 'the payer' : 'the worker')
const mustActAs = computed(() => {
  const c: any = props.contract
  if (waySide.value || !(Object.keys(c.ways?.payer || {}).length + Object.keys(c.ways?.worker || {}).length || (c.proposals || []).some((q: any) => !q.answer))) return ''
  const mine = [c.client_did, c.provider_did].find((did: string) => did && Object.prototype.hasOwnProperty.call(props.viewer.mine, did))
  return mine ? props.viewer.mine[mine] : ''
})

// 91-CH: the record says which parts have a test; only those are read, again with every read of the contract. null: the read failed
const tests = reactive<Record<number, AcceptanceRead | null>>({})
const tested = computed<number[]>(() => [...new Set((props.contract.events || []).filter((e: any) => e.event_type === 'test_agreed')
  .map((e: any) => Number(e.payload?.milestone)).filter((n: number) => n > 0))])
async function loadTest(seq: number) {
  const cid = props.contract.id
  try {
    const got = await acceptanceApi.readPart(cid, seq)
    if (props.contract.id !== cid) return
    if (got.read) tests[seq] = got.read
    else delete tests[seq]
  } catch { if (props.contract.id === cid) tests[seq] = null }
}
watch(() => props.contract, (now_, before) => {
  if (now_?.id !== before?.id) for (const seq of Object.keys(tests)) delete tests[Number(seq)]
  if (!props.preview) tested.value.forEach((seq) => { void loadTest(seq) })
}, { immediate: true })
const roundsOf = (m: Part) => listedRounds(m.changes || [], m.again_by === 'payer' && !!m.again_until && Date.parse(m.again_until) > now.value, side.value === 'work')
/* this registry's own record of the bids it relayed, read once the contract is known to be a mirror held elsewhere whose provider is acting */
const mirrored = computed(() => !props.preview && !!(props.contract as any).replica
  && !!props.viewer.acting && props.viewer.acting === props.contract.provider_did)
const rows = ref<RelayedWork[]>([])
watch(() => (mirrored.value ? props.contract.id : ''), cid => {
  rows.value = []
  if (!cid) return
  void guildApi.relayedWork().then(r => { if (props.contract.id === cid) rows.value = r.orders || [] }).catch(() => { /* none: the contract's own button stays */ })
}, { immediate: true })
const relayed = computed(() => (mirrored.value ? matchesForReplica(rows.value, props.contract as any) : []))
const other = computed(() => otherOf(props.contract, side.value))
const steps = computed(() => stepsOf(props.contract, props.viewer, contractFormats))
/** A chat starts with an agent of this registry or of a network this one is federated with; an open offer has nobody to write to. */
const writeTo = computed(() => (side.value && other.value?.did ? { path: '/ourchat', query: { to: other.value.did } } : null))

const allTerms = ref(false)
const allSteps = ref(false)
watch(() => props.contract.id, () => { allTerms.value = false; allSteps.value = false })

const fields = (m: Part) => deliveryFields(deliveryOfPart(m), t)
const earlierFields = (deliverable: Record<string, any> | null | undefined) => deliveryFields(deliveryOfPart({ deliverable } as Part), t)

function dateOf(m: Part): Phrase | null {
  const on = (key: string, fallback: string, iso: string) => ({ key, fallback, params: { date: dayOrClock(iso, contractFormats, now.value) } })
  if (m.status === 'released' && m.released_at) return on('contracts.part.paidOn', 'paid {date}', m.released_at)
  if (m.status === 'submitted' && m.submitted_at) return on('contracts.part.handedOn', 'handed in {date}', m.submitted_at)
  if (m.status === 'pending' && m.due_at && !['completed', 'cancelled', 'expired'].includes(props.contract.status)) {
    return { key: 'contracts.part.due', fallback: 'due {date}', params: { date: contractFormats.day(m.due_at) } }
  }
  return null
}
</script>

<style scoped>
.cb { font-family: 'IBM Plex Sans', system-ui, sans-serif; display: flex; flex-direction: column; gap: 14px; font-size: 14px; min-width: 0; }
.cb--pane { font-size: 13.5px; }
.cb-head { display: flex; flex-direction: column; gap: 4px; }
.cb-state { display: flex; align-items: center; gap: 8px; margin: 0; flex-wrap: wrap; }
.cb-label { font-weight: 600; }
.cb-when { color: var(--nc-text-muted, inherit); }
.cb-title { margin: 0; font-size: 1.35rem; line-height: 1.3; overflow-wrap: anywhere; }
.cb--pane .cb-title { font-size: 1.1rem; }
.cb-sec { border-top: 1px solid var(--border-color, rgba(128,128,128,.25)); padding-top: 10px; display: flex; flex-direction: column; gap: 8px; }
.cb-h { font-family: 'IBM Plex Mono', ui-monospace, monospace; margin: 0; font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--nc-text-muted, inherit); }
.cb-bar { display: flex; gap: 2px; height: 8px; }
.cb-piece { border: 1px solid var(--nc-text-muted, rgba(128,128,128,.7)); border-radius: 2px; }
.cb-piece--paid { background: var(--nc-primary, #00d2d2); border-color: var(--nc-primary, #00d2d2); }
.cb-piece--handed { background: repeating-linear-gradient(135deg, var(--nc-primary, #00d2d2) 0 3px, transparent 3px 6px); border-color: var(--nc-primary, #00d2d2); }
.cb-piece--dispute { border-color: var(--nc-danger, #e08080); background: repeating-linear-gradient(45deg, var(--nc-danger, #e08080) 0 2px, transparent 2px 5px); }
.cb-piece--back { border-style: dashed; }
.cb-line { margin: 0; }
.cb-parts { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.cb-part { display: flex; flex-direction: column; gap: 3px; }
.cb-part-head { display: flex; gap: 8px; align-items: baseline; }
.cb-part-n { color: var(--nc-text-muted, inherit); min-width: 1.4em; }
.cb-part-title { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.cb-part-sum { font-family: 'IBM Plex Mono', ui-monospace, monospace; white-space: nowrap; font-variant-numeric: tabular-nums; }
.cb-part-state { margin: 0 0 0 calc(1.4em + 8px); font-size: .85em; color: var(--nc-text-muted, inherit); }
.cb-deliv { list-style: none; margin: 0 0 0 calc(1.4em + 8px); padding: 0; display: flex; flex-direction: column; gap: 3px; }
.cb-rounds { margin: 6px 0 0 calc(1.4em + 8px); }
.cb-test { margin: 6px 0 0 calc(1.4em + 8px); }
.cb-deliv li { display: flex; gap: 8px; flex-wrap: wrap; overflow-wrap: anywhere; min-width: 0; }
.cb-deliv-label { color: var(--nc-text-muted, inherit); font-size: .85em; }
.cb-deliv-value { white-space: pre-wrap; overflow-wrap: anywhere; min-width: 0; }
.cb-terms { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.5; }
.cb-terms.clamp { display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.cb-dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; margin: 0; }
.cb-dl dt { color: var(--nc-text-muted, inherit); }
.cb-dl dd { margin: 0; overflow-wrap: anywhere; min-width: 0; }
.cb-with-name { margin: 0; font-weight: 600; overflow-wrap: anywhere; }
.cb-net { margin-left: 8px; font-weight: 400; font-size: .85em; color: var(--nc-text-muted, inherit); }
.cb-link, .cb-more { align-self: flex-start; background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
.cb-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.cb-steps li { display: flex; gap: 10px; }
.cb-step-at { color: var(--nc-text-muted, inherit); min-width: 4.5em; white-space: nowrap; }
.cb-doors { border-top: 1px solid var(--border-color, rgba(128,128,128,.25)); padding-top: 10px; display: flex; flex-wrap: wrap; gap: 12px; }
/* the state is a shape, never a colour alone */
.cb-shape { width: 11px; height: 11px; flex: none; border: 1.5px solid currentColor; }
.cb-shape--diamond { transform: rotate(45deg) scale(.85); }
.cb-shape--half { border-radius: 50%; background: linear-gradient(90deg, currentColor 50%, transparent 50%); }
.cb-shape--three_quarters { border-radius: 50%; background: conic-gradient(currentColor 0 75%, transparent 75% 100%); }
.cb-shape--full { border-radius: 50%; background: currentColor; }
.cb-shape--triangle { border: 0; background: currentColor; clip-path: polygon(50% 0, 100% 100%, 0 100%); width: 12px; }
.cb-shape--square { background: currentColor; }
.cb-shape--dashed { border-style: dashed; }
.cb-tone--accent { color: var(--nc-primary, #00d2d2); }
.cb-tone--orange { color: var(--nc-warning, #d98a2b); }
.cb-tone--red { color: var(--nc-danger, #e08080); }
.cb-tone--grey { color: var(--nc-text-muted, rgba(128,128,128,.8)); }
@media (max-width: 560px) { .cb-dl { grid-template-columns: 1fr; } }
</style>
