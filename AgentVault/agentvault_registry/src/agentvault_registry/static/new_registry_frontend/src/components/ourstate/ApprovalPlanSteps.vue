<!--
  V0678 77-P4 (sessionlogs2026/DESIGN_2026-11-25_APPROVAL_PLANS.md, part P4): an approval plan's steps, as the pinned panel lists them before
  the decision and the room's card shows them after: each step's number, label, kind (a restore step closes a bracket), whether it touches
  production, the tail of its hash (the whole hash on hover), and its state with the time it was used or the note it failed with. A halted
  plan says so first. Every state is the registry's (P1).
  91-IN: where the registry says the plan waits for a decision, whoever decides gets the buttons here (go on; accept or refuse a change
  of one step), and everybody else reads who decides. A change that waits shows both acts and why.
-->
<template>
  <div class="aps" data-testid="aps-root" :data-ordered="plan.ordered ? '1' : '0'">
    <p v-if="plan.halted" class="aps-halted" role="status" data-testid="aps-halted">
      {{ plan.halted.step ? tp('ourstate.plan.haltedAt', 'Halted at step {n}: the steps after it wait until the plan is resumed.', { n: plan.halted.step })
        : t('ourstate.plan.halted', 'Halted: the steps wait until the plan is resumed.') }}</p>
    <div v-if="waits && canDecide && plan.halted && !plan.ended_by_asker_at" class="aps-act" data-testid="aps-go-on-row">
      <button type="button" class="aps-btn aps-yes" data-testid="aps-go-on" :disabled="busy" @click="emit('go-on')">
        {{ t('ourstate.plan.goOn', 'Go on') }}</button>
      <span class="aps-note">{{ t('ourstate.plan.goOnSays', 'The failed step may be tried once more; the later steps follow.') }}</span>
    </div>
    <p v-if="!plan.halted && plan.ended_by_asker_at" class="aps-note" data-testid="aps-ended">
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
        <!-- 91-CA: what this step's act will do; a change that waits shows both sets below instead -->
        <div v-if="!waitingChange(s) && (s.act_facts || s.production)" class="aps-facts" :data-testid="`aps-facts-${s.step}`">
          <ActFacts v-if="readActFacts(s.act_facts)" :facts="readActFacts(s.act_facts)!" />
          <p v-else-if="!actFactsShowable(s.act_facts)" class="aps-old" role="alert">
            {{ t('ourstate.act.olderPage', 'This page is older than the act’s facts. Reload it, then try again.') }}</p>
          <p v-else-if="plan.steps_read" class="aps-note" data-testid="aps-act-none">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
        </div>
        <div v-if="waitingChange(s)" class="aps-change" :data-testid="`aps-change-${s.step}`">
          <p class="aps-change-head">{{ t('ourstate.plan.changeAsked', 'Asks to open another act. Until this is decided, the step opens nothing.') }}</p>
          <!-- 91-CA: where the acts state facts, each label stands over its own set below -->
          <template v-if="!changeFacts(s)">
            <p>{{ tp('ourstate.plan.changeNow', 'Now: {label}', { label: waitingChange(s)!.old.label }) }}
              <code class="aps-sha" :title="waitingChange(s)!.old.artifact_sha256">…{{ stepTail(waitingChange(s)!.old.artifact_sha256) }}</code></p>
            <p>{{ tp('ourstate.plan.changeNew', 'Instead: {label}', { label: waitingChange(s)!.new.label }) }}
              <code class="aps-sha" :title="waitingChange(s)!.new.artifact_sha256">…{{ stepTail(waitingChange(s)!.new.artifact_sha256) }}</code></p>
          </template>
          <p v-if="waitingChange(s)!.reason" class="aps-note">{{ tp('ourstate.plan.changeWhy', 'Why: {reason}', { reason: waitingChange(s)!.reason! }) }}</p>
          <!-- 91-CA: both sets whole, the one asked now first (on a wide card it stands on the right) -->
          <p v-if="!changeShowable(s)" class="aps-old" role="alert">
            {{ t('ourstate.act.olderPage', 'This page is older than the act’s facts. Reload it, then try again.') }}</p>
          <div v-else-if="changeFacts(s)" class="aps-sets" :data-testid="`aps-sets-${s.step}`">
            <div class="aps-set" data-testid="aps-set-now">
              <p class="aps-change-head">{{ t('ourstate.act.now', 'Asked now') }}</p>
              <p>{{ waitingChange(s)!.new.label }}
                <code class="aps-sha" :title="waitingChange(s)!.new.artifact_sha256">…{{ stepTail(waitingChange(s)!.new.artifact_sha256) }}</code></p>
              <ActFacts :facts="changeFacts(s)!.now" :marks="changeFacts(s)!.marks" />
            </div>
            <div class="aps-set aps-before" data-testid="aps-set-before">
              <p class="aps-change-head">{{ t('ourstate.act.before', 'Approved before') }}</p>
              <p>{{ waitingChange(s)!.old.label }}
                <code class="aps-sha" :title="waitingChange(s)!.old.artifact_sha256">…{{ stepTail(waitingChange(s)!.old.artifact_sha256) }}</code></p>
              <ActFacts v-if="changeFacts(s)!.before" :facts="changeFacts(s)!.before!" :marks="changeFacts(s)!.marks" dim />
              <p v-else class="aps-note">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
            </div>
          </div>
          <p v-if="changeFacts(s)" class="aps-note">{{ t('ourstate.act.onlyChange', 'If you accept, the step can only start with exactly the new facts.') }}</p>
          <div v-if="waits && canDecide" class="aps-act">
            <button type="button" class="aps-btn aps-yes" :data-testid="`aps-accept-${s.step}`" :disabled="busy || !changeShowable(s)"
                    @click="accept(s)">{{ t('ourstate.plan.accept', 'Accept the change') }}</button>
            <button type="button" class="aps-btn" :data-testid="`aps-refuse-${s.step}`" :disabled="busy"
                    @click="emit('change', waitingChange(s)!.id, 'deny')">{{ t('ourstate.plan.refuse', 'Refuse the change') }}</button>
          </div>
        </div>
      </li>
    </ol>
    <p v-if="plan.steps.some((s) => readActFacts(s.act_facts))" class="aps-note" data-testid="aps-only-steps">
      {{ t('ourstate.act.onlySteps', 'Each step can only start with exactly its own facts.') }}</p>
    <p v-if="waits && !canDecide" class="aps-note" data-testid="aps-who">
      {{ t('ourstate.approvals.whoDecides', "The organization's owner or a named approver decides these.") }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import ActFacts from '@/components/chat/ActFacts.vue'   // 91-CA
import { actFactsDiff, actFactsShowable, readActFacts } from '@/services/chat/actFacts'
import { useI18n } from '@/composables/useI18n'
import { fmtDateTime } from '@/services/cockpit/num'
import { planProgress, stepTail, waitingChange, type PlanBlock, type PlanStep } from '@/services/chat/approvalPlans'

const props = defineProps<{
  plan: PlanBlock
  /** 91-IN: the registry's list says this plan waits for a decision now */
  waits?: boolean
  /** the viewer is the organization's owner or a named approver */
  canDecide?: boolean
  busy?: boolean
}>()
const emit = defineEmits<{ (e: 'go-on'): void; (e: 'change', amendmentId: string, decision: 'approve' | 'deny', shown?: string[]): void }>()
const { t, tp } = useI18n()

const progress = computed(() => planProgress(props.plan))

/** 91-CA: the waiting change's two sets of facts, both shown whole or not at all. */
function changeShowable(s: PlanStep): boolean {
  const c = waitingChange(s)
  return !c || (actFactsShowable(c.old.act_facts) && actFactsShowable(c.new.act_facts))
}
/** 91-CA: accepting a change whose facts were drawn names the change's digest; the registry takes it only so. */
function accept(s: PlanStep): void {
  const c = waitingChange(s)!
  if (changeFacts(s) && c.facts_digest) emit('change', c.id, 'approve', [c.facts_digest])
  else emit('change', c.id, 'approve')
}
function changeFacts(s: PlanStep) {
  const c = waitingChange(s)
  const now = readActFacts(c?.new.act_facts)
  if (!c || !now) return null
  const before = readActFacts(c.old.act_facts)
  return { now, before, marks: actFactsDiff(before, now) }
}

function stateWords(s: PlanStep): string {
  if (s.state === 'used') return s.used?.at ? tp('ourstate.plan.usedAt', 'used {at}', { at: fmtDateTime(s.used.at) }) : t('ourstate.plan.used', 'used')
  if (s.state === 'failed') return s.failed?.at ? tp('ourstate.plan.failedAt', 'failed {at}', { at: fmtDateTime(s.failed.at) }) : t('ourstate.plan.failedOne', 'failed')
  return t('ourstate.plan.waiting', 'waiting')
}
</script>

<style scoped>
.aps { display: grid; gap: 4px; margin: 4px 0; }
.aps-note { margin: 0; color: #8b97a8; font-size: 12px; }
.aps-old { margin: 0; color: var(--nc-warning, #ffcf5a); font-size: 12px; }
.aps-facts { width: 100%; margin: 2px 0 4px 2.2em; }
.aps-change { container-type: inline-size; }
.aps-sets { display: grid; gap: 8px; margin: 4px 0; }
.aps-set { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
@container (min-width: 520px) { .aps-sets { grid-template-columns: 1fr 1fr; } .aps-before { order: -1; } }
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
.aps-change { width: 100%; margin: 4px 0 0 2.2em; padding: 6px 8px; border-radius: 8px; background: rgba(255, 170, 0, 0.10); font-size: 13px; }
.aps-change p { margin: 0 0 2px; overflow-wrap: anywhere; }
.aps-change-head { font-weight: 600; font-size: 12px; }
.aps-act { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 4px; }
.aps-btn { min-height: 44px; padding: 0 14px; border-radius: 8px; border: 1px solid color-mix(in srgb, currentColor 45%, transparent);
  background: transparent; color: inherit; font: inherit; cursor: pointer; }
.aps-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.aps-yes { background: var(--nc-success, #00ff88); border-color: transparent; color: var(--nc-void, #060810); font-weight: 600; }
</style>
