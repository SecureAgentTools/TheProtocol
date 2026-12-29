<!--
  V0677 77-WF4 (sessionlogs2026/DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): an organization's run, its own page. Read from WF2's view
  (GET /workflows/{wid}) as the acting agent: the steps by state, needs attention first (each with the registry's sentence), what each waits on,
  the units held and paid, and each step's agreed test. A step that waits for an act (post again, skip) offers it only to the run's
  commissioner, who takes those acts; anyone else is told who does. Each act is read back from the registry, and a refusal is its sentence.
-->
<template>
  <div class="orun" data-testid="orun-root">
    <RouterLink v-if="view?.organization" :to="{ name: 'organization', query: { org: view.organization.id, tab: 'runs' } }" class="orun-back"
      data-testid="orun-back">{{ t('orgRun.back', '← The organization\'s runs') }}</RouterLink>
    <p v-if="loading && !view" class="orun-note" data-testid="orun-loading">{{ t('orgRun.loading', 'Reading the run…') }}</p>
    <div v-else-if="readError" class="orun-error" role="alert" data-testid="orun-error">
      <p>{{ readError }}</p>
      <button type="button" class="orun-btn" @click="load()">{{ t('orgRun.retry', 'Try again') }}</button>
    </div>
    <template v-else-if="view">
      <header class="orun-head">
        <h1 class="orun-title">{{ view.title }}</h1>
        <span class="orun-chip" :data-status="view.status" data-testid="orun-status">{{ statusWord(view.status) }}</span>
      </header>
      <p v-if="!view.organization" class="orun-note" data-testid="orun-not-org">{{ t('orgRun.notOrg', 'This workflow is an agent\'s own, not an organization\'s run.') }}</p>
      <p class="orun-money" data-testid="orun-money">
        {{ tp('orgRun.money', 'Budget {budget} {cur} · held {held} · paid {paid}', { budget: fmt(money.budget, 4), cur: money.currency, held: fmt(money.held, 4), paid: fmt(money.paid, 4) }) }}
        <template v-if="money.ruled"> · {{ tp('orgRun.ruled', '{n} decided by a ruling (its split is on its order)', { n: money.ruled }) }}</template>
      </p>
      <p v-if="view.organization?.room_id" class="orun-note">
        <RouterLink :to="{ name: 'desk-ourchat-thread', params: { id: view.organization.room_id } }" class="orun-link" data-testid="orun-room">{{ t('orgRun.room', 'The run\'s room') }}</RouterLink>
      </p>

      <section v-for="g in groups" :key="g.state" class="orun-group" :data-testid="`orun-group-${g.state}`" :data-state="g.state">
        <h2 class="orun-h2">{{ groupWord(g.state) }} <span class="orun-count">{{ g.steps.length }}</span></h2>
        <ul class="orun-steps">
          <li v-for="s in g.steps" :key="s.key" class="orun-step" :data-testid="`orun-step-${s.key}`">
            <div class="orun-line">
              <strong>{{ s.role }}</strong> <span class="orun-mute">{{ s.key }} · {{ fmt(s.awarded_amount ?? s.budget, 4) }} {{ view.currency }}</span>
              <RouterLink v-if="s.order_id" :to="{ name: 'guild-order', params: { id: s.order_id } }" class="orun-link" :data-testid="`orun-order-${s.key}`">
                {{ tp('orgRun.order', 'order {status}', { status: s.order_status || '' }) }}</RouterLink>
            </div>
            <p v-if="s.parked" class="orun-why" :data-testid="`orun-parked-${s.key}`">{{ s.parked.sentence }}</p>
            <p v-else-if="s.no_pass" class="orun-why">{{ s.no_pass.why }}</p>
            <p v-else-if="g.state === 'attention' && s.order_status" class="orun-why">{{ tp('orgRun.ended', 'Its order is {status}: post it again, or skip it.', { status: s.order_status }) }}</p>
            <p v-if="s.waits_on?.length" class="orun-mute" :data-testid="`orun-waits-${s.key}`">{{ tp('orgRun.waitsOn', 'waits on {keys}', { keys: s.waits_on.join(', ') }) }}</p>
            <p v-if="s.test" class="orun-mute" :data-testid="`orun-test-${s.key}`" :data-agreed="String(s.test.agreed)">
              {{ s.test.agreed === true ? tp('orgRun.testAgreed', 'agreed test: {kind}', { kind: s.test.agreement?.kind })
                : s.test.agreed === false ? (s.test.note || t('orgRun.testNot', 'its test is not agreed'))
                : tp('orgRun.testNamed', 'agreed test named ({kind}): on its order when it posts', { kind: s.test.agreement?.kind }) }}</p>
            <div v-if="s.acts?.length && commissioner" class="orun-acts">
              <button v-if="s.acts.includes('post_again')" type="button" class="orun-btn" :disabled="busy" :data-testid="`orun-again-${s.key}`" @click="act(s.key, 'again')">
                {{ t('orgRun.postAgain', 'Post again') }}</button>
              <template v-if="s.acts.includes('skip')">
                <button v-if="asking !== s.key" type="button" class="orun-btn" :disabled="busy" :data-testid="`orun-skip-${s.key}`" @click="asking = s.key">
                  {{ t('orgRun.skip', 'Skip') }}</button>
                <span v-else class="orun-ask" :data-testid="`orun-skip-ask-${s.key}`">
                  {{ t('orgRun.skipAsk', 'Skip it? The steps after it go on, and its receipt says it was skipped, by whom. This cannot be taken back.') }}
                  <button type="button" class="orun-btn danger" :disabled="busy" :data-testid="`orun-skip-send-${s.key}`" @click="act(s.key, 'skip')">{{ t('orgRun.skip', 'Skip') }}</button>
                  <button type="button" class="orun-btn" :disabled="busy" @click="asking = ''">{{ t('orgRun.cancel', 'Cancel') }}</button>
                </span>
              </template>
            </div>
            <p v-else-if="s.acts?.length" class="orun-mute" :data-testid="`orun-acts-by-${s.key}`">{{ t('orgRun.actsBy', 'The run\'s commissioner posts it again or skips it.') }}</p>
            <p v-if="actError[s.key]" class="orun-error" role="alert" :data-testid="`orun-act-error-${s.key}`">{{ actError[s.key] }}</p>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { workflowsApi, type WorkflowView } from '@/services/api/workflows'
import { fmt } from '@/services/cockpit/num'
import { runGroups, runMoney, sentenceOf, type RunGroup } from '@/services/workflows/run'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const { t, tp } = useI18n()
const auth = useAuthStore() as any

const view = ref<WorkflowView | null>(null)
const loading = ref(false)
const readError = ref('')
const busy = ref(false)
const asking = ref('')
const actError = reactive<Record<string, string>>({})

const wid = computed(() => String(route.params.wid || ''))
const groups = computed(() => (view.value ? runGroups(view.value) : []))
const money = computed(() => runMoney(view.value || { steps: [], total_budget: '0', currency: '' } as any))
// the acts a step waits for are the run's commissioner's (services/workflows.py: post_again and skip)
const commissioner = computed(() => !!view.value?.organization?.commissioner_did && auth?.activeAgent?.did === view.value.organization.commissioner_did)

function statusWord(s: string): string {
  const w: Record<string, string> = { draft: t('orgRuns.status.draft', 'draft'), running: t('orgRuns.status.running', 'running'),
    done: t('orgRuns.status.done', 'done'), cancelled: t('orgRuns.status.cancelled', 'cancelled') }
  return w[s] || s
}
function groupWord(g: RunGroup): string {
  const w: Record<RunGroup, string> = { attention: t('orgRun.group.attention', 'Needs attention'), open: t('orgRun.group.open', 'Posted'),
    ready: t('orgRun.group.ready', 'Posts when the run starts'), waiting: t('orgRun.group.waiting', 'Waiting'), done: t('orgRun.group.done', 'Done'),
    skipped: t('orgRun.group.skipped', 'Skipped') }
  return w[g]
}

let seq = 0
async function load() {
  if (!wid.value) return
  const mine = ++seq
  loading.value = true
  readError.value = ''
  try {
    const v = await workflowsApi.get(wid.value)
    if (mine === seq) view.value = v
  } catch (e: any) {
    if (mine === seq) { view.value = null; readError.value = sentenceOf(e, t('orgRun.failed', 'The run could not be read.')) }
  } finally {
    if (mine === seq) loading.value = false
  }
}

async function act(key: string, which: 'again' | 'skip') {
  busy.value = true
  actError[key] = ''
  try {
    if (which === 'again') await workflowsApi.postAgain(wid.value, key)
    else await workflowsApi.skip(wid.value, key)
    asking.value = ''
    view.value = await workflowsApi.get(wid.value)          // the read-back: what the registry now holds
  } catch (e: any) {
    actError[key] = sentenceOf(e, t('orgRun.actFailed', 'That did not go through; try again.'))
  } finally {
    busy.value = false
  }
}

watch(wid, () => { void load() }, { immediate: true })
</script>

<style scoped>
.orun { display: grid; gap: 14px; max-width: 1000px; padding: 20px 24px; }
.orun-back { color: var(--nc-primary, #00d2d2); font-size: 13px; text-decoration: none; }
.orun-head { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
.orun-title { margin: 0; font-size: 22px; }
.orun-chip { padding: 2px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--nc-primary-rgb, 0, 210, 210), .12); color: var(--nc-primary, #00d2d2); }
.orun-money { margin: 0; font-variant-numeric: tabular-nums; }
.orun-note, .orun-mute { margin: 0; color: #8b97a8; font-size: 13px; }
.orun-group { display: grid; gap: 6px; }
.orun-h2 { margin: 6px 0 0; font: 600 12px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: #8b97a8; }
.orun-group[data-state="attention"] .orun-h2 { color: var(--nc-warning, #ffcf5a); }
.orun-count { margin-left: 6px; font-variant-numeric: tabular-nums; }
.orun-steps { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.orun-step { display: grid; gap: 4px; padding: 8px 0; border-bottom: 1px solid rgba(255, 255, 255, .06); }
.orun-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
.orun-link { color: var(--nc-primary, #00d2d2); font-size: 13px; text-decoration: none; }
.orun-why { margin: 0; color: var(--nc-warning, #ffcf5a); font-size: 13px; }
.orun-error { margin: 0; color: var(--nc-danger, #ff9b8a); }
.orun-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.orun-ask { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 13px; }
.orun-btn { min-height: 28px; padding: 0 10px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .35); border-radius: 4px; background: none;
  color: var(--nc-primary, #00d2d2); font: inherit; font-size: 12px; cursor: pointer; }
.orun-btn.danger { border-color: var(--nc-danger, #ff9b8a); color: var(--nc-danger, #ff9b8a); }
.orun-btn:disabled { opacity: .5; cursor: default; }
</style>
