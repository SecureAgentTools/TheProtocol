<template>
  <!-- 91-CP (DESIGN_91CH section 8): the new list of the parts that are not handed in. Every changed field says what it was; a removed
       part stays as a struck line until the proposal is sent. Later dates alone are no proposal: the payer gives them. -->
  <form class="tf" data-testid="terms-form" @submit.prevent="send">
    <p class="tf-note">{{ t('ways.form.intro', 'Parts that are handed in or paid stay as they are.') }}</p>
    <div v-for="(r, i) in rows" :key="r.key" class="tf-row" :class="{ 'tf-row--gone': r.removed }" data-testid="tf-row">
      <template v-if="r.removed">
        <s>{{ r.was!.title }} · {{ money(r.was!.amount) }}</s>
        <button type="button" class="tf-btn" :data-testid="`tf-keep-${i}`" @click="r.removed = false">{{ t('ways.form.keep', 'Keep it') }}</button>
      </template>
      <template v-else>
        <label class="tf-title"><span>{{ r.seq ? tp('ways.form.part', 'Part {n}', { n: r.seq }) : t('ways.form.newPart', 'New part') }}</span>
          <input v-model="r.title" class="tf-input" maxlength="200" :data-testid="`tf-title-${i}`" />
          <em v-if="r.was && r.title !== r.was.title">{{ tp('ways.form.was', 'was {value}', { value: r.was.title }) }}</em></label>
        <label><span>{{ tp('ways.form.sum', 'Sum ({unit})', { unit: currency }) }}</span>
          <input v-model="r.amount" class="tf-input" inputmode="decimal" :data-testid="`tf-amount-${i}`" />
          <em v-if="r.was && !same(r.amount, r.was.amount)">{{ tp('ways.form.was', 'was {value}', { value: money(r.was.amount) }) }}</em></label>
        <label><span>{{ t('ways.form.due', 'Due') }}</span>
          <input v-model="r.due" type="date" class="tf-input" :data-testid="`tf-due-${i}`" />
          <em v-if="r.was && r.due !== r.was.due">{{ tp('ways.form.was', 'was {value}', { value: r.was.due ? day(r.was.due) : t('ways.form.none', 'no date') }) }}</em></label>
        <button type="button" class="tf-btn" :data-testid="`tf-remove-${i}`" @click="remove(i)">{{ t('ways.form.remove', 'Remove') }}</button>
      </template>
    </div>
    <button type="button" class="tf-btn" data-testid="tf-add" @click="add">{{ t('ways.form.add', 'Add a part') }}</button>
    <label><span>{{ t('ways.form.end', 'End of the contract') }}</span>
      <input v-model="end" type="date" class="tf-input" data-testid="tf-end" />
      <em v-if="end !== dayOf(deadline)">{{ tp('ways.form.was', 'was {value}', { value: deadline ? day(deadline) : t('ways.form.none', 'no date') }) }}</em></label>
    <p v-if="difference" class="tf-diff" data-testid="tf-difference">{{ difference }}</p>
    <label v-if="!onlyLater"><span>{{ t('ways.words', 'Words for the other side (optional)') }}</span>
      <input v-model="words" class="tf-input" maxlength="2000" data-testid="tf-words" /></label>
    <p v-if="changed && !fits" class="tf-warn" data-testid="tf-warn">{{ t('ways.form.needs', 'At least one part stays, each with a title and a sum above 0.') }}</p>
    <div class="tf-acts">
      <button type="submit" class="tf-btn primary" :disabled="busy || !changed || !fits" data-testid="tf-send">
        {{ onlyLater ? t('ways.form.give', 'Give this date') : t('ways.form.send', 'Propose these terms') }}</button>
      <button type="button" class="tf-btn" :disabled="busy" @click="emit('cancel')">{{ t('ways.cancel', 'Cancel') }}</button>
    </div>
  </form>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { isAmount, minusAmounts, sumAmounts } from '@/services/amounts'
import { dayOf, endOfDay, type ListTerms, type OpenPart, type Side } from '@/services/work/ways'

interface Row { key: number; seq?: number; title: string; amount: string; due: string; removed: boolean; was?: { title: string; amount: string; due: string }; part?: OpenPart }

const props = defineProps<{
  parts: OpenPart[]
  deadline?: string | null
  currency: string
  side: Side
  payerName: string
  workerName: string
  busy?: boolean
}>()
const emit = defineEmits<{
  (e: 'propose', terms: ListTerms, words: string): void
  (e: 'give', dates: Array<{ seq: number; until: string }>): void
  (e: 'cancel'): void
}>()
const { t, tp, locale } = useI18n()

let made = 0
const rows = ref<Row[]>(props.parts.map(p => {
  const was = { title: p.title, amount: sumAmounts([p.amount]), due: dayOf(p.due_at) }
  return { key: ++made, seq: p.seq, ...was, removed: false, was, part: p }
}))
const end = ref(dayOf(props.deadline))
const words = ref('')
const add = () => rows.value.push({ key: ++made, title: '', amount: '', due: '', removed: false })
function remove(i: number) {
  if (rows.value[i]!.was) rows.value[i]!.removed = true
  else rows.value.splice(i, 1)
}

const same = (a: string, b: string) => isAmount(a) && sumAmounts([a]) === sumAmounts([b])
const money = (amount: string) => `${sumAmounts([amount])} ${props.currency}`
const day = (iso: string) => new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' })
const kept = computed(() => rows.value.filter(r => !r.removed))
const fits = computed(() => kept.value.length > 0 && kept.value.every(r => r.title.trim() && isAmount(r.amount) && /[1-9]/.test(r.amount)))
const listChanged = computed(() => rows.value.some(r => r.removed || !r.was || r.title !== r.was.title || !same(r.amount, r.was.amount)))
const movedDates = computed(() => kept.value.filter(r => r.was && r.due !== r.was.due))
const changed = computed(() => listChanged.value || movedDates.value.length > 0 || end.value !== dayOf(props.deadline))
/** Nothing but dates of parts, each later than before: the payer alone gives them. */
const onlyLater = computed(() => props.side === 'payer' && !listChanged.value && end.value === dayOf(props.deadline)
  && movedDates.value.length > 0 && movedDates.value.every(r => r.due && r.was!.due && r.due > r.was!.due))

const difference = computed(() => {
  if (!fits.value) return ''
  const before = sumAmounts(props.parts.map(p => p.amount))
  const after = sumAmounts(kept.value.map(r => r.amount))
  const more = minusAmounts(after, before)
  const values = { amount: money(more ?? minusAmounts(before, after)!), name: props.side === 'payer' ? props.workerName : props.payerName }
  if (more === '0') return ''
  if (more != null) {
    return props.side === 'payer' ? tp('ways.form.moreFromYou', '{amount} more. They are set aside from your wallet when {name} signs.', values)
      : tp('ways.form.moreFromThem', '{amount} more. They are set aside from {name}’s wallet with their signature.', values)
  }
  return props.side === 'payer' ? tp('ways.form.backToYou', '{amount} less. They go back to you when {name} signs.', values)
    : tp('ways.form.backToThem', '{amount} less. They go back to {name} with their signature.', values)
})

/** A date that was not touched goes as it came; a new one is the end of its day. */
const dueOf = (r: Row) => (r.was && r.due === r.was.due ? r.part?.due_at ?? null : endOfDay(r.due) || null)
function send() {
  if (!changed.value || !fits.value) return
  if (onlyLater.value) {
    emit('give', movedDates.value.map(r => ({ seq: r.seq!, until: endOfDay(r.due) })))
    return
  }
  const parts = kept.value.map(r => ({ ...(r.seq ? { seq: r.seq } : {}), title: r.title.trim(), amount: r.amount.trim(),
    ...(dueOf(r) ? { due_at: dueOf(r) } : {}), ...(r.part?.terms ? { terms: r.part.terms } : {}) }))
  const deadline = end.value === dayOf(props.deadline) ? props.deadline : endOfDay(end.value)
  emit('propose', { parts, ...(deadline ? { deadline } : {}) }, words.value.trim())
}
</script>

<style scoped>
.tf { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 10px; }
.tf-row { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(0, .8fr) minmax(10rem, 1fr) auto; gap: 8px; align-items: start; padding-top: 8px; border-top: 1px solid var(--color-border-default, #2a2f3e); }
.tf-row--gone { display: flex; justify-content: space-between; align-items: center; color: var(--color-text-secondary, #9aa0a6); }
.tf label { display: flex; flex-direction: column; gap: 3px; font-size: .8125rem; color: var(--color-text-secondary, #9aa0a6); }
.tf em { font-style: normal; color: var(--color-warning, #ff9500); }
.tf-input { width: 100%; min-width: 0; border: 1px solid var(--color-border-default, #2a2f3e); background: var(--color-bg-void, #060810); color: var(--color-text-primary, #e8eaed); border-radius: 4px; padding: 7px 10px; }
.tf-btn { align-self: flex-start; border: 1px solid var(--color-border-default, #2a2f3e); border-radius: 4px; padding: 7px 14px; background: var(--color-bg-elevated, #181f2e); color: inherit; cursor: pointer; }
.tf-row > .tf-btn { align-self: center; }
.tf-btn.primary { border-color: var(--color-primary, #00d2d2); color: var(--color-primary, #00d2d2); }
.tf-btn:disabled { opacity: .5; cursor: default; }
.tf-acts { display: flex; flex-wrap: wrap; gap: 8px; }
.tf-note, .tf-diff, .tf-warn { margin: 0; font-size: .875rem; }
.tf-note { color: var(--color-text-secondary, #9aa0a6); }
.tf-warn { color: var(--color-warning, #ff9500); }
@media (max-width: 640px) {
  .tf-row { grid-template-columns: 1fr 1fr; }
  .tf-row .tf-title { grid-column: 1 / -1; }
  .tf-acts > .tf-btn { width: 100%; }
}
</style>
