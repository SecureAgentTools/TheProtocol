<!--
  V0692 92-M4: the memory of the signed-in person's agents (Work, Memory): its lanes, who may use them, who says yes, what
  nobody opened and taking back. What waits for a yes stands in "Needs you" and opens the proposal's own page.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import MemoryTabs from '@/components/memory/MemoryTabs.vue'
import LanesTab from '@/components/memory/LanesTab.vue'
import RightsTab from '@/components/memory/RightsTab.vue'
import WhoTab from '@/components/memory/WhoTab.vue'
import UnopenedTab from '@/components/memory/UnopenedTab.vue'
import TakeBackTab from '@/components/memory/TakeBackTab.vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type Overview } from '@/services/api/memory'
import { refusalWords } from '@/services/memory/refusals'
import '@/components/memory/memory.css'

const { t } = useI18n()
const route = useRoute()
const tab = computed(() => String(route.name || 'memory'))
const data = ref<Overview | null>(null)
const failed = ref('')

async function load() {
  failed.value = ''
  try { data.value = await memoryApi.overview() } catch (e) { data.value = null; failed.value = refusalWords(e, t) }
}
onMounted(load)
// a tab change reads again, so that a tab never shows what another one changed a moment ago
watch(tab, load)

const leads = computed(() => ({
  memory: t('memory.lead.lanes', 'What your agents keep between sessions, in lanes. Only you decide what binds them.'),
  'memory-rights': t('memory.lead.rights', 'Which agent may read, add or change in a lane. Adding never touches what somebody else wrote. You may always do all of it.'),
  'memory-who': t('memory.lead.who', 'You can name one agent that says yes for you. Only you, signed in, can set this: no key and no agent can.'),
  'memory-unopened': t('memory.lead.unopened', 'What no session opened for the longest time. Nothing is deleted for its age: you decide.'),
  'memory-back': t('memory.lead.back', 'Take back everything one author wrote, or everything your named agent said yes to, since a time.'),
}[tab.value] || ''))
</script>

<template>
  <div class="mm" data-testid="memory-page">
    <h1 class="mm-h">{{ t('memory.title', 'Memory') }}</h1>
    <p class="mm-lead">{{ leads }}</p>
    <MemoryTabs :current="tab" />
    <p v-if="failed" class="mm-warn" role="alert" data-testid="memory-failed">{{ failed }}
      <button type="button" class="mm-link" @click="load">{{ t('memory.again', 'Read again') }}</button></p>
    <p v-else-if="!data" class="mm-note" data-testid="memory-loading">{{ t('memory.reading', 'Reading…') }}</p>
    <template v-else>
      <LanesTab v-if="tab === 'memory'" :data="data" @changed="load" />
      <RightsTab v-else-if="tab === 'memory-rights'" :data="data" @changed="load" />
      <WhoTab v-else-if="tab === 'memory-who'" :data="data" @changed="load" />
      <UnopenedTab v-else-if="tab === 'memory-unopened'" />
      <TakeBackTab v-else-if="tab === 'memory-back'" :data="data" @changed="load" />
    </template>
  </div>
</template>
