<template>
  <!-- V0689 89-CP: one contract in the list. The whole row is one control; its words are services/contracts/next.ts's rowOf. -->
  <button type="button" class="cr" :class="{ on: selected }" :aria-current="selected ? 'true' : undefined" data-testid="contract-row" data-tour="wd-row"
          :data-contract="contract.id" :data-state="row.state" @click="emit('select', contract.id)">
    <span class="cr-shape" :class="'cr-shape--' + row.shape" aria-hidden="true"></span>
    <span class="cr-main">
      <span class="cr-title">{{ contract.title }}</span>
      <span class="cr-sub">
        <span>{{ say(tp, row.word) }}</span>
        <span v-if="row.party"> · {{ row.party }}<span v-if="row.network"> ({{ row.network }})</span></span>
        <span v-if="row.role"> · {{ say(tp, row.role) }}</span>
        <span v-if="row.extra"> · {{ say(tp, row.extra) }}</span>
      </span>
      <span v-if="bar.length" class="cr-bar" aria-hidden="true">
        <span v-for="piece in bar" :key="piece.seq" class="cr-piece" :class="'cr-piece--' + piece.kind" :style="{ flex: piece.flex }"></span>
      </span>
    </span>
    <span class="cr-money">
      <span class="cr-sum">{{ contractFormats.sum(contract.total_amount, contract.currency) }}</span>
      <span v-if="row.under" class="cr-under">{{ say(tp, row.under) }}</span>
    </span>
    <span class="cr-date" :class="{ late: row.date.late }">
      <span v-if="row.date.lead" class="cr-lead">{{ say(tp, row.date.lead) }}</span>
      <span>{{ row.date.value }}</span>
    </span>
  </button>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { barOf, type ContractLike, type Row } from '@/services/contracts/next'
import { contractFormats } from '@/services/contracts/formats'
import { say } from '@/services/contracts/say'

const props = defineProps<{ contract: ContractLike; row: Row; selected?: boolean }>()
const emit = defineEmits<{ (e: 'select', id: string): void }>()
const { tp } = useI18n()
const bar = computed(() => barOf(props.contract))
</script>

<style scoped>
.cr { display: grid; grid-template-columns: 14px minmax(0, 1fr) max-content 7.5em; gap: 4px 12px; align-items: start; width: 100%; text-align: left; background: transparent; color: inherit; font: inherit; border: 0; border-bottom: 1px solid var(--border-color, rgba(128,128,128,.2)); padding: 10px 6px; cursor: pointer; }
.cr:hover { background: rgba(128,128,128,.08); }
.cr.on { background: rgba(128,128,128,.12); box-shadow: inset 3px 0 0 var(--nc-primary, #00d2d2); }
.cr-main, .cr-money, .cr-date { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.cr-money, .cr-date { font-family: 'IBM Plex Mono', ui-monospace, monospace; align-items: flex-end; text-align: right; font-variant-numeric: tabular-nums; }
.cr-title { font-weight: 600; overflow-wrap: anywhere; }
.cr-sub, .cr-under, .cr-lead { font-size: .85em; color: var(--nc-text-muted, inherit); overflow-wrap: anywhere; }
.cr-sum { white-space: nowrap; }
.cr-date.late, .cr-date.late .cr-lead { color: var(--nc-warning, #d98a2b); }
.cr-bar { display: flex; gap: 2px; height: 5px; max-width: 220px; }
.cr-piece { border: 1px solid var(--nc-text-muted, rgba(128,128,128,.7)); border-radius: 1px; }
.cr-piece--paid { background: var(--nc-primary, #00d2d2); border-color: var(--nc-primary, #00d2d2); }
.cr-piece--handed { background: repeating-linear-gradient(135deg, var(--nc-primary, #00d2d2) 0 2px, transparent 2px 4px); border-color: var(--nc-primary, #00d2d2); }
.cr-piece--dispute { border-color: var(--nc-danger, #e08080); background: var(--nc-danger, #e08080); }
.cr-piece--back { border-style: dashed; }
.cr-shape { width: 10px; height: 10px; margin-top: 5px; border: 1.5px solid var(--nc-text-muted, rgba(128,128,128,.8)); }
.cr-shape--diamond { transform: rotate(45deg) scale(.85); }
.cr-shape--half { border-radius: 50%; background: linear-gradient(90deg, var(--nc-text-muted, gray) 50%, transparent 50%); }
.cr-shape--three_quarters { border-radius: 50%; background: conic-gradient(var(--nc-text-muted, gray) 0 75%, transparent 75% 100%); }
.cr-shape--full { border-radius: 50%; background: var(--nc-text-muted, gray); }
.cr-shape--triangle { border: 0; background: var(--nc-danger, #e08080); clip-path: polygon(50% 0, 100% 100%, 0 100%); }
.cr-shape--square { background: var(--nc-text-muted, gray); }
.cr-shape--dashed { border-style: dashed; }
/* the desk's own width decides, not the window's */
@container contracts (max-width: 559px) {
  .cr { grid-template-columns: 14px minmax(0, 1fr) max-content; min-height: 56px; }
  .cr-date { grid-column: 2 / -1; flex-direction: row; justify-content: flex-start; gap: 6px; text-align: left; }
}
</style>
