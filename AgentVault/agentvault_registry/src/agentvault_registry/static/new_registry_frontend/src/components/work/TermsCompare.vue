<template>
  <!-- 91-CP: what whoever signs new terms reads: each part, before and after, for sum and date, and what the units do. -->
  <div class="tc" data-testid="terms-compare">
    <table>
      <thead><tr><th>{{ t('ways.table.part', 'Part') }}</th><th>{{ t('ways.table.before', 'Before') }}</th><th>{{ t('ways.table.after', 'After') }}</th></tr></thead>
      <tbody>
        <tr v-for="r in rows" :key="r.key" :class="{ 'tc-same': !r.differs }" data-testid="tc-row">
          <td>{{ r.title }}</td><td>{{ r.before }}</td><td>{{ r.after }}</td>
        </tr>
        <tr v-if="endDiffers" data-testid="tc-end"><td>{{ t('ways.form.end', 'End of the contract') }}</td><td>{{ day(deadline) }}</td><td>{{ day(terms.deadline) }}</td></tr>
      </tbody>
    </table>
    <p v-if="units" class="tc-units" data-testid="tc-units">{{ units }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { minusAmounts, sumAmounts } from '@/services/amounts'
import { dayOf, type ListTerms, type OpenPart, type Side } from '@/services/work/ways'

const props = defineProps<{ parts: OpenPart[]; terms: ListTerms; deadline?: string | null; currency: string; side: Side | null; payerName: string }>()
const { t, tp, locale } = useI18n()

const money = (amount: string) => `${sumAmounts([amount])} ${props.currency}`
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' }) : t('ways.form.none', 'no date'))
const line = (p: { amount: string; due_at?: string | null }) => `${money(p.amount)} · ${day(p.due_at)}`
const rows = computed(() => {
  const now = new Map(props.parts.map(p => [p.seq, p]))
  const next = props.terms.parts || []
  const kept = next.filter(n => n.seq != null && now.has(n.seq)).map(n => {
    const was = now.get(n.seq!)!
    const differs = was.title !== n.title || sumAmounts([was.amount]) !== sumAmounts([n.amount]) || dayOf(was.due_at) !== dayOf(n.due_at)
    return { key: `p${n.seq}`, title: was.title === n.title ? n.title : `${was.title} → ${n.title}`, before: line(was), after: line(n), differs }
  })
  const gone = props.parts.filter(p => !next.some(n => n.seq === p.seq))
    .map(p => ({ key: `p${p.seq}`, title: p.title, before: line(p), after: t('ways.table.removed', 'removed'), differs: true }))
  const added = next.filter(n => n.seq == null || !now.has(n.seq))
    .map((n, i) => ({ key: `n${i}`, title: n.title, before: t('ways.form.newPart', 'New part'), after: line(n), differs: true }))
  return [...kept, ...gone, ...added]
})
const endDiffers = computed(() => !!props.terms.deadline && dayOf(props.terms.deadline) !== dayOf(props.deadline))
const units = computed(() => {
  const before = sumAmounts(props.parts.map(p => p.amount))
  const after = sumAmounts((props.terms.parts || []).map(p => p.amount))
  const more = minusAmounts(after, before)
  if (more === '0') return ''
  const values = { amount: money(more ?? minusAmounts(before, after)!), name: props.payerName }
  if (more != null) {
    return props.side === 'payer' ? tp('ways.table.moreYours', '{amount} more are set aside from your wallet when you sign.', values)
      : tp('ways.table.more', '{amount} more are set aside from {name}’s wallet when you sign.', values)
  }
  return props.side === 'payer' ? tp('ways.table.backYours', '{amount} go back to you when you sign.', values)
    : tp('ways.table.back', '{amount} go back to {name} when you sign.', values)
})
</script>

<style scoped>
.tc table { width: 100%; border-collapse: collapse; font-size: .875rem; }
.tc th, .tc td { text-align: left; padding: 6px 8px 6px 0; border-top: 1px solid var(--color-border-default, #2a2f3e); vertical-align: top; }
.tc th { border-top: 0; font-weight: 500; font-size: .75rem; color: var(--color-text-secondary, #9aa0a6); }
.tc-same td { color: var(--color-text-secondary, #9aa0a6); }
.tc-units { margin: 8px 0 0; }
</style>
