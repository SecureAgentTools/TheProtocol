<!--
  91-CA: what a phone confirmation of an approval shows of the acts, read from the challenge the registry made out of its records
  (services/chat_approvals.challenge_facts): each request's facts, each plan step's, and a change's two sets, the one asked now first.
  Facts this page cannot show whole are not shown at all; the caller keeps its button off (challengeActsShowable).
-->
<template>
  <div v-if="shows" class="chacts" data-testid="challenge-acts">
    <p v-if="!showable" class="chacts-old" role="alert" data-testid="challenge-acts-old">
      {{ t('ourstate.act.olderPage', 'This page is older than the act’s facts. Reload it, then try again.') }}</p>
    <template v-else>
      <template v-for="a in acts" :key="a.approval_id">
        <p v-if="acts.length > 1" class="chacts-title">{{ a.title }}</p>
        <ActFacts v-if="a.shown" :facts="a.shown" :head="t('ourstate.act.head', 'What it will do')"
                  :only="t('ourstate.act.only', 'The act can only start with exactly these facts.')" />
        <p v-else-if="a.production" class="chacts-none" data-testid="challenge-acts-none">
          {{ t('ourstate.act.none', 'This act states no facts.') }}</p>
      </template>
      <p v-if="bare" class="chacts-none" data-testid="challenge-acts-none">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
      <template v-if="withSteps">
        <div v-for="s in steps" :key="`${s.approval_id}-${s.step}`" class="chacts-step">
          <p class="chacts-title">{{ s.step }}. {{ s.label }}</p>
          <ActFacts v-if="s.shown" :facts="s.shown" />
          <p v-else-if="s.production" class="chacts-none">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
        </div>
        <p v-if="steps.some((s) => s.shown)" class="chacts-only">
          {{ t('ourstate.act.onlySteps', 'Each step can only start with exactly its own facts.') }}</p>
      </template>
      <template v-if="change">
        <p class="chacts-title">{{ t('ourstate.act.now', 'Asked now') }}</p>
        <ActFacts v-if="change.now" :facts="change.now" :marks="change.marks" />
        <p v-else class="chacts-none">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
        <p class="chacts-title">{{ t('ourstate.act.before', 'Approved before') }}</p>
        <ActFacts v-if="change.before" :facts="change.before" :marks="change.marks" dim />
        <p v-else class="chacts-none">{{ t('ourstate.act.none', 'This act states no facts.') }}</p>
        <p v-if="change.now" class="chacts-only">
          {{ t('ourstate.act.onlyChange', 'If you accept, the step can only start with exactly the new facts.') }}</p>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import ActFacts from '@/components/chat/ActFacts.vue'
import { actFactsDiff, challengeActsShowable, readActFacts } from '@/services/chat/actFacts'

const props = withDefaults(defineProps<{
  /** the challenge's facts */
  facts: Record<string, any> | null | undefined
  /** the caller lists a plan's steps itself (with their facts), so they are left out here */
  withSteps?: boolean
}>(), { withSteps: true })
const { t } = useI18n()

const rows = (v: unknown): any[] => (Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') : [])
const showable = computed(() => challengeActsShowable(props.facts))
const acts = computed(() => rows(props.facts?.acts).map((a) => ({ ...a, shown: readActFacts(a.act_facts) })))
const steps = computed(() => rows(props.facts?.plan_steps).map((s) => ({ ...s, shown: readActFacts(s.act_facts) })))
const change = computed(() => {
  const c = props.facts?.amendment
  const now = readActFacts(c?.new?.act_facts)
  const before = readActFacts(c?.old?.act_facts)
  if (!now && !before) return null
  return { now, before, marks: now && before ? actFactsDiff(before, now) : null }
})
// a production request of which no facts at all were stated: the challenge carries no `acts`
const bare = computed(() => props.facts?.action === 'chat.approval' && !!props.facts?.production_impact
  && !acts.value.length && !steps.value.length && !props.facts?.amendment)
const shows = computed(() => !showable.value || bare.value || acts.value.length > 0 || !!change.value
  || (props.withSteps && steps.value.some((s) => s.shown || s.production)))
</script>

<style scoped>
.chacts { display: flex; flex-direction: column; gap: 6px; margin: 6px 0; text-align: left; }
.chacts p { margin: 0; }
.chacts-title { font-weight: 600; font-size: 0.85rem; overflow-wrap: anywhere; }
.chacts-only, .chacts-none { font-size: 0.75rem; color: #8b96a5; }
.chacts-old { color: var(--warning-color, #f59e0b); font-size: 0.85rem; }
.chacts-step { display: flex; flex-direction: column; gap: 4px; }
</style>
