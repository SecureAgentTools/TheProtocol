<script setup lang="ts">
import { ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type LaneSummary, type Overview } from '@/services/api/memory'
import { ago, holdsWords, whoName } from '@/services/memory/words'
import { refusalWords } from '@/services/memory/refusals'

const props = defineProps<{ data: Overview }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()

const adding = ref(false)
const name = ref('')
const busy = ref(false)
const failed = ref('')

async function make() {
  if (!name.value.trim() || busy.value) return
  busy.value = true
  failed.value = ''
  try { await memoryApi.makeLane(name.value.trim()); name.value = ''; adding.value = false; emit('changed') }
  catch (e) { failed.value = refusalWords(e, t) }
  finally { busy.value = false }
}
const mayUse = (ln: LaneSummary) => ln.may_use.map(u => (u.read && !u.add && !u.change ? tp('memory.lanes.reads', '{name} (reads)', { name: u.name }) : u.name)).join(', ')
function changed(ln: LaneSummary) {
  if (!ln.changed_at) return t('memory.lanes.empty', 'Nothing in it yet')
  return tp('memory.lanes.changed', 'Changed {when} by {who}', { when: ago(ln.changed_at), who: whoName(ln.changed_by, t) })
}
</script>

<template>
  <div data-testid="memory-lanes">
    <div v-if="data.lanes.length" class="mm-row">
      <span><RouterLink v-if="data.waiting" class="mm-chip cy" :to="{ name: 'needs-you' }" data-testid="memory-waiting-chip">
        {{ data.waiting === 1 ? t('memory.lanes.waitsOne', '1 waits for your yes') : tp('memory.lanes.waits', '{n} wait for your yes', { n: data.waiting }) }}</RouterLink></span>
      <span class="mm-acts"><button type="button" class="mm-btn" data-testid="memory-new-lane" @click="adding = !adding">{{ t('memory.lanes.new', 'New lane') }}</button></span>
    </div>
    <div v-else data-testid="memory-first">
      <p class="mm-lead">{{ t('memory.lanes.first', 'Here stands what your agents keep from one session to the next, in lanes that you make and watch. An agent\'s own lane comes by itself with its first session.') }}</p>
      <button type="button" class="mm-btn cy" data-testid="memory-new-lane" @click="adding = true">{{ t('memory.lanes.new', 'New lane') }}</button>
    </div>

    <form v-if="adding" class="mm-panel cy" data-testid="memory-lane-form" @submit.prevent="make">
      <label class="mm-field" for="mm-lane-name">{{ t('memory.lanes.name', 'Name of the lane') }}</label>
      <input id="mm-lane-name" v-model="name" class="mm-input" maxlength="120" autocomplete="off" data-testid="memory-lane-name" />
      <p v-if="failed" class="mm-warn" role="alert">{{ failed }}</p>
      <div class="mm-btns">
        <button type="submit" class="mm-btn cy" :disabled="busy || !name.trim()" data-testid="memory-lane-save">{{ t('memory.save', 'Save') }}</button>
        <button type="button" class="mm-btn q" @click="adding = false; failed = ''">{{ t('memory.cancel', 'Cancel') }}</button>
      </div>
    </form>

    <div class="mm-rows">
      <RouterLink v-for="ln in data.lanes" :key="ln.id" class="mm-row open" :to="{ name: 'memory-lane', params: { id: ln.id } }" :data-testid="`memory-lane-${ln.name}`">
        <span class="mm-main">
          <span class="mm-title">{{ ln.name }} <span class="mm-chip">{{ ln.agent ? t('memory.lanes.own', 'own') : t('memory.lanes.shared', 'shared') }}</span></span>
          <span class="mm-meta">{{ holdsWords(ln.counts, t, tp) }}</span>
          <span class="mm-meta">{{ changed(ln) }} <template v-if="ln.may_use.length">· {{ tp('memory.lanes.mayUse', 'may use it: {who}', { who: mayUse(ln) }) }}</template></span>
        </span>
        <Icon name="mdi:chevron-right" class="mm-go" />
      </RouterLink>
    </div>
    <p v-if="data.lanes.length" class="mm-note" data-testid="memory-limits">
      {{ tp('memory.lanes.limits', '{lanes} of {most} lanes, {entries} of {cap} entries.', { lanes: data.limits.lanes.used, most: data.limits.lanes.most, entries: data.limits.entries.used, cap: data.limits.entries.most }) }}
    </p>
  </div>
</template>
