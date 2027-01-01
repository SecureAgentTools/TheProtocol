<!--
  V0692 92-SP4: the sessions opened wide, in the room's place: "Day | Graph" (the choice stays on the device), the plan's
  bar, and the way back. The day, the table and the graph are read from the same hours and the same calls here, so their
  numbers agree. The design: the picture's pages 3 to 5.
-->
<template>
  <section class="sw" :class="{ 'sw--narrow': narrow }" data-testid="sw" :aria-labelledby="`${uid}-h`">
    <button v-if="narrow" type="button" class="sw-up" data-testid="sw-back" @click="emit('back')">
      <Icon name="mdi:chevron-left" aria-hidden="true" />{{ t('ourstate.sessions.title', 'Sessions') }}</button>
    <header class="sw-head">
      <div class="sw-title">
        <h2 :id="`${uid}-h`" ref="title" tabindex="-1">{{ t('ourstate.sessions.title', 'Sessions') }}</h2>
        <span v-if="waiting" class="sw-wait" data-testid="sw-waits">{{ waiting === 1 ? t('ourstate.sessions.waitsOne', '1 waits for you')
          : tp('ourstate.sessions.waitsMany', '{n} wait for you', { n: waiting }) }}</span>
      </div>
      <div class="sw-tabs" role="group" :aria-label="t('ourstate.sessions.showAs', 'Show as')">
        <button type="button" data-testid="sw-day" :aria-pressed="tab === 'day'" @click="pick('day')">{{ t('ourstate.sessions.day', 'Day') }}</button>
        <button type="button" data-testid="sw-graph" :aria-pressed="tab === 'graph'" @click="pick('graph')">{{ t('ourstate.sessions.graph', 'Graph') }}</button>
      </div>
      <p class="sw-sub">{{ tab === 'day'
        ? t('ourstate.sessions.daySub', 'The last 24 hours. An arrow is a call, from who called to who was called.')
        : t('ourstate.sessions.graphSub', 'Each session keeps its place. A thicker line: called more often. A bright line: just now.') }}</p>
      <button v-if="view.keeper === 'live' && bars.length" type="button" class="sw-plan" data-testid="sw-plan" :aria-expanded="bothShown ? 'true' : 'false'"
              :disabled="plans.length < 2" @click="both = !both">
        <span v-for="(b, i) in bars" :key="i" class="sw-bar" :class="{ full: b.full }" data-testid="sw-bar">
          <span class="sw-bar-l"><b>{{ b.pct }}</b><span>{{ b.of }}</span><span>{{ b.anew }}</span></span>
          <span class="sw-bar-t" aria-hidden="true"><i :style="{ width: `${b.width}%` }" /><u v-if="b.stop !== null" :style="{ left: `${b.stop}%` }" /></span>
          <span class="sw-bar-u">{{ b.under }}</span>
        </span>
      </button>
      <p v-else-if="view.keeper !== 'live'" class="sw-old" data-testid="sw-old">
        {{ tp('ourstate.sessions.lastReport', 'Last report {time}. What is shown is from then.', { time: atTime(view.lastMs, now) }) }}</p>
      <button v-if="!narrow" type="button" class="sw-back" data-testid="sw-back" @click="emit('back')">
        {{ t('ourstate.sessions.backRoom', 'Back to the room') }}</button>
    </header>

    <p v-if="!order.length" class="sw-none" data-testid="sw-none">{{ t('ourstate.sessions.none', 'No session has reported.') }}</p>
    <template v-else-if="tab === 'day'">
      <p v-if="notice" class="sw-notice" :class="{ bad: noticeBad }" :role="noticeBad ? 'alert' : 'status'">{{ notice }}</p>
      <SessionsDay :key="String(narrow)" :order="order" :view="view" :rows="rows" :roles="roles" :calls="calls" :names="names" :now="now" :end="end"
                   :measure="measure" :narrow="narrow" />
    </template>
    <SessionsGraph v-else :order="order" :view="view" :rows="rows" :roles="roles" :calls="calls" :usage-rows="table" :names="names" :now="now"
                   :narrow="narrow" :busy="busy" :notice="notice" :notice-bad="noticeBad" @act="(row, action) => emit('act', row, action)" />

    <SessionsUsage v-if="order.length && (tab === 'day' || narrow)" class="sw-use" :rows="table" :measure="measure" :weighable="weighable" :narrow="narrow"
                   :label="label" @update:measure="(m) => (chosen = m)" />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import SessionsDay from '@/components/ourstate/SessionsDay.vue'
import SessionsGraph from '@/components/ourstate/SessionsGraph.vue'
import SessionsUsage from '@/components/ourstate/SessionsUsage.vue'
import { useI18n } from '@/composables/useI18n'
import type { SessionAgent } from '@/services/api/agentSessions'
import { DAY_MS, callsOf, hasWeights, placeOrder, rolesById, usage, type Measure } from '@/services/chat/sessionsDay'
import { plansOf, type Action, type SessionRow, type SessionsView } from '@/services/chat/sessionsView'
import { atTime, planWords } from '@/services/chat/sessionsWords'

const props = withDefaults(defineProps<{
  agents: SessionAgent[]
  view: SessionsView
  names: Map<string, string>
  now: number
  narrow: boolean
  busy?: string | null
  notice?: string
  noticeBad?: boolean
}>(), { busy: null, notice: '', noticeBad: false })
const emit = defineEmits<{ (e: 'act', row: SessionRow, action: Action): void; (e: 'back'): void }>()
const { t, tp } = useI18n()
const words = { t, tp }
const uid = `sw-${Math.random().toString(36).slice(2, 8)}`

const TAB_KEY = 'tp.sessions.wide'
const PLACES_KEY = 'tp.sessions.places'
const read = (key: string): string | null => {
  try { return window.localStorage.getItem(key) } catch { return null }
}
const keep = (key: string, value: string) => {
  try { window.localStorage.setItem(key, value) } catch { /* a private window: the choice lasts as long as the page */ }
}

const tab = ref<'day' | 'graph'>(read(TAB_KEY) === 'graph' ? 'graph' : 'day')
function pick(to: 'day' | 'graph') {
  tab.value = to
  keep(TAB_KEY, to)
}

/* ── the same hours and calls for all three ── */
const roles = computed(() => rolesById(props.agents))
const rows = computed(() => new Map(props.view.rows.map((r) => [r.id, r])))
function savedPlaces(): string[] {
  try {
    const got = JSON.parse(read(PLACES_KEY) || '[]')
    return Array.isArray(got) ? got.filter((x): x is string => typeof x === 'string') : []
  } catch { return [] }
}
const order = computed(() => placeOrder([...roles.value.keys()].filter((id) => rows.value.has(id)), savedPlaces()))
watch(order, (ids) => { if (ids.length) keep(PLACES_KEY, JSON.stringify(ids)) }, { immediate: true })
const weighable = computed(() => hasWeights(roles.value.values()))
const chosen = ref<Measure | null>(null)
const measure = computed<Measure>(() => (weighable.value ? chosen.value ?? 'weighed' : 'tokens'))
const calls = computed(() => callsOf(order.value, roles.value, props.now - DAY_MS, props.now))
const table = computed(() => usage(order.value, roles.value, measure.value, calls.value))
const end = computed(() => (props.view.keeper === 'live' ? props.now : props.view.lastMs))
const label = (id: string) => {
  const row = rows.value.get(id)
  // the role only where the side names it too: an agent with more than one
  return { name: row?.agentName || id, role: row && row.title !== row.agentName ? row.role : '' }
}

/* ── the head ── */
const waiting = computed(() => (props.view.keeper === 'live' ? props.view.rows.filter((r) => r.state === 'waits').length : 0))
const both = ref(false)
const plans = computed(() => plansOf(props.agents, props.now))
const bothShown = computed(() => both.value && plans.value.length > 1)
const bars = computed(() => {
  const list = bothShown.value ? plans.value : props.view.plan ? [props.view.plan] : []
  return list.map((p) => ({ ...planWords(p, props.now, words), width: Math.min(100, p.percent), stop: p.stop, full: p.full }))
})

const title = ref<HTMLElement | null>(null)
onMounted(() => title.value?.focus({ preventScroll: true }))
</script>

<style scoped>
.sw { flex: 1; min-width: 0; min-height: 0; overflow-y: auto; box-sizing: border-box; padding: 18px 22px 28px; }
.sw--narrow { padding: 8px 16px 24px; }
.sw-up { display: inline-flex; align-items: center; gap: 4px; min-height: 44px; padding: 0; border: 0; background: none; color: #a9b3c1; font: inherit; font-size: .82rem; cursor: pointer; }
.sw-head { display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; grid-template-areas: 'title tabs plan back' 'sub tabs plan back'; column-gap: 18px; align-items: start; margin-bottom: 16px; }
.sw--narrow .sw-head { grid-template-columns: minmax(0, 1fr); grid-template-areas: 'title' 'tabs' 'sub' 'plan'; row-gap: 8px; }
.sw-title { grid-area: title; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.sw-title h2 { margin: 0; font-size: 1.25rem; }
.sw-title h2:focus { outline: none; }
.sw-wait { padding: 1px 9px; border: 1px solid var(--nc-warn, #ff9500); border-radius: 99px; color: var(--nc-warn, #ff9500); font-size: .72rem; letter-spacing: .06em; text-transform: uppercase; }
.sw-tabs { grid-area: tabs; display: flex; border: 1px solid var(--nc-border, #2a3140); border-radius: 7px; overflow: hidden; }
.sw-tabs button { min-height: 36px; padding: 0 14px; border: 0; background: none; color: #a9b3c1; font: inherit; font-size: .84rem; cursor: pointer; }
.sw-tabs button[aria-pressed='true'] { background: rgba(0, 210, 210, .14); color: var(--nc-primary, #00d2d2); }
.sw--narrow .sw-tabs button { flex: 1; min-height: 44px; }
.sw-sub { grid-area: sub; margin: 6px 0 0; max-width: 72ch; font-size: .82rem; color: #a9b3c1; }
.sw--narrow .sw-sub { margin: 0; }
.sw-plan, .sw-old { grid-area: plan; }
.sw-plan { display: grid; gap: 8px; width: 244px; padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.sw-plan:disabled { cursor: default; }
.sw--narrow .sw-plan { width: 100%; }
.sw-bar { display: grid; gap: 4px; }
.sw-bar-l { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; font-size: .74rem; color: #a9b3c1; }
.sw-bar-l b { font-size: 1.1rem; color: #e8ecf2; }
.sw-bar-t { position: relative; height: 6px; border-radius: 3px; background: rgba(128, 128, 128, .25); }
.sw-bar-t i { display: block; height: 100%; border-radius: 3px; background: var(--nc-primary, #00d2d2); }
.sw-bar-t u { position: absolute; top: -3px; width: 2px; height: 12px; margin-left: -1px; background: var(--nc-warn, #ff9500); }
.sw-bar.full .sw-bar-t i { background: var(--nc-warn, #ff9500); }
.sw-bar-u { font-size: .72rem; color: #9aa3b0; }
.sw-old { margin: 0; max-width: 244px; font-size: .78rem; color: var(--nc-warn, #ff9500); }
.sw-back { grid-area: back; min-height: 36px; padding: 0 14px; border: 1px solid var(--nc-border, #2a3140); border-radius: 7px; background: none; color: inherit; font: inherit; font-size: .84rem; cursor: pointer; }
.sw-notice { margin: 0 0 10px; font-size: .82rem; }
.sw-notice.bad { color: var(--nc-danger, #ff3366); }
.sw-none { color: #a9b3c1; }
.sw-use { margin-top: 22px; }
@media (max-width: 1180px) {
  .sw:not(.sw--narrow) .sw-head { grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'title back' 'sub sub' 'tabs plan'; row-gap: 10px; }
  .sw:not(.sw--narrow) .sw-tabs { justify-self: start; }
  .sw:not(.sw--narrow) .sw-back { justify-self: end; }
}
</style>
