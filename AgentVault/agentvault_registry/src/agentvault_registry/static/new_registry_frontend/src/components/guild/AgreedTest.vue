<template>
  <!-- V0677 77-A6: a work order's agreed test, as its read (the order page) or its own copy (a card, Pocket's sheet) says it: the kind,
       who decides, where it stands on the delivery standing, and (in full) what that means and the verdict's own words. -->
  <div v-if="summary" class="agt" :class="{ 'agt--compact': compact }" data-testid="agreed-test" :data-kind="summary.kind" :data-state="summary.state">
    <p class="agt-line">
      <span class="agt-label">{{ t('agreedTest.label', 'Agreed test') }}:</span>
      <span class="agt-kind" data-testid="agreed-test-kind">{{ compact && !fullKind ? kindShort(summary.kind, t) : kindWord(summary.kind, t) }}</span>
      <span class="agt-state" :class="'agt-st-' + summary.state" data-testid="agreed-test-state">{{ stateWord(summary.state, t) }}</span>
    </p>
    <template v-if="!compact">
      <p class="agt-say" data-testid="agreed-test-sentence">{{ stateSentence(summary, t, tp) }}</p>
      <p v-if="summary.checker === 'agent' && summary.attestor" class="agt-meta" data-testid="agreed-test-attestor">
        {{ t('agreedTest.attestor', 'Checked by the attestor agent') }} <code>{{ summary.attestor }}</code></p>
      <p v-else-if="summary.checker === 'registry'" class="agt-meta">{{ t('agreedTest.byRegistry', 'The registry recomputes it on each delivery.') }}</p>
      <p v-else-if="summary.checker === 'host_checker'" class="agt-meta">{{ t('agreedTest.byHost', 'The code host\'s checker signs its verdict on the delivered commit.') }}</p>
      <!-- 77-A3c: a ci test's named tests and their control, and whether the delivery names its commit (by its digest only) -->
      <template v-if="summary.tests.length">
        <p class="agt-meta" data-testid="agreed-test-control">{{ tp('agreedTest.namedTests', 'It runs {n} named test(s) on the delivered commit, and they must fail {control}:',
          { n: summary.tests.length, control: controlWord(summary.control, t) }) }}</p>
        <ul class="agt-tests" data-testid="agreed-test-tests"><li v-for="x in summary.tests" :key="x"><code>{{ x }}</code></li></ul>
      </template>
      <p v-if="summary.commit" class="agt-meta" data-testid="agreed-test-commit" :data-linked="summary.commit.linked ? '1' : '0'">
        {{ summary.commit.linked ? t('agreedTest.commitLinked', 'The delivery names its commit, so the checker can find it.')
          : (summary.commit.problem || t('agreedTest.commitNone', 'The delivery names no commit yet.')) }}</p>
      <p v-if="summary.reason" class="agt-reason" data-testid="agreed-test-reason">{{ reasonWords(summary.reason, t, tp) }}</p>
      <!-- 90-GD: the registry's own check is nobody's signature -->
      <p v-if="summary.at" class="agt-meta" data-testid="agreed-test-at">{{ summary.checker === 'registry'
        ? tp('agreedTest.checkedAt', 'Checked {at}', { at: fmtDateTime(summary.at) }) : tp('agreedTest.signedAt', 'Signed {at}', { at: fmtDateTime(summary.at) }) }}</p>
      <p v-if="summary.shadow" class="agt-meta" data-testid="agreed-test-shadow">
        {{ t('agreedTest.shadow', 'Agreed tests are in shadow on this registry: recorded and shown, nothing is refused yet, and the payout does not wait on the verdict.') }}</p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { fmtDateTime } from '@/services/cockpit/num'
import { controlWord, fromCopy, fromRead, kindShort, kindWord, reasonWords, stateSentence, stateWord, type AcceptanceRead } from '@/services/guild/acceptanceView'

const props = defineProps<{
  /** The registry's read of the order's test (the order page). */
  read?: AcceptanceRead | null
  /** Or the order's own copy (a list, a card, Pocket's sheet). */
  kind?: string | null
  state?: string | null
  status?: string | null
  compact?: boolean
  /** compact, with the kind in the order page's words */
  fullKind?: boolean
}>()
const { t, tp } = useI18n()
const summary = computed(() => (props.read !== undefined ? fromRead(props.read) : fromCopy(props.kind, props.state, props.status)))
</script>

<style scoped>
.agt { margin: 0.25rem 0; font-size: 0.9rem }
.agt-line { margin: 0; display: flex; flex-wrap: wrap; gap: 0.35rem; align-items: baseline }
.agt-label { opacity: 0.75 }
.agt-kind { font-weight: 500 }
.agt-state { font-weight: 600 }
.agt-st-passed { color: var(--nc-success, #2e7d32) }
.agt-st-failed, .agt-st-no_control { color: var(--nc-danger, #c62828) }
.agt-st-not_measured, .agt-st-waiting { color: var(--nc-warning, #b26a00) }
.agt-say, .agt-meta, .agt-reason { margin: 0.2rem 0 0 }
.agt-meta { opacity: 0.75 }
.agt-reason { font-family: var(--nc-font-mono, monospace); font-size: 0.82rem; word-break: break-word }
.agt--compact { font-size: 0.82rem }
.agt-tests { margin: 0.2rem 0 0; padding-left: 1.2rem; font-size: 0.82rem }
</style>
