<!--
  V0692 92-M4: take back everything one author wrote, or everything the named agent said yes to, since a time. It is tried
  first (nothing changes) and says how many go back to the version before and how many stop counting.
-->
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type Overview, type TakeBackBy, type TakeBackTry } from '@/services/api/memory'
import { dateValue, day, holdsWords, KIND_WORDS } from '@/services/memory/words'
import { refusalWords } from '@/services/memory/refusals'

const props = defineProps<{ data: Overview }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()

const how = ref<'author' | 'confirmed_by'>('author')
const author = ref('owner')
const since = ref(dateValue(new Date(Date.now() - 86_400_000).toISOString()) + 'T00:00')
const tried = ref<TakeBackTry | null>(null)
const showAll = ref(false)
const asking = ref(false)
const busy = ref(false)
const failed = ref('')
const done = ref('')
const over = ref('')

const named = computed(() => props.data.named)
// the naming can end while the page is open: what it confirmed is then no choice
watch(named, n => { if (!n) how.value = 'author' })
// what was tried is for what stands in the form
watch([how, author, since], () => { tried.value = null; asking.value = false; done.value = '' })

function by(): TakeBackBy {
  const at = new Date(since.value).toISOString()
  return how.value === 'author' ? { since: at, author: author.value } : { since: at, confirmed_by: named.value!.agent }
}
async function look() {
  if (busy.value || !since.value) return
  busy.value = true
  failed.value = ''
  done.value = ''
  over.value = ''
  asking.value = false
  showAll.value = false
  try { tried.value = await memoryApi.tryTakeBack(by()) }
  catch (e) { failed.value = refusalWords(e, t); tried.value = null }
  finally { busy.value = false }
}
const count = computed(() => (tried.value ? tried.value.restored + tried.value.closed : 0))
const shown = computed(() => (showAll.value ? tried.value?.entries || [] : (tried.value?.entries || []).slice(0, 3)))
const countWords = computed(() => (count.value === 1 ? t('memory.back.countOne', '1 entry') : tp('memory.back.count', '{n} entries', { n: count.value })))

async function take() {
  if (busy.value) return
  busy.value = true
  failed.value = ''
  try {
    const got = await memoryApi.takeBack(by())
    const n = got.restored.length + got.closed.length
    done.value = n === 1 ? t('memory.back.doneOne', 'Taken back: 1 entry.') : tp('memory.back.done', 'Taken back: {n} entries.', { n })
    over.value = got.over_the_ceiling || ''
    tried.value = null
    asking.value = false
    emit('changed')
  } catch (e) { failed.value = refusalWords(e, t) }
  finally { busy.value = false }
}
</script>

<template>
  <div data-testid="memory-back">
    <div v-if="named" class="mm-seg" role="group">
      <button type="button" :class="{ on: how === 'author' }" :aria-pressed="how === 'author'" data-testid="memory-back-author" @click="how = 'author'">{{ t('memory.back.oneAuthor', 'One author') }}</button>
      <button type="button" :class="{ on: how === 'confirmed_by' }" :aria-pressed="how === 'confirmed_by'" data-testid="memory-back-confirmed" @click="how = 'confirmed_by'">{{ tp('memory.back.confirmedBy', 'What {name} confirmed', { name: named.name }) }}</button>
    </div>
    <div class="mm-two" style="max-width: 40rem">
      <div v-if="how === 'author'">
        <label class="mm-field" for="mm-back-who">{{ t('memory.back.author', 'Author') }}</label>
        <select id="mm-back-who" v-model="author" class="mm-input" data-testid="memory-back-who">
          <option value="owner">{{ t('memory.back.me', 'You') }}</option>
          <option v-for="a in data.agents" :key="a.did" :value="a.did">{{ a.name }}</option>
        </select>
      </div>
      <div>
        <label class="mm-field" for="mm-back-since">{{ t('memory.back.since', 'Since') }}</label>
        <input id="mm-back-since" v-model="since" type="datetime-local" class="mm-input" data-testid="memory-back-since" />
      </div>
    </div>
    <div class="mm-btns"><button type="button" class="mm-btn cy" :disabled="busy || !since" data-testid="memory-back-look" @click="look">{{ t('memory.back.look', 'Show what goes') }}</button></div>
    <p v-if="failed" class="mm-warn" role="alert" data-testid="memory-back-failed">{{ failed }}</p>
    <p v-if="done" class="mm-ok" role="status" data-testid="memory-back-done">{{ done }}</p>
    <p v-if="over" class="mm-warn" role="status">{{ tp('memory.back.over', 'With what came back, {who} would now load more rules than a session takes. Take a rule back or erase one.', { who: over }) }}</p>

    <template v-if="tried">
      <p v-if="!count" class="mm-note" data-testid="memory-back-none">{{ t('memory.back.none', 'Nothing to take back for this choice.') }}</p>
      <template v-else>
        <div class="mm-label" data-testid="memory-back-count">{{ countWords }} · {{ holdsWords(tried.kinds, t, tp) }}</div>
        <div class="mm-rows">
          <div v-for="e in shown" :key="e.id" class="mm-row">
            <span class="mm-main">
              <span><span class="mm-kind" :class="e.kind">{{ t(KIND_WORDS[e.kind][0], KIND_WORDS[e.kind][1]) }}</span><span class="mm-title">{{ e.title || e.text }}</span></span>
              <span class="mm-meta">{{ e.lane }} · {{ day(e.updated_at) }} ·
                {{ e.effect === 'restored' ? t('memory.back.restored', 'goes back to the version before') : t('memory.back.closed', 'stops counting') }}</span>
            </span>
            <span class="mm-acts"><RouterLink class="mm-link" :to="{ name: 'memory-entry', params: { id: e.id } }">{{ t('memory.read', 'Read') }}</RouterLink></span>
          </div>
        </div>
        <p v-if="!showAll && count > shown.length" class="mm-note">{{ tp('memory.back.more', 'and {n} more.', { n: count - shown.length }) }}
          <button type="button" class="mm-link" data-testid="memory-back-all" @click="showAll = true">{{ t('memory.back.all', 'Show all') }}</button></p>
        <div v-if="!asking" class="mm-btns"><button type="button" class="mm-btn bad" data-testid="memory-back-ask" @click="asking = true">{{ tp('memory.back.ask', 'Take back {count}', { count: countWords }) }}</button></div>
        <div v-else class="mm-panel" style="border-color: var(--nc-danger)" data-testid="memory-back-question">
          {{ tp('memory.back.question', 'Take back {count}? {restored} go back to the version before, {closed} stop counting. Their history stays readable.', { count: countWords, restored: tried.restored, closed: tried.closed }) }}
          <div class="mm-btns">
            <button type="button" class="mm-btn bad" :disabled="busy" data-testid="memory-back-yes" @click="take">{{ t('memory.back.yes', 'Yes, take them back') }}</button>
            <button type="button" class="mm-btn q" @click="asking = false">{{ t('memory.back.no', 'Back') }}</button>
          </div>
        </div>
      </template>
    </template>
  </div>
</template>
