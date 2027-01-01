<!--
  V0692 92-M4: one entry with its history: the text that holds, what it rests on, its earlier versions, and the owner's acts
  (decide, take a stranger's mark off, take back, erase). Erasing takes it away in all its versions.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import EraseAsk from '@/components/memory/EraseAsk.vue'
import QuoteLine from '@/components/memory/QuoteLine.vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type EntryView, type Version } from '@/services/api/memory'
import { chipsOf, dayTime, KIND_WORDS, metaWords, ownTitle, whoName } from '@/services/memory/words'
import { codeOf, refusalWords } from '@/services/memory/refusals'
import '@/components/memory/memory.css'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const id = computed(() => String(route.params.id || ''))

const view = ref<EntryView | null>(null)
const failed = ref('')
const notice = ref('')
const busy = ref(false)
const taking = ref(false)
const erasing = ref(false)

async function load() {
  try { view.value = await memoryApi.entry(id.value) }
  catch (e) { view.value = null; failed.value = refusalWords(e, t) }
}
onMounted(load)
watch(id, () => { view.value = null; failed.value = ''; notice.value = ''; load() })

const e = computed(() => view.value?.entry)
const standing = computed(() => e.value?.status === 'in force' || e.value?.status === 'waits')

async function act(run: () => Promise<unknown>, done: string) {
  if (busy.value) return
  busy.value = true
  failed.value = ''
  notice.value = ''
  try { await run(); notice.value = done; await load() }
  catch (err) { failed.value = refusalWords(err, t); if (codeOf(err) === 'changed_since') await load() }
  finally { busy.value = false }
}
async function takeBack() {
  if (!e.value) return
  await act(() => memoryApi.takeBackOne(e.value!.id, e.value!.version), t('memory.entry.takenBack', 'Taken back.'))
  taking.value = false
}
async function erase() {
  if (busy.value) return
  busy.value = true
  failed.value = ''
  try { await memoryApi.erase(id.value); erasing.value = false; await router.push({ name: 'memory' }) }
  catch (err) { failed.value = refusalWords(err, t); erasing.value = false }
  finally { busy.value = false }
}
/** "by Wren · yes by you · December 29" for an earlier version. */
function oldMeta(v: Version): string {
  const parts: string[] = []
  if (v.author) parts.push(tp('memory.meta.by', 'by {who}', { who: whoName(v.author, t) }))
  if (v.confirmed && !(v.author?.owner && v.confirmed.owner)) parts.push(tp('memory.meta.yesBy', 'yes by {who}', { who: whoName(v.confirmed, t) }))
  const at = v.confirmed_at || v.written_at
  if (at) parts.push(dayTime(at))
  return parts.join(' · ')
}
</script>

<template>
  <div class="mm" data-testid="memory-entry-page">
    <RouterLink class="mm-back" :to="{ name: 'memory' }">‹ {{ t('memory.title', 'Memory') }}</RouterLink>
    <p v-if="failed" class="mm-warn" role="alert" data-testid="memory-entry-failed">{{ failed }}
      <button type="button" class="mm-link" @click="failed = ''; load()">{{ t('memory.again', 'Read again') }}</button></p>
    <p v-if="!view && !failed" class="mm-note" data-testid="memory-entry-loading">{{ t('memory.reading', 'Reading…') }}</p>

    <template v-if="e && view">
      <h1 class="mm-h">{{ tp('memory.entry.title', '{kind} in {lane}', { kind: t(KIND_WORDS[e.kind][0], KIND_WORDS[e.kind][1]), lane: e.lane }) }}
        <span v-for="c in chipsOf(e, t)" :key="c.words" class="mm-chip" :class="c.cls">{{ c.words }}</span></h1>
      <p v-if="notice" class="mm-ok" role="status" data-testid="memory-entry-notice">{{ notice }}</p>

      <div class="mm-ver new" data-testid="memory-entry-text"><h3 v-if="ownTitle(e)">{{ e.title }}</h3>{{ e.text }}</div>
      <p class="mm-note">{{ metaWords(e, t, tp) }}</p>
      <QuoteLine v-if="e.line" :line="e.line" warn />
      <template v-if="e.reason">
        <div class="mm-label">{{ t('memory.why', 'Why') }}</div>
        <QuoteLine :line="e.reason" />
      </template>

      <div class="mm-btns">
        <RouterLink v-if="e.status === 'waits'" class="mm-btn cy" :to="{ name: 'memory-proposal', params: { id: e.id } }">{{ t('memory.decide', 'Decide') }}</RouterLink>
        <button v-if="standing && e.marked" type="button" class="mm-btn" :disabled="busy" data-testid="memory-unmark" @click="act(() => memoryApi.unmark(e!.id), t('memory.entry.unmarked', 'The mark is off.'))">{{ t('memory.entry.unmark', 'Take the mark off') }}</button>
        <button v-if="e.status === 'in force'" type="button" class="mm-btn" :disabled="busy" data-testid="memory-take-back" @click="taking = true">{{ t('memory.takeBack', 'Take back') }}</button>
        <button type="button" class="mm-btn bad" :disabled="busy" data-testid="memory-erase" @click="erasing = true">{{ t('memory.erase.button', 'Erase') }}</button>
      </div>

      <div class="mm-label">{{ t('memory.entry.earlier', 'Earlier versions') }}</div>
      <p v-if="!view.versions.length" class="mm-note" data-testid="memory-no-versions">{{ t('memory.entry.none', 'There are none: this is how it was written.') }}</p>
      <div class="mm-rows">
        <div v-for="v in view.versions" :key="v.version" class="mm-row" :data-testid="`memory-version-${v.version}`">
          <span class="mm-main">
            <span><span class="mm-kind">{{ tp('memory.entry.version', 'Version {n}', { n: v.version }) }}</span>
              <span v-if="v.taken_back" class="mm-chip warn">{{ t('memory.entry.backChip', 'taken back') }}</span>
              <span v-if="v.marked" class="mm-chip warn">{{ t('memory.chip.stranger', 'words of a stranger') }}</span></span>
            <span v-if="ownTitle(v)" class="mm-title">{{ v.title }}</span>
            <span class="mm-title">{{ v.text }}</span>
            <span class="mm-meta">{{ oldMeta(v) }}</span>
            <QuoteLine v-if="v.line" :line="v.line" warn />
          </span>
        </div>
      </div>
    </template>

    <ConfirmActionModal
      :show="taking" :busy="busy" tone="warn"
      :title="t('memory.takeBackOne.title', 'Take back this entry?')"
      :message="t('memory.takeBackOne.message', 'The version before it holds again; without one it stops counting. Its history stays readable.')"
      :confirm-text="t('memory.takeBackOne.yes', 'Yes, take it back')" :cancel-text="t('memory.cancel', 'Cancel')" :busy-text="t('memory.working', 'Working…')"
      @close="taking = false" @confirm="takeBack" />
    <EraseAsk :show="erasing" :busy="busy" @close="erasing = false" @confirm="erase" />
  </div>
</template>
