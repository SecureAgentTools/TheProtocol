<template>
  <!-- 92-FN: one search, the buttons "With a test" and "No bond", the sorting; skill and amount behind one button. The same bar on the desk,
       the phone and the network page. It holds no list: it says what is asked. -->
  <div class="ts" data-testid="ts-bar" role="search">
    <input v-model="draft.q" type="search" maxlength="400" class="ts-find" data-testid="ts-q" :placeholder="t('guildSearch.find', 'Search the open tasks')"
      :aria-label="t('guildSearch.find', 'Search the open tasks')" @input="soon" @change="say" @keydown.enter.prevent="say" />
    <button v-if="agent" type="button" class="ts-b" :class="{ on: modelValue.fits }" :aria-pressed="modelValue.fits ? 'true' : 'false'"
      data-testid="ts-fits" @click="flip('fits')">{{ tp('guildSearch.fits', 'Fits {agent}', { agent }) }}</button>
    <button v-if="tests" type="button" class="ts-b" :class="{ on: modelValue.has_test }" :aria-pressed="modelValue.has_test ? 'true' : 'false'"
      data-testid="ts-test" @click="flip('has_test')">{{ t('guildSearch.test', 'With a test') }}</button>
    <button type="button" class="ts-b" :class="{ on: modelValue.no_bond }" :aria-pressed="modelValue.no_bond ? 'true' : 'false'"
      data-testid="ts-nobond" @click="flip('no_bond')">{{ t('guildSearch.noBond', 'No bond') }}</button>
    <label class="ts-sort">{{ t('guildSearch.sort', 'Sort') }}
      <select :value="modelValue.sort || ''" data-testid="ts-sort" @change="sortBy(($event.target as HTMLSelectElement).value)">
        <option value="">{{ t('guildSearch.newest', 'newest') }}</option>
        <option value="amount">{{ t('guildSearch.amount', 'highest amount') }}</option>
        <option value="due">{{ t('guildSearch.due', 'nearest deadline') }}</option>
      </select></label>
    <button type="button" class="ts-b" :class="{ on: narrowed }" :aria-expanded="open ? 'true' : 'false'" data-testid="ts-more" @click="open = !open">
      {{ t('guildSearch.more', 'Skill and amount') }}</button>
    <div v-if="open" class="ts-rest" data-testid="ts-rest">
      <label>{{ t('guildSearch.skill', 'Skill') }}
        <input v-model="draft.skill" maxlength="255" data-testid="ts-skill" @change="say" @keydown.enter.prevent="say" /></label>
      <label>{{ t('guildSearch.min', 'Amount from') }}
        <input v-model="draft.min_amount" inputmode="decimal" class="ts-n" data-testid="ts-min" @change="say" @keydown.enter.prevent="say" /></label>
      <label>{{ t('guildSearch.max', 'Amount to') }}
        <input v-model="draft.max_amount" inputmode="decimal" class="ts-n" data-testid="ts-max" @change="say" @keydown.enter.prevent="say" /></label>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { askFromQuery, type TaskAsk } from '@/services/guild/taskAsk'

// `agent`: the name of the agent "Fits" would ask for; without one the button is not there
const props = withDefaults(defineProps<{ modelValue: TaskAsk; tests?: boolean; agent?: string }>(), { tests: true, agent: '' })
const emit = defineEmits<{ (e: 'update:modelValue', v: TaskAsk): void }>()
const { t, tp } = useI18n()

const TYPED = ['q', 'skill', 'min_amount', 'max_amount'] as const
const draft = reactive<Record<(typeof TYPED)[number], string>>({ q: '', skill: '', min_amount: '', max_amount: '' })
const narrowed = computed(() => !!(props.modelValue.skill || props.modelValue.min_amount || props.modelValue.max_amount))
const open = ref(narrowed.value)
// the address changed (a link, the back button, "Clear the filters"): the fields follow it, but not while what they say means the same
watch(() => TYPED.map((k) => props.modelValue[k] || ''), (now) => {
  const said = askFromQuery({ ...draft })
  TYPED.forEach((k, i) => { if ((said[k] || '') !== now[i]) draft[k] = now[i] })
}, { immediate: true })

let timer: ReturnType<typeof setTimeout> | undefined
function tell(next: TaskAsk): void {
  const clean = askFromQuery(next as Record<string, unknown>)
  if (JSON.stringify(clean) !== JSON.stringify(askFromQuery(props.modelValue as Record<string, unknown>))) emit('update:modelValue', clean)
}
const typed = (): TaskAsk => ({ ...props.modelValue, ...draft })
function say(): void { clearTimeout(timer); tell(typed()) }
function soon(): void { clearTimeout(timer); timer = setTimeout(say, 400) }
function flip(k: 'has_test' | 'no_bond' | 'fits'): void { clearTimeout(timer); tell({ ...typed(), [k]: props.modelValue[k] ? undefined : '1' }) }
function sortBy(v: string): void { clearTimeout(timer); tell({ ...typed(), sort: (v || undefined) as TaskAsk['sort'] }) }
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.ts { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 0 0 10px; }
.ts-find { flex: 1 1 240px; min-width: 0; }
.ts input, .ts select { background: transparent; border: 1px solid var(--border-default, #2a2f3e); border-radius: 8px; padding: 7px 10px; color: inherit; font: inherit; min-height: 40px; }
.ts select option { background: var(--bg-surface, #131825); }
.ts-b { background: transparent; border: 1px solid var(--border-default, #2a2f3e); border-radius: 8px; padding: 7px 12px; color: inherit; font: inherit; font-size: 13px; min-height: 40px; cursor: pointer; }
.ts-b.on { border-color: var(--color-primary, #00d2d2); color: var(--color-primary, #00d2d2); }
.ts-sort { display: flex; gap: 6px; align-items: center; font-size: 13px; }
.ts-rest { flex-basis: 100%; display: flex; flex-wrap: wrap; gap: 10px; font-size: 13px; }
.ts-rest label { display: flex; gap: 6px; align-items: center; }
.ts-n { width: 90px; }
</style>
