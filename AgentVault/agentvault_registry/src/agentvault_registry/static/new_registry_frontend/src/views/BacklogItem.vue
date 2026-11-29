<!--
  V0677 77-B3: one backlog item's page, #/code-changes/backlog/:itemId (GET /backlog/{id}, part B1's rail). Public for a protocol item; an organization's item for
  its members; a security-sensitive one for its deciders until its fix ships (anyone else reads "no backlog item", as the rail answers). What is wrong, what proves it
  done, the paths, kind and size, the suggested bounty as a plain number, who proposed it, its hands and its links. A raised hand for a linked, active account; the
  decider's acts only where the rail says this person decides: accept, drop with a reason before it is scheduled, mark it security-sensitive, record the release
  that carried it. A scheduled item is taken on its Guild order. A refusal is the registry's sentence; the page then shows the item as the rail answers it.
-->
<template>
  <div class="bli" data-testid="bli-root">
    <CodeChangesTabs current="code-changes-backlog" />
    <RouterLink :to="{ name: 'code-changes-backlog' }" class="bli-back">{{ t('backlog.item.back', 'The backlog') }}</RouterLink>

    <p v-if="loading && !it" class="bli-note" role="status">{{ t('backlog.loading', 'Reading the backlog') }}</p>
    <p v-else-if="missing" class="bli-note" data-testid="bli-missing">{{ missing }}</p>
    <article v-else-if="it" class="bli-card">
      <header class="bli-h">
        <h1 data-testid="bli-title">{{ it.title }}</h1>
        <span class="bli-chips">
          <span class="bli-chip" :data-state="it.state" :data-order="orderWord(it) || undefined" data-testid="bli-state">{{ chipWord }}</span>
          <span class="bli-chip dim">{{ kindWord(it.kind) }} · {{ sizeWord(it.size) }}</span>
          <span v-if="it.security_sensitive" class="bli-chip warn" data-testid="bli-sensitive">{{ t('backlog.sensitive', 'Security-sensitive') }}</span>
        </span>
        <p class="bli-where">{{ whose }}</p>
      </header>

      <section><h2>{{ t('backlog.propose.problem', 'What is wrong') }}</h2><p class="bli-text" data-testid="bli-problem">{{ it.problem }}</p></section>
      <section><h2>{{ t('backlog.propose.proof', 'What proves it done') }}</h2><p class="bli-text" data-testid="bli-proof">{{ it.proof }}</p>
        <p v-if="it.proof_test?.template_version_id" class="bli-sub">{{ t('backlog.item.template', 'Its test: the work type template') }} <code>{{ it.proof_test.template_version_id }}</code></p>
        <p v-else-if="it.proof_test?.agreement" class="bli-sub">{{ t('backlog.item.agreement', 'Its test: an acceptance agreement is attached') }}</p></section>
      <section v-if="it.paths.length"><h2>{{ t('backlog.item.paths', 'Paths') }}</h2>
        <p class="bli-paths" data-testid="bli-paths"><code v-for="p in it.paths" :key="p">{{ p }}</code></p></section>

      <dl class="bli-meta">
        <div v-if="it.suggested_bounty !== null"><dt>{{ t('backlog.suggested', 'Suggested bounty') }}</dt><dd data-testid="bli-bounty">{{ it.suggested_bounty }}</dd></div>
        <div v-if="it.proposer"><dt>{{ t('backlog.proposer', 'Proposed by') }}</dt><dd>{{ it.proposer }}</dd></div>
        <div><dt>{{ t('backlog.hands', 'Hands') }}</dt><dd data-testid="bli-hands">{{ it.hands }}</dd></div>
        <div v-if="it.links.released_in"><dt>{{ t('backlog.item.released', 'Shipped in') }}</dt><dd data-testid="bli-released">{{ it.links.released_in }}</dd></div>
        <div v-if="it.drop_reason"><dt>{{ t('backlog.item.dropReason', 'Dropped because') }}</dt><dd>{{ it.drop_reason }}</dd></div>
      </dl>
      <p v-if="it.suggested_bounty !== null && !it.links.order_id" class="bli-sub">{{ t('backlog.propose.bountyHint', 'A plain number: nothing is held until a decider schedules the item.') }}</p>

      <!-- V0679 79-LO: an order no longer live, in one line with its end; a decider schedules the item again (part B2's schedule) -->
      <div v-if="orderSays" class="bli-order-state" data-testid="bli-order-line" :data-order="orderWord(it) || ''">
        <p class="bli-sub">{{ orderSays }}</p>
        <div v-if="again.offer" class="bli-acts">
          <button type="button" class="bli-btn primary" :disabled="busy || !again.enabled" data-testid="bli-schedule-again"
                  @click="act(() => scheduleItem(it!.id))">{{ t('backlog.lapse.scheduleAgain', 'Schedule it again') }}</button>
          <span v-if="again.why" class="bli-sub" data-testid="bli-schedule-why">{{ again.why }}</span>
        </div>
      </div>

      <div class="bli-acts">
        <button v-if="canRaiseHand(it, canAct)" type="button" class="bli-btn" :disabled="busy" data-testid="bli-hand" @click="act(() => raiseHand(it!.id))">
          {{ t('backlog.hand', 'I would take this') }}</button>
        <span v-else-if="it.my_hand" class="bli-mine">{{ t('backlog.handRaised', 'Your hand is raised') }}</span>
        <RouterLink v-if="it.links.order_id && orderLive(it)" :to="{ path: '/guild', query: { order: it.links.order_id } }" class="bli-btn" data-testid="bli-order">
          {{ t('backlog.item.takeOrder', 'Take it on its Guild order') }}</RouterLink>
        <RouterLink v-if="it.links.code_change_id" :to="{ name: 'code-change', params: { id: it.links.code_change_id } }" class="bli-link" data-testid="bli-change">
          {{ t('backlog.item.change', 'Its code change') }}</RouterLink>
      </div>

      <section v-if="dec.accept || dec.drop || dec.ship || dec.mark" class="bli-decide" data-testid="bli-decide">
        <h2>{{ t('backlog.item.decide', 'As its decider') }}</h2>
        <div class="bli-acts">
          <button v-if="dec.accept" type="button" class="bli-btn primary" :disabled="busy" data-testid="bli-accept" @click="act(() => acceptItem(it!.id))">
            {{ t('backlog.item.accept', 'Accept') }}</button>
          <button v-if="dec.drop && !dropping" type="button" class="bli-btn" data-testid="bli-drop-open" @click="dropping = true">{{ t('backlog.item.dropOpen', 'Drop it') }}</button>
          <button v-if="dec.mark" type="button" class="bli-btn" :disabled="busy" data-testid="bli-mark" @click="act(() => markSensitive(it!.id))">
            {{ t('backlog.item.mark', 'Mark security-sensitive') }}</button>
        </div>
        <div v-if="dec.drop && dropping" class="bli-row">
          <input v-model.trim="reason" type="text" maxlength="500" data-testid="bli-drop-reason" :placeholder="t('backlog.item.dropReasonHint', 'Why it is dropped')"
            :aria-label="t('backlog.item.dropReason', 'Dropped because')" />
          <button type="button" class="bli-btn" :disabled="busy || !reason" data-testid="bli-drop" @click="act(() => dropItem(it!.id, reason))">{{ t('backlog.item.drop', 'Drop') }}</button>
        </div>
        <div v-if="dec.ship" class="bli-row">
          <input v-model.trim="release" type="text" maxlength="48" spellcheck="false" data-testid="bli-ship-release" placeholder="V0678"
            :aria-label="t('backlog.item.release', 'The release that carried it')" />
          <button type="button" class="bli-btn" :disabled="busy || !release" data-testid="bli-ship" @click="act(() => recordShipped(it!.id, release))">
            {{ t('backlog.item.ship', 'Record the release') }}</button>
        </div>
      </section>
      <p v-if="error" class="bli-error" role="alert" data-testid="bli-error">{{ error }}</p>
    </article>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import CodeChangesTabs from '@/components/codeChanges/CodeChangesTabs.vue'
import { useI18n } from '@/composables/useI18n'
import { acceptItem, dropItem, getItem, markSensitive, raiseHand, recordShipped, refusalOf, scheduleItem, type BacklogItem } from '@/services/api/backlog'
import { orderChip, orderLine, orderLive, orderWord, scheduleAgain } from '@/services/backlog/orderLine'   // V0679 79-LO
import { fmtDateTime } from '@/services/cockpit/num'
import { getRepoAccount } from '@/services/api/repoAccount'
import { canRaiseHand, decisions } from '@/services/backlog/view'
import { useBacklogWords } from '@/services/backlog/words'
import { useAuthStore } from '@/stores/auth'

const { t, tp } = useI18n()
const { stateWord, kindWord, sizeWord } = useBacklogWords()
const route = useRoute()
const auth = useAuthStore() as any

const it = ref<BacklogItem | null>(null)
const loading = ref(true)
const missing = ref('')
const error = ref('')
const busy = ref(false)
const canAct = ref(false)
const dropping = ref(false)
const reason = ref('')
const release = ref('')

const dec = computed(() => (it.value ? decisions(it.value) : { accept: false, drop: false, ship: false, mark: false }))
// V0679 79-LO: an order no longer live says so, and the state chip never reads as still scheduled
const orderSays = computed(() => (it.value ? orderLine(it.value, t, tp, fmtDateTime) : null))
const again = computed(() => (it.value ? scheduleAgain(it.value) : { offer: false, enabled: false, why: null }))
const chipWord = computed(() => (!it.value ? '' : orderChip(it.value, t) || stateWord(it.value.state)))
const whose = computed(() => (!it.value ? '' : it.value.scope === 'protocol'
  ? t('backlog.scope.protocolItem', 'The protocol')
  : [it.value.organization?.name || it.value.organization?.id, it.value.line?.slug].filter(Boolean).join(' · ')))

async function load() {
  loading.value = true
  try {
    it.value = await getItem(String(route.params.itemId || ''))
  } catch (e) {
    missing.value = refusalOf(e).sentence || t('backlog.item.missing', 'No backlog item with that id.')
  } finally {
    loading.value = false
  }
}

/** One act on the rail; its answer is the item as the rail now holds it. */
async function act(step: () => Promise<BacklogItem>) {
  busy.value = true
  error.value = ''
  try {
    const next = await step()
    if (next && next.id) it.value = next
    else await load()
    dropping.value = false
  } catch (e) {
    error.value = refusalOf(e).sentence || t('backlog.actError', 'That did not go through; try again.')
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  void load()
  if (auth?.isAuthenticated) {
    try { const r = await getRepoAccount(); canAct.value = !!r?.linked && r.state === 'active' } catch { canAct.value = false }
  }
})
</script>

<style scoped>
.bli { --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210); --muted: #8b97a8; max-width: 900px; margin: 0 auto; padding: 0 16px 48px; color: #e8eaed; }
.bli-back { display: inline-block; margin: 14px 0; color: var(--cyan); font-size: 13px; }
.bli-card { display: grid; gap: 14px; padding: 18px; border: 1px solid rgba(var(--cyan-rgb), .16); border-radius: 10px; background: rgba(255, 255, 255, .02); }
.bli-h h1 { margin: 0 0 8px; font-size: 24px; font-weight: 600; line-height: 1.3; }
.bli-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.bli-chip { padding: 3px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--cyan-rgb), .12); color: var(--cyan); }
.bli-chip.dim { background: rgba(255, 255, 255, .06); color: var(--muted); }
.bli-chip.warn { background: rgba(255, 176, 32, .14); color: #ffc46b; }
.bli-where { margin: 8px 0 0; color: var(--muted); font-size: 13px; }
.bli-card h2 { margin: 0 0 4px; font: 600 11px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }
.bli-text { margin: 0; white-space: pre-wrap; line-height: 1.55; }
.bli-sub { margin: 4px 0 0; color: var(--muted); font-size: 13px; }
.bli-paths { margin: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.bli-paths code { font-size: 12px; color: #c8d3e0; }
.bli-meta { margin: 0; display: flex; flex-wrap: wrap; gap: 18px; }
.bli-meta div { display: grid; gap: 2px; }
.bli-meta dt { font: 600 10px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }
.bli-meta dd { margin: 0; font-variant-numeric: tabular-nums; }
.bli-acts, .bli-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.bli-row input { min-height: 34px; min-width: 220px; padding: 0 10px; border-radius: 6px; border: 1px solid rgba(var(--cyan-rgb), .22); background: rgba(0, 0, 0, .25); color: inherit; font: inherit; }
.bli-decide { display: grid; gap: 10px; padding-top: 12px; border-top: 1px solid rgba(var(--cyan-rgb), .12); }
.bli-btn { display: inline-flex; align-items: center; min-height: 34px; padding: 0 14px; border-radius: 6px; border: 1px solid rgba(var(--cyan-rgb), .35); background: none;
  color: var(--cyan); font: inherit; font-weight: 600; text-decoration: none; cursor: pointer; }
.bli-btn.primary { background: var(--cyan); color: #04141a; border-color: transparent; }
.bli-btn:disabled { opacity: .5; cursor: default; }
.bli-mine { color: #9fe8c8; font-size: 13px; }
.bli-link { color: var(--cyan); font-size: 13px; }
.bli-note { margin: 18px 0; color: var(--muted); }
.bli-error { margin: 0; color: #ff9b8a; }
.bli-order-state { display: grid; gap: 8px; padding: 10px 12px; border-radius: 8px; border: 1px solid rgba(var(--cyan-rgb), .16); }   /* V0679 79-LO */
</style>
