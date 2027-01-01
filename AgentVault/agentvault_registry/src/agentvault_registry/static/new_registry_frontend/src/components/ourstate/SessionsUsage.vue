<!--
  V0692 92-SP4: what each session used in 24 hours, the largest on top, every bar as long as its part of the largest.
  Weighed first where every hour was weighed, tokens one press away; without weights only tokens and no switch. A share,
  never an amount of money. The design: the picture's pages 3 and 5.
-->
<template>
  <div class="su" :class="{ 'su--narrow': narrow }" data-testid="su">
    <div class="su-h">
      <h3>{{ heading }}</h3>
      <div v-if="weighable" class="su-sw" role="group" :aria-label="t('ourstate.sessions.showAs', 'Show as')">
        <button type="button" :aria-pressed="measure === 'weighed'" data-testid="su-weighed" @click="emit('update:measure', 'weighed')">
          {{ t('ourstate.sessions.weighs', 'What it weighs') }}</button>
        <button type="button" :aria-pressed="measure === 'tokens'" data-testid="su-tokens" @click="emit('update:measure', 'tokens')">
          {{ t('ourstate.sessions.tokens', 'Tokens') }}</button>
      </div>
    </div>
    <p class="su-leg" aria-hidden="true"><span v-for="(p, i) in parts" :key="p"><i :class="`p${i}`" />{{ p }}</span></p>

    <table v-if="!narrow" class="su-t">
      <thead>
        <tr>
          <th scope="col">{{ t('ourstate.sessions.session', 'Session') }}</th>
          <th scope="col" class="su-barcol" aria-hidden="true" />
          <template v-if="measure === 'tokens'">
            <th v-for="p in parts" :key="p" scope="col" class="n">{{ p }}</th>
            <th scope="col" class="n">{{ t('ourstate.sessions.together', 'Together') }}</th>
          </template>
          <th v-else scope="col" class="n">{{ ofAll }}</th>
          <th scope="col" class="n">{{ t('ourstate.sessions.byHelpers', 'Of it by helpers') }}</th>
          <th scope="col" class="n">{{ t('ourstate.sessions.calledCol', 'Called') }}</th>
          <th scope="col" class="n">{{ t('ourstate.sessions.helpersCol', 'Helpers') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in rows" :key="r.id" :data-testid="`su-row-${r.id}`">
          <th scope="row"><b>{{ label(r.id).name }}</b> <span>{{ label(r.id).role }}</span></th>
          <td class="su-barcol">
            <span class="su-bar" role="img" :aria-label="barWords(r)"><i v-for="(v, i) in r.parts" :key="i" :class="`p${i}`" :style="{ width: width(v) }" /></span>
          </td>
          <template v-if="measure === 'tokens'">
            <td v-for="(v, i) in r.parts" :key="i" class="n">{{ fmtCompact(v) }}</td>
            <td class="n" data-testid="su-total">{{ fmtCompact(r.total) }}</td>
          </template>
          <td v-else class="n" data-testid="su-share">{{ pct(r.share) }}</td>
          <td class="n" data-testid="su-helpers-share">{{ r.helpersShare === null ? '0' : pct(r.helpersShare) }}</td>
          <td class="n" data-testid="su-called">{{ r.called }}</td>
          <td class="n">{{ r.helpers }}</td>
        </tr>
      </tbody>
    </table>

    <ul v-else class="su-l">
      <li v-for="r in rows" :key="r.id" :data-testid="`su-row-${r.id}`">
        <span class="su-line"><span><b>{{ label(r.id).name }}</b> <span class="su-role">{{ label(r.id).role }}</span></span>
          <span data-testid="su-share">{{ measure === 'tokens' ? fmtCompact(r.total) : pct(r.share) }}</span></span>
        <span class="su-bar" role="img" :aria-label="barWords(r)"><i v-for="(v, i) in r.parts" :key="i" :class="`p${i}`" :style="{ width: width(v) }" /></span>
        <span v-if="r.helpersShare" class="su-sub">{{ tp('ourstate.sessions.helpersLine', '{p} % of it by helpers', { p: Math.round(r.helpersShare * 100) }) }}</span>
      </li>
    </ul>

    <p class="su-foot">{{ t('ourstate.sessions.countedBy', 'Counted by the program that runs the sessions. No session was asked.') }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { fmtCompact } from '@/services/cockpit/num'
import type { Measure, Usage } from '@/services/chat/sessionsDay'

const props = defineProps<{
  rows: Usage[]
  measure: Measure
  weighable: boolean
  narrow: boolean
  /** the row's name and role, as the side shows them */
  label: (id: string) => { name: string; role: string }
}>()
const emit = defineEmits<{ (e: 'update:measure', m: Measure): void }>()
const { t, tp } = useI18n()

const parts = computed(() => [t('ourstate.sessions.partNew', 'new'), t('ourstate.sessions.partWritten', 'written'),
  t('ourstate.sessions.partRead', 'read again'), t('ourstate.sessions.partAnswers', 'answers')])
const sum = computed(() => props.rows.reduce((a, r) => a + r.total, 0))
const max = computed(() => Math.max(1, ...props.rows.map((r) => r.total)))
const heading = computed(() => (props.measure === 'tokens'
  ? tp('ourstate.sessions.usedTokens', 'Used in 24 hours · {n} tokens', { n: fmtCompact(sum.value) })
  : t('ourstate.sessions.used', 'Used in 24 hours')))
const ofAll = computed(() => (props.rows.length > 1 ? tp('ourstate.sessions.ofAll', 'Of all {n}', { n: props.rows.length })
  : t('ourstate.sessions.ofAllOne', 'Share')))
const width = (v: number) => `${(100 * v) / max.value}%`
const pct = (v: number) => `${Math.round(v * 100)} %`
function barWords(r: Usage): string {
  const all = r.total || 1
  return `${props.label(r.id).name}: ${r.parts.map((v, i) => `${parts.value[i]} ${pct(v / all)}`).join(', ')}`
}
</script>

<style scoped>
.su-h { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.su-h h3 { margin: 0; font-size: .74rem; font-weight: 400; letter-spacing: .12em; text-transform: uppercase; color: #9aa3b0; }
.su-sw { display: flex; border: 1px solid var(--nc-border, #2a3140); border-radius: 7px; overflow: hidden; }
.su-sw button { min-height: 36px; padding: 0 12px; border: 0; background: none; color: #a9b3c1; font: inherit; font-size: .8rem; cursor: pointer; }
.su-sw button[aria-pressed='true'] { background: rgba(0, 210, 210, .14); color: var(--nc-primary, #00d2d2); }
.su--narrow .su-sw { width: 100%; }
.su--narrow .su-sw button { flex: 1; min-height: 44px; }
.su-leg { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 8px 0; font-size: .74rem; color: #a9b3c1; }
.su-leg i { display: inline-block; width: 9px; height: 9px; margin-right: 5px; border-radius: 2px; }
.p0 { background: #e8ecf2; }
.p1 { background: #c4a7ff; }
.p2 { background: #2f5f6c; }
.p3 { background: var(--nc-primary, #00d2d2); }
.su-t { width: 100%; border-collapse: collapse; font-size: .82rem; }
.su-t th, .su-t td { padding: 8px 8px; border-bottom: 1px solid var(--nc-border, #222938); text-align: left; }
.su-t thead th { font-size: .68rem; font-weight: 400; letter-spacing: .08em; text-transform: uppercase; color: #9aa3b0; }
.su-t tbody th { font-weight: 400; white-space: nowrap; }
.su-t tbody th span { color: #9aa3b0; }
.su-t .n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.su-barcol { width: 40%; min-width: 120px; }
.su-bar { display: flex; height: 8px; border-radius: 4px; overflow: hidden; background: rgba(148, 163, 184, .14); }
.su-bar i { height: 100%; }
.su-l { margin: 0; padding: 0; list-style: none; }
.su-l li { display: grid; gap: 6px; padding: 12px 0; border-bottom: 1px solid var(--nc-border, #222938); }
.su-line { display: flex; justify-content: space-between; gap: 10px; }
.su-line b { font-weight: 400; overflow-wrap: anywhere; }
.su-role { color: #9aa3b0; }
.su-sub { font-size: .76rem; color: #9aa3b0; }
.su-foot { margin: 10px 0 0; font-size: .76rem; color: #9aa3b0; }
</style>
