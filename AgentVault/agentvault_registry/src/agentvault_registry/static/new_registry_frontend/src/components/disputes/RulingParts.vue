<template>
  <!-- 91-CP (DESIGN_91CH section 14.4): the preview per part: where each stands, where its units go and what it becomes. -->
  <div class="rp" data-testid="ruling-parts">
    <fieldset v-if="money.goes_on !== null && money.goes_on !== undefined" class="rp-choice">
      <label><input type="radio" :checked="goesOn" data-testid="rp-goes-on" @change="emit('update:goesOn', true)" /> {{ t('ways.ruling.goesOn', 'The contract goes on') }}</label>
      <label><input type="radio" :checked="!goesOn" data-testid="rp-ends" @change="emit('update:goesOn', false)" /> {{ t('ways.ruling.endsHere', 'The contract ends here') }}</label>
    </fieldset>
    <table>
      <thead><tr><th>{{ t('ways.table.part', 'Part') }}</th><th>{{ t('ways.ruling.now', 'Now') }}</th><th>{{ t('ways.ruling.unitsGo', 'Units go') }}</th><th>{{ t('ways.ruling.then', 'Then') }}</th></tr></thead>
      <tbody>
        <tr v-for="p in money.parts" :key="p.seq" data-testid="rp-part">
          <td>{{ p.seq }} · {{ p.title }} · {{ p.amount }}</td><td>{{ state(p.state) }}</td><td>{{ goes(p.goes) }}</td><td>{{ becomes(p.becomes) }}</td>
        </tr>
      </tbody>
    </table>
    <p v-for="d in money.dates || []" :key="d.seq" data-testid="rp-date">{{ tp('ways.ruling.date', 'Part {n} is due {from}, then {to}.', { n: d.seq, from: day(d.from), to: day(d.to) }) }}</p>
    <p v-if="money.deadline && money.deadline.to && money.deadline.to !== money.deadline.from" data-testid="rp-deadline">{{ tp('ways.ruling.deadline', 'The contract ends {from}, then {to}.', { from: day(money.deadline.from), to: day(money.deadline.to) }) }}</p>
    <label v-if="money.needs_until || until" class="rp-until"><span>{{ t('ways.newDate', 'The old date has passed. New date') }}</span>
      <input type="date" :value="until" data-testid="rp-until" @change="emit('update:until', ($event.target as HTMLInputElement).value)" /></label>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'

defineProps<{ money: any; goesOn: boolean; until: string }>()
const emit = defineEmits<{ (e: 'update:goesOn', v: boolean): void; (e: 'update:until', v: string): void }>()
const { t, tp, locale } = useI18n()

const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' }) : t('ways.form.none', 'no date'))
const state = (s: string) => ({ rejected: t('ways.ruling.rejected', 'rejected'), handed_in: t('ways.ruling.handedIn', 'handed in'),
  never_begun: t('ways.ruling.neverBegun', 'never begun') }[s] || s)
const goes = (g: string) => ({ worker: t('ways.ruling.toWorker', 'to the worker'), payer: t('ways.ruling.toPayer', 'back to the payer'), stays: t('ways.ruling.stays', 'stay held') }[g] || g)
const becomes = (b: string) => ({ paid: t('ways.ruling.paid', 'paid'), back: t('ways.ruling.back', 'returned'), in_work: t('ways.ruling.inWork', 'in work'),
  handed_in: t('ways.ruling.handedIn', 'handed in') }[b] || b)
</script>

<style scoped>
.rp table { width: 100%; border-collapse: collapse; font-size: .875rem; }
.rp th, .rp td { text-align: left; padding: 5px 8px 5px 0; border-top: 1px solid rgba(255, 255, 255, .12); vertical-align: top; }
.rp th { border-top: 0; font-weight: 500; opacity: .7; }
.rp-choice { border: 0; padding: 0; margin: 0 0 8px; display: flex; flex-wrap: wrap; gap: 14px; }
.rp-until { display: flex; flex-direction: column; gap: 4px; margin-top: 6px; }
.rp p { margin: 6px 0 0; }
</style>
