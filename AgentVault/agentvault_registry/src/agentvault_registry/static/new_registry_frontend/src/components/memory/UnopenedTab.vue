<!--
  V0692 92-M4: what no session opened for the longest time (decisions and lessons: rules and states load by themselves), and
  every look an administrator of the network took, one row each.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import EraseAsk from './EraseAsk.vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type Look, type Unopened } from '@/services/api/memory'
import { day, dayTime, daysSince, whoName, KIND_WORDS } from '@/services/memory/words'
import { refusalWords } from '@/services/memory/refusals'

const { t, tp } = useI18n()
const entries = ref<Unopened[] | null>(null)
const looks = ref<Look[] | null>(null)
const failed = ref('')

async function load() {
  failed.value = ''
  try {
    const [u, l] = await Promise.all([memoryApi.unopened(), memoryApi.looks()])
    entries.value = u.entries
    looks.value = l.looks
  } catch (e) { failed.value = refusalWords(e, t) }
}
onMounted(load)

const age = (e: Unopened) => {
  if (!e.opened_at) return t('memory.unopened.never', 'Never opened')
  const n = daysSince(e.since)
  return n === 1 ? t('memory.unopened.dayOne', '1 day') : tp('memory.unopened.days', '{n} days', { n })
}
const byWords = (e: Unopened) => `${whoName(e.author, t, e.role)}, ${day(e.written_at || e.updated_at)}`
const kind = (e: Unopened) => t(KIND_WORDS[e.kind][0], KIND_WORDS[e.kind][1])

const erasing = ref<Unopened | null>(null)
const busy = ref(false)
async function erase() {
  if (!erasing.value) return
  busy.value = true
  try { await memoryApi.erase(erasing.value.id); erasing.value = null; await load() }
  catch (e) { failed.value = refusalWords(e, t); erasing.value = null }
  finally { busy.value = false }
}

const times = computed(() => {
  const n = looks.value?.length || 0
  if (!n) return t('memory.unopened.noLooks', 'never')
  return n === 1 ? t('memory.unopened.once', 'once') : tp('memory.unopened.times', '{n} times', { n })
})
const lookWords = (l: Look) => l.names_only
  ? tp('memory.unopened.lookNames', 'The administrator "{by}" read the names of your lanes.', { by: l.by })
  : l.lane
    ? tp('memory.unopened.lookLane', 'The administrator "{by}" read the lane {lane}.', { by: l.by, lane: l.lane })
    : tp('memory.unopened.lookGone', 'The administrator "{by}" read a lane that was deleted since.', { by: l.by })
</script>

<template>
  <div data-testid="memory-unopened">
    <p v-if="failed" class="mm-warn" role="alert">{{ failed }}</p>
    <p v-if="!entries" class="mm-note">{{ t('memory.reading', 'Reading…') }}</p>
    <p v-else-if="!entries.length" class="mm-note" data-testid="memory-unopened-none">{{ t('memory.unopened.none', 'There is no decision or lesson yet.') }}</p>
    <div v-else class="mm-rows">
      <div v-for="e in entries" :key="e.id" class="mm-row" :data-testid="`memory-unopened-${e.id}`">
        <span class="mm-main">
          <span><span class="mm-kind" :class="e.kind">{{ kind(e) }}</span><span class="mm-chip">{{ age(e) }}</span></span>
          <span class="mm-title">{{ e.title || e.text }}</span>
          <span class="mm-meta">{{ e.lane }} · {{ byWords(e) }}</span>
        </span>
        <span class="mm-acts">
          <RouterLink class="mm-link" :to="{ name: 'memory-entry', params: { id: e.id } }">{{ t('memory.read', 'Read') }}</RouterLink>
          <button type="button" class="mm-link" :data-testid="`memory-erase-${e.id}`" @click="erasing = e">{{ t('memory.erase.button', 'Erase') }}</button>
        </span>
      </div>
    </div>

    <div class="mm-label">{{ t('memory.unopened.looks', 'Looked at by an administrator of the network') }} · {{ times }}</div>
    <div class="mm-rows" data-testid="memory-looks">
      <div v-for="(l, i) in looks || []" :key="i" class="mm-row">
        <span class="mm-main"><span class="mm-title">{{ lookWords(l) }}</span><span class="mm-meta">{{ dayTime(l.at) }}</span></span>
      </div>
    </div>
    <EraseAsk :show="!!erasing" :busy="busy" @close="erasing = null" @confirm="erase" />
  </div>
</template>
