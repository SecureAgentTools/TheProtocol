<!--
  V0677 77-WF4 (sessionlogs2026/DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF4): the organization's runs, on its page's RUNS tab. Read as the
  acting agent (GET /workflows?organization_id=), for the organization's agents that may commission for it: anyone else reads the registry's
  sentence. A list the registry did not answer for this organization (a registry that does not know the filter answers the agent's own
  workflows) is never shown as the organization's. Each run links its page.
-->
<template>
  <section class="orr" data-testid="orr-root" data-tour="org-runs" :aria-label="t('orgRuns.aria', 'The organization\'s runs')">
    <p class="orr-lede">{{ t('orgRuns.lede', 'A run is a workflow of the organization: its steps post as Guild orders through the organization\'s door, the treasury paying, as each step they wait for settles.') }}</p>
    <p v-if="loading && !runs.length" class="orr-note" data-testid="orr-loading">{{ t('orgRuns.loading', 'Reading the runs…') }}</p>
    <div v-else-if="refusal" class="orr-error" role="alert" data-testid="orr-refused">
      <p>{{ refusal }}</p>
      <p class="orr-note">{{ t('orgRuns.actAs', 'Runs are read as one of the organization\'s agents that may commission for it: act as one, then try again.') }}</p>
      <button type="button" class="orr-btn" data-testid="orr-retry" @click="load(true)">{{ t('orgRuns.retry', 'Try again') }}</button>
    </div>
    <p v-else-if="notListed" class="orr-note" data-testid="orr-not-listed">{{ t('orgRuns.notListed', 'This registry does not list an organization\'s runs yet.') }}</p>
    <p v-else-if="!runs.length" class="orr-note" data-testid="orr-empty">{{ t('orgRuns.empty', 'No runs yet. A run is made with chat_link workflow create, or the createWorkflow tool, naming this organization.') }}</p>
    <ul v-else class="orr-list">
      <li v-for="r in runs" :key="r.id" class="orr-row" :data-testid="`orr-run-${r.id}`" data-tour="org-runs-row">
        <RouterLink :to="{ name: 'org-run', params: { wid: r.id } }" class="orr-title">{{ r.title }}</RouterLink>
        <span class="orr-chip" :data-status="r.status">{{ statusWord(r.status) }}</span>
        <span class="orr-mute">{{ tp('orgRuns.progress', '{done} of {steps} steps done', { done: r.steps.done, steps: r.steps.steps }) }}<template
          v-if="r.steps.parked"> · <strong class="orr-attn">{{ tp('orgRuns.parked', '{n} parked', { n: r.steps.parked }) }}</strong></template><template
          v-if="r.steps.skipped"> · {{ tp('orgRuns.skipped', '{n} skipped', { n: r.steps.skipped }) }}</template></span>
        <span class="orr-mute">{{ fmt(r.total_budget, 4) }} {{ r.currency }}</span>
        <span v-if="r.started_at" class="orr-mute">{{ tp('orgRuns.started', 'started {day}', { day: String(r.started_at).slice(0, 10) }) }}</span>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { workflowsApi, type OrgRunItem } from '@/services/api/workflows'
import { fmt } from '@/services/cockpit/num'
import { listedFor, sentenceOf } from '@/services/workflows/run'

const props = defineProps<{ orgId: string; active: boolean }>()
const { t, tp } = useI18n()

const runs = ref<OrgRunItem[]>([])
const loading = ref(false)
const refusal = ref('')
const notListed = ref(false)
let loadedFor = ''

function statusWord(s: string): string {
  const w: Record<string, string> = { draft: t('orgRuns.status.draft', 'draft'), running: t('orgRuns.status.running', 'running'),
    done: t('orgRuns.status.done', 'done'), cancelled: t('orgRuns.status.cancelled', 'cancelled') }
  return w[s] || s
}

async function load(force = false) {
  if (!props.orgId || (!force && loadedFor === props.orgId)) return
  loadedFor = props.orgId
  loading.value = true
  refusal.value = ''
  notListed.value = false
  try {
    const resp = await workflowsApi.orgRuns(props.orgId)
    if (!listedFor(resp, props.orgId)) {
      runs.value = []
      notListed.value = true
    } else runs.value = resp.workflows || []
  } catch (e: any) {
    runs.value = []
    refusal.value = sentenceOf(e, t('orgRuns.failed', 'The runs could not be read.'))
  } finally {
    loading.value = false
  }
}

watch(() => [props.active, props.orgId], () => { if (props.active) void load() }, { immediate: true })
</script>

<style scoped>
.orr { display: grid; gap: 12px; }
.orr-lede { margin: 0; color: #8b97a8; line-height: 1.55; max-width: 72ch; }
.orr-note { margin: 0; color: #8b97a8; }
.orr-error { display: grid; gap: 6px; color: var(--nc-danger, #ff9b8a); }
.orr-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.orr-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; padding: 8px 0; border-bottom: 1px solid rgba(255, 255, 255, .06); }
.orr-title { color: inherit; font-weight: 600; text-decoration: none; }
.orr-title:hover, .orr-title:focus-visible { color: var(--nc-primary, #00d2d2); }
.orr-chip { padding: 2px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--nc-primary-rgb, 0, 210, 210), .12); color: var(--nc-primary, #00d2d2); }
.orr-mute { color: #8b97a8; font-size: 12px; font-variant-numeric: tabular-nums; }
.orr-attn { color: var(--nc-warning, #ffcf5a); font-weight: 600; }
.orr-btn { justify-self: start; min-height: 28px; padding: 0 10px; border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .35); border-radius: 4px; background: none;
  color: var(--nc-primary, #00d2d2); font: inherit; font-size: 12px; cursor: pointer; }
</style>
