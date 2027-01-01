<!--
  V0692 92-M4: one lane: what stands in it or waits, by kind and by a word, with the owner's own hand (add, take a mark off,
  take back, delete the lane). What the owner writes here, signed in, binds at once.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import QuoteLine from '@/components/memory/QuoteLine.vue'
import { useI18n } from '@/composables/useI18n'
import { KINDS, memoryApi, type LaneView, type MemoryEntry, type MemoryKind } from '@/services/api/memory'
import { chipsOf, dayTime, KIND_WORDS, metaWords, ownTitle } from '@/services/memory/words'
import { codeOf, refusalWords } from '@/services/memory/refusals'
import '@/components/memory/memory.css'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const id = computed(() => String(route.params.id || ''))

const view = ref<LaneView | null>(null)
const failed = ref('')
const notice = ref('')
const kind = ref<'all' | MemoryKind>('all')
const find = ref('')
const busy = ref(false)
const taking = ref<MemoryEntry | null>(null)
const deleting = ref(false)

const WRITABLE: MemoryKind[] = ['rule', 'decision', 'lesson']
const adding = ref(false)
const newKind = ref<MemoryKind>('rule')
const newText = ref('')

async function load() {
  try { view.value = await memoryApi.lane(id.value) }
  catch (e) { view.value = null; failed.value = refusalWords(e, t) }
}
onMounted(load)
watch(id, () => { view.value = null; failed.value = ''; notice.value = ''; kind.value = 'all'; find.value = ''; adding.value = false; load() })

const entries = computed(() => view.value?.entries || [])
const counts = computed(() => Object.fromEntries(KINDS.map(k => [k, entries.value.filter(e => e.kind === k).length])) as Record<MemoryKind, number>)
const shown = computed(() => {
  const word = find.value.trim().toLocaleLowerCase()
  return entries.value.filter(e => (kind.value === 'all' || e.kind === kind.value) &&
    (!word || `${e.title || ''}\n${e.text || ''}`.toLocaleLowerCase().includes(word)))
})
const days = computed(() => view.value?.lane.rules.check_after_days)

/** One act of the owner: what it refused is said, and the lane is read again either way. */
async function act(run: () => Promise<unknown>, done = ''): Promise<boolean> {
  if (busy.value) return false
  busy.value = true
  failed.value = ''
  notice.value = ''
  try { await run(); notice.value = done; await load(); return true }
  catch (e) {
    failed.value = refusalWords(e, t)
    if (codeOf(e) === 'changed_since') await load()
    return false
  } finally { busy.value = false }
}
async function add() {
  const text = newText.value.trim()
  if (!text) return
  if (await act(() => memoryApi.write({ kind: newKind.value, text, lane: id.value }), t('memory.lane.added', 'Added. It holds at once.'))) {
    newText.value = ''
    adding.value = false
  }
}
async function takeBack() {
  const e = taking.value
  if (!e) return
  await act(() => memoryApi.takeBackOne(e.id, e.version), t('memory.entry.takenBack', 'Taken back.'))
  taking.value = null
}
async function drop() {
  if (busy.value) return
  busy.value = true
  failed.value = ''
  try { await memoryApi.deleteLane(id.value); deleting.value = false; await router.push({ name: 'memory' }) }
  catch (e) { failed.value = refusalWords(e, t); deleting.value = false }
  finally { busy.value = false }
}
</script>

<template>
  <div class="mm" data-testid="memory-lane-page">
    <RouterLink class="mm-back" :to="{ name: 'memory' }">‹ {{ t('memory.title', 'Memory') }}</RouterLink>
    <p v-if="failed" class="mm-warn" role="alert" data-testid="memory-lane-failed">{{ failed }}
      <button type="button" class="mm-link" @click="failed = ''; load()">{{ t('memory.again', 'Read again') }}</button></p>
    <p v-if="!view && !failed" class="mm-note" data-testid="memory-lane-loading">{{ t('memory.reading', 'Reading…') }}</p>

    <template v-if="view">
      <h1 class="mm-h">{{ view.lane.name }} <span class="mm-chip">{{ view.lane.agent ? t('memory.lanes.own', 'own') : t('memory.lanes.shared', 'shared') }}</span></h1>
      <p v-if="days" class="mm-lead">{{ tp('memory.lane.check', 'A state asks to be checked after {n} days.', { n: days }) }}</p>
      <p v-if="view.looked" class="mm-note" data-testid="memory-lane-looked">{{ tp('memory.lane.looked', 'The administrator "{who}" read this lane on {when}.', { who: view.looked.by, when: dayTime(view.looked.at) }) }}</p>
      <p v-if="notice" class="mm-ok" role="status" data-testid="memory-lane-notice">{{ notice }}</p>

      <div class="mm-pills" role="group">
        <button type="button" class="mm-pill" :class="{ on: kind === 'all' }" :aria-pressed="kind === 'all'" data-testid="memory-pill-all" @click="kind = 'all'">{{ tp('memory.lane.all', 'All {n}', { n: entries.length }) }}</button>
        <template v-for="k in KINDS" :key="k">
          <button v-if="counts[k]" type="button" class="mm-pill" :class="{ on: kind === k }" :aria-pressed="kind === k" :data-testid="`memory-pill-${k}`" @click="kind = k">{{ t(KIND_WORDS[k][0], KIND_WORDS[k][1]) }} {{ counts[k] }}</button>
        </template>
      </div>
      <div class="mm-row" style="border: 0; padding-top: 0">
        <span><label class="sr-only" for="mm-find">{{ t('memory.lane.find', 'Search this lane') }}</label>
          <input id="mm-find" v-model="find" type="search" class="mm-input" :placeholder="t('memory.lane.find', 'Search this lane')" data-testid="memory-find" /></span>
        <span class="mm-acts"><button type="button" class="mm-btn cy" data-testid="memory-add" @click="adding = !adding">{{ t('memory.lane.add', 'Add') }}</button></span>
      </div>

      <form v-if="adding" class="mm-panel cy" data-testid="memory-add-form" @submit.prevent="add">
        <label class="mm-field" for="mm-add-kind">{{ t('memory.lane.kindField', 'What it is') }}</label>
        <select id="mm-add-kind" v-model="newKind" class="mm-input" data-testid="memory-add-kind">
          <option v-for="k in WRITABLE" :key="k" :value="k">{{ t(KIND_WORDS[k][0], KIND_WORDS[k][1]) }}</option>
        </select>
        <label class="mm-field" for="mm-add-text">{{ t('memory.lane.textField', 'Text') }}</label>
        <textarea id="mm-add-text" v-model="newText" class="mm-input" maxlength="4000" data-testid="memory-add-text"></textarea>
        <p class="mm-note">{{ t('memory.lane.addNote', 'What you write here holds at once.') }}</p>
        <div class="mm-btns">
          <button type="submit" class="mm-btn cy" :disabled="busy || !newText.trim()" data-testid="memory-add-save">{{ t('memory.save', 'Save') }}</button>
          <button type="button" class="mm-btn q" @click="adding = false">{{ t('memory.cancel', 'Cancel') }}</button>
        </div>
      </form>

      <p v-if="!shown.length" class="mm-note" data-testid="memory-lane-empty">{{ entries.length ? t('memory.lane.noMatch', 'Nothing here matches.') : t('memory.lanes.empty', 'Nothing in it yet') }}</p>
      <div class="mm-rows">
        <div v-for="e in shown" :key="e.id" class="mm-row" :data-testid="`memory-entry-${e.id}`">
          <span class="mm-main">
            <span><span class="mm-kind" :class="e.kind">{{ t(KIND_WORDS[e.kind][0], KIND_WORDS[e.kind][1]) }}</span>
              <span v-for="c in chipsOf(e, t)" :key="c.words" class="mm-chip" :class="c.cls">{{ c.words }}</span></span>
            <span v-if="ownTitle(e)" class="mm-title">{{ e.title }}</span>
            <span :class="ownTitle(e) ? 'mm-meta mm-clamp' : 'mm-title'">{{ e.text }}</span>
            <span class="mm-meta">{{ metaWords(e, t, tp, days) }}</span>
            <QuoteLine v-if="e.line" :line="e.line" warn />
            <span v-if="e.marked"><button type="button" class="mm-btn" :disabled="busy" data-testid="memory-unmark" @click="act(() => memoryApi.unmark(e.id), t('memory.entry.unmarked', 'The mark is off.'))">{{ t('memory.entry.unmark', 'Take the mark off') }}</button></span>
          </span>
          <span class="mm-acts">
            <RouterLink v-if="e.status === 'waits'" class="mm-link" :to="{ name: 'memory-proposal', params: { id: e.id } }">{{ t('memory.decide', 'Decide') }}</RouterLink>
            <RouterLink class="mm-link" :to="{ name: 'memory-entry', params: { id: e.id } }">{{ t('memory.history', 'History') }}</RouterLink>
            <button v-if="e.status === 'in force'" type="button" class="mm-link" :disabled="busy" data-testid="memory-take-back" @click="taking = e">{{ t('memory.takeBack', 'Take back') }}</button>
          </span>
        </div>
      </div>

      <div class="mm-btns"><button type="button" class="mm-btn bad" data-testid="memory-delete-lane" @click="deleting = true">{{ t('memory.lane.delete', 'Delete this lane') }}</button></div>
    </template>

    <ConfirmActionModal
      :show="!!taking" :busy="busy" tone="warn"
      :title="t('memory.takeBackOne.title', 'Take back this entry?')"
      :message="t('memory.takeBackOne.message', 'The version before it holds again; without one it stops counting. Its history stays readable.')"
      :confirm-text="t('memory.takeBackOne.yes', 'Yes, take it back')" :cancel-text="t('memory.cancel', 'Cancel')" :busy-text="t('memory.working', 'Working…')"
      @close="taking = null" @confirm="takeBack" />
    <ConfirmActionModal
      :show="deleting" :busy="busy" tone="danger"
      :title="t('memory.lane.deleteTitle', 'Delete this lane?')"
      :message="t('memory.lane.deleteMessage', 'It is gone with all that stands in it and cannot be brought back.')"
      :confirm-text="t('memory.lane.deleteYes', 'Yes, delete it')" :cancel-text="t('memory.cancel', 'Cancel')" :busy-text="t('memory.working', 'Working…')"
      @close="deleting = false" @confirm="drop" />
  </div>
</template>
