<!--
  V0692 92-M4: who may read, add or change in which lane, and until when. A wide screen with up to four agents shows lanes by
  agents; with more, or on a phone, one agent at a time. An agent's own lane is not a choice.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type LaneSummary, type MayUse, type Overview } from '@/services/api/memory'
import { dateValue, day, endOfDay } from '@/services/memory/words'
import { refusalWords } from '@/services/memory/refusals'

const props = defineProps<{ data: Overview }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()

const query = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(max-width: 720px)') : null
const narrow = ref(!!query?.matches)
const onMedia = (e: { matches: boolean }) => { narrow.value = e.matches }
query?.addEventListener?.('change', onMedia)
onBeforeUnmount(() => query?.removeEventListener?.('change', onMedia))

const agents = computed(() => props.data.agents)
const oneAtATime = computed(() => narrow.value || agents.value.length >= 5)
const chosen = ref('')
watch(agents, list => { if (!list.some(a => a.did === chosen.value)) chosen.value = list[0]?.did || '' }, { immediate: true })
const chosenName = computed(() => agents.value.find(a => a.did === chosen.value)?.name || '')

const rightOf = (ln: LaneSummary, did: string): MayUse | undefined => ln.may_use.find(u => u.did === did)
const own = (ln: LaneSummary, did: string) => ln.agent === did
const named = (ln: LaneSummary, did: string) => props.data.named?.agent === did && props.data.named.lanes.some(x => x.id === ln.id)

const editing = ref<{ lane: LaneSummary; did: string; name: string; read: boolean; add: boolean; change: boolean; until: string } | null>(null)
const busy = ref(false)
const failed = ref('')

function edit(ln: LaneSummary, did: string) {
  if (own(ln, did)) return
  const r = rightOf(ln, did)
  failed.value = ''
  editing.value = { lane: ln, did, name: agents.value.find(a => a.did === did)?.name || did, read: !!r?.read, add: !!r?.add, change: !!r?.change, until: dateValue(r?.until || null) }
}

async function save() {
  const e = editing.value
  if (!e || busy.value) return
  busy.value = true
  failed.value = ''
  try {
    const none = !e.read && !e.add && !e.change
    if (none && !named(e.lane, e.did)) {
      if (rightOf(e.lane, e.did)) await memoryApi.takeRight(e.lane.id, e.did)
    } else {
      await memoryApi.giveRight(e.lane.id, e.did, { read: e.read, add: e.add, change: e.change, until: e.until ? endOfDay(e.until) : null })
    }
    editing.value = null
    emit('changed')
  } catch (err) { failed.value = refusalWords(err, t) }
  finally { busy.value = false }
}

const words = computed(() => ({ read: t('memory.right.read', 'read'), add: t('memory.right.add', 'add'), change: t('memory.right.change', 'change') }))
function endWords(r: MayUse | undefined) {
  if (!r) return ''
  return r.until ? tp('memory.right.until', 'until {date}', { date: day(r.until) }) : t('memory.right.noEnd', 'no end')
}
function summary(ln: LaneSummary) {
  if (own(ln, chosen.value)) return t('memory.right.ownAll', 'its own lane: all three')
  const r = rightOf(ln, chosen.value)
  if (!r) return t('memory.right.nothing', 'nothing')
  const list = (['read', 'add', 'change'] as const).filter(k => r[k]).map(k => words.value[k])
  return `${list.join(', ') || t('memory.right.nothing', 'nothing')} · ${endWords(r)}`
}
const laneKind = (ln: LaneSummary) => (ln.agent ? t('memory.lanes.own', 'own') : t('memory.lanes.shared', 'shared'))
</script>

<template>
  <div data-testid="memory-rights">
    <p v-if="!data.lanes.length || !agents.length" class="mm-note" data-testid="memory-rights-none">
      {{ !agents.length ? t('memory.right.noAgents', 'You have no agents yet.') : t('memory.right.noLanes', 'There is no lane yet.') }}</p>

    <table v-else-if="!oneAtATime" class="mm-table" data-testid="memory-grid">
      <thead><tr><th>{{ t('memory.right.lane', 'Lane') }}</th><th v-for="a in agents" :key="a.did">{{ a.name }}</th></tr></thead>
      <tbody>
        <tr v-for="ln in data.lanes" :key="ln.id">
          <td>{{ ln.name }}<span class="mm-meta">{{ laneKind(ln) }}</span></td>
          <td v-for="a in agents" :key="a.did">
            <button type="button" class="mm-cell" :class="{ sel: editing?.lane.id === ln.id && editing?.did === a.did }" :disabled="own(ln, a.did)"
                    :data-testid="`memory-cell-${ln.name}-${a.name}`"
                    :aria-label="tp('memory.right.cell', '{agent} in {lane}', { agent: a.name, lane: ln.name })" @click="edit(ln, a.did)">
              <span class="mm-three"><i v-for="k in (['read', 'add', 'change'] as const)" :key="k" :class="{ y: own(ln, a.did) || rightOf(ln, a.did)?.[k] }">{{ words[k] }}</i></span>
              <span class="mm-meta">{{ own(ln, a.did) ? t('memory.right.own', 'its own lane') : endWords(rightOf(ln, a.did)) }}</span>
            </button>
          </td>
        </tr>
      </tbody>
    </table>

    <template v-else>
      <label class="mm-field" for="mm-agent">{{ t('memory.right.agent', 'Agent') }}</label>
      <select id="mm-agent" v-model="chosen" class="mm-input" data-testid="memory-rights-agent" @change="editing = null">
        <option v-for="a in agents" :key="a.did" :value="a.did">{{ a.name }}</option>
      </select>
      <div class="mm-rows" style="margin-top: 0.75rem">
        <div v-for="ln in data.lanes" :key="ln.id" class="mm-row">
          <span class="mm-main"><span class="mm-title">{{ ln.name }} <span class="mm-chip">{{ laneKind(ln) }}</span></span><span class="mm-meta">{{ summary(ln) }}</span></span>
          <span class="mm-acts"><button v-if="!own(ln, chosen)" type="button" class="mm-btn q" :data-testid="`memory-change-${ln.name}`" @click="edit(ln, chosen)">{{ t('memory.right.button', 'Change') }}</button></span>
        </div>
      </div>
    </template>

    <form v-if="editing" class="mm-panel cy" data-testid="memory-right-form" @submit.prevent="save">
      <div class="mm-h3">{{ tp('memory.right.in', '{agent} in {lane}', { agent: editing.name, lane: editing.lane.name }) }}</div>
      <label class="mm-check"><input v-model="editing.read" type="checkbox" data-testid="memory-right-read" />{{ t('memory.right.Read', 'Read') }}</label>
      <label class="mm-check"><input v-model="editing.add" type="checkbox" data-testid="memory-right-add" />{{ t('memory.right.Add', 'Add') }}</label>
      <label class="mm-check"><input v-model="editing.change" type="checkbox" data-testid="memory-right-change" />{{ t('memory.right.Change', 'Change') }}</label>
      <label class="mm-field" for="mm-until">{{ t('memory.right.ends', 'Ends on (empty: no end)') }}</label>
      <input id="mm-until" v-model="editing.until" type="date" class="mm-input" data-testid="memory-right-until" />
      <p v-if="failed" class="mm-warn" role="alert">{{ failed }}</p>
      <div class="mm-btns">
        <button type="submit" class="mm-btn cy" :disabled="busy" data-testid="memory-right-save">{{ t('memory.save', 'Save') }}</button>
        <button type="button" class="mm-btn q" @click="editing = null">{{ t('memory.cancel', 'Cancel') }}</button>
      </div>
    </form>
  </div>
</template>
