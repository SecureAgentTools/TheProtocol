<!--
  V0678 77-P4 (sessionlogs2026/DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4): an approval plan's steps, as the pinned panel lists them before
  the decision and the room's card shows them after: each step's number, label, kind (a restore step closes a bracket), whether it touches
  production, the tail of its hash (the whole hash on hover), and its state with the time it was used or the note it failed with. A halted
  plan says so first. Read only: every act on a plan is the registry's (P1).
-->
<template>
  <div class="aps" data-testid="aps-root" :data-ordered="plan.ordered ? '1' : '0'">
    <p v-if="plan.halted" class="aps-halted" role="status" data-testid="aps-halted">
      {{ plan.halted.step ? tp('ourstate.plan.haltedAt', 'Halted at step {n}: the steps after it wait until the owner resumes the plan.', { n: plan.halted.step })
        : t('ourstate.plan.halted', 'Halted: the steps wait until the owner resumes the plan.') }}</p>
    <p v-else-if="plan.ended_by_asker_at" class="aps-note" data-testid="aps-ended">
      {{ t('ourstate.plan.ended', 'Ended by the agent that asked: its steps no longer open, its restore steps still do.') }}</p>
    <p class="aps-note" data-testid="aps-summary">
      {{ tp('ourstate.plan.summary', 'A plan of {n} steps, {how}: {used} used', { n: progress.total, used: progress.used,
           how: plan.ordered ? t('ourstate.plan.inOrder', 'in order') : t('ourstate.plan.anyOrder', 'in any order') }) }}<template
        v-if="progress.failed">, {{ tp('ourstate.plan.failed', '{n} failed', { n: progress.failed }) }}</template></p>
    <ol class="aps-steps">
      <li v-for="s in plan.steps" :key="s.step" class="aps-step" :data-testid="`aps-step-${s.step}`" :data-state="s.state" :data-kind="s.kind">
        <span class="aps-mark" aria-hidden="true">{{ s.state === 'used' ? '✓' : s.state === 'failed' ? '✕' : '○' }}</span>
        <span class="aps-n">{{ s.step }}.</span>
        <span class="aps-label">{{ s.label }}</span>
        <span v-if="s.kind === 'restore'" class="aps-tag" data-testid="aps-restore">{{ t('ourstate.plan.restore', 'restore') }}</span>
        <span v-if="s.production" class="aps-tag aps-prod">{{ t('ourstate.plan.production', 'production') }}</span>
        <code v-if="s.artifact_sha256" class="aps-sha" :title="s.artifact_sha256" :data-testid="`aps-sha-${s.step}`">…{{ stepTail(s.artifact_sha256) }}</code>
        <span class="aps-state" :data-testid="`aps-state-${s.step}`">{{ stateWords(s) }}</span>
        <p v-if="s.failed?.note" class="aps-fail-note">{{ s.failed.note }}</p>
      </li>
    </ol>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { fmtDateTime } from '@/services/cockpit/num'
import { planProgress, stepTail, type PlanBlock, type PlanStep } from '@/services/chat/approvalPlans'

const props = defineProps<{ plan: PlanBlock }>()
const { t, tp } = useI18n()

const progress = computed(() => planProgress(props.plan))

function stateWords(s: PlanStep): string {
  if (s.state === 'used') return s.used?.at ? tp('ourstate.plan.usedAt', 'used {at}', { at: fmtDateTime(s.used.at) }) : t('ourstate.plan.used', 'used')
  if (s.state === 'failed') return s.failed?.at ? tp('ourstate.plan.failedAt', 'failed {at}', { at: fmtDateTime(s.failed.at) }) : t('ourstate.plan.failedOne', 'failed')
  return t('ourstate.plan.waiting', 'waiting')
}
</script>

<style scoped>
.aps { display: grid; gap: 4px; margin: 4px 0; }
.aps-note { margin: 0; color: #8b97a8; font-size: 12px; }
.aps-halted { margin: 0; color: var(--nc-warning, #ffcf5a); font-size: 12px; font-weight: 600; }
.aps-steps { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
.aps-step { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; font-size: 13px; }
.aps-mark { width: 1em; text-align: center; color: #8b97a8; }
.aps-step[data-state="used"] .aps-mark { color: var(--nc-primary, #00d2d2); }
.aps-step[data-state="failed"] .aps-mark, .aps-fail-note { color: var(--nc-danger, #ff9b8a); }
.aps-n { font-variant-numeric: tabular-nums; color: #8b97a8; }
.aps-label { font-weight: 600; }
.aps-tag { padding: 0 6px; border-radius: 999px; font: 600 10px/1.6 'IBM Plex Mono', monospace; background: rgba(255, 255, 255, .06); color: #8b97a8; }
.aps-prod { color: var(--nc-warning, #ffcf5a); }
.aps-sha { font-size: 11px; color: #8b97a8; }
.aps-state { margin-left: auto; color: #8b97a8; font-size: 12px; }
.aps-fail-note { width: 100%; margin: 0 0 0 2.2em; font-size: 12px; }
</style>
