<!--
  V0692 92-M4: the one agent that says yes for the owner: chosen lanes, each kind switched on by itself, an end of at most 90
  days. What stays the owner's is listed; the registry refuses it to the named agent with the reason.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { memoryApi, type MemoryEntry, type Overview, type YesKind } from '@/services/api/memory'
import { dateValue, day, endOfDay, whoName } from '@/services/memory/words'
import { refusalWords } from '@/services/memory/refusals'

const props = defineProps<{ data: Overview }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()

const named = computed(() => props.data.named)
const editing = ref(false)
const agent = ref('')
const lanes = ref<string[]>([])
const kinds = ref<YesKind[]>([])
const until = ref('')
const busy = ref(false)
const failed = ref('')

const later = (days: number) => dateValue(new Date(Date.now() + days * 86_400_000).toISOString())
const max = later(90)
const min = later(1)

const choices = computed(() => props.data.agents.filter(a => a.active))
// an agent never says yes about its own lanes
const lanesFor = computed(() => props.data.lanes.filter(l => l.agent !== agent.value))
watch(agent, () => { lanes.value = lanes.value.filter(id => lanesFor.value.some(l => l.id === id)) })

function open() {
  const n = named.value
  agent.value = n?.agent || choices.value[0]?.did || ''
  lanes.value = n ? n.lanes.map(l => l.id) : []
  kinds.value = n ? [...n.kinds] : ['rule', 'decision']
  until.value = n?.until ? dateValue(n.until) : max
  failed.value = ''
  editing.value = true
}
onMounted(() => { if (named.value) open() })

async function save() {
  if (busy.value || !agent.value || !lanes.value.length || !kinds.value.length || !until.value) return
  busy.value = true
  failed.value = ''
  // the chosen day ends at midnight, which is past 90 days on the last one: the registry counts from now
  const end = until.value >= max ? new Date(Date.now() + 90 * 86_400_000).toISOString() : endOfDay(until.value)
  try { await memoryApi.nameAgent({ agent: agent.value, lanes: lanes.value, kinds: kinds.value, until: end }); emit('changed') }
  catch (e) { failed.value = refusalWords(e, t) }
  finally { busy.value = false }
}
async function stop() {
  if (busy.value) return
  busy.value = true
  failed.value = ''
  try { await memoryApi.stopNaming(); editing.value = false; emit('changed') }
  catch (e) { failed.value = refusalWords(e, t) }
  finally { busy.value = false }
}

const KIND_WORDS = computed<[YesKind, string][]>(() => [
  ['rule', t('memory.who.rules', 'Rules')],
  ['decision', t('memory.who.decisions', 'Decisions')],
  ['version', t('memory.who.versions', 'New versions of roles')],
])

const confirmed = ref<MemoryEntry[] | null>(null)
async function see() {
  failed.value = ''
  try { confirmed.value = (await memoryApi.confirmed()).entries } catch (e) { failed.value = refusalWords(e, t) }
}
const saidWords = computed(() => {
  const n = named.value
  if (!n) return ''
  return n.said_yes === 1 ? tp('memory.who.saidOne', '{name} said yes once.', { name: n.name }) : tp('memory.who.said', '{name} said yes {n} times.', { name: n.name, n: n.said_yes })
})
</script>

<template>
  <div data-testid="memory-who">
    <div v-if="named" class="mm-panel cy" data-testid="memory-named">
      <div class="mm-h" style="font-size: 1rem">{{ tp('memory.who.title', '{name} says yes for you', { name: named.name }) }} <span class="mm-chip ok">{{ t('memory.who.on', 'on') }}</span></div>
      <p class="mm-lead" style="margin: 0">{{ tp('memory.who.ends', 'Until {date}. 90 days at most, then you are asked again.', { date: day(named.until) }) }}</p>
    </div>
    <template v-else>
      <p class="mm-lead" data-testid="memory-only-you">{{ t('memory.who.onlyYou', 'Only you.') }}</p>
      <p v-if="!choices.length" class="mm-note">{{ t('memory.right.noAgents', 'You have no agents yet.') }}</p>
      <p v-else-if="!data.lanes.length" class="mm-note">{{ t('memory.right.noLanes', 'There is no lane yet.') }}</p>
      <button v-else-if="!editing" type="button" class="mm-btn cy" data-testid="memory-name-one" @click="open">{{ t('memory.who.nameOne', 'Name one') }}</button>
    </template>

    <form v-if="editing" data-testid="memory-named-form" @submit.prevent="save">
      <div class="mm-two">
        <div>
          <label class="mm-field" for="mm-named-agent">{{ t('memory.right.agent', 'Agent') }}</label>
          <select id="mm-named-agent" v-model="agent" class="mm-input" data-testid="memory-named-agent">
            <option v-for="a in choices" :key="a.did" :value="a.did">{{ a.name }}</option>
          </select>
          <span class="mm-field">{{ t('memory.who.lanes', 'In these lanes') }}</span>
          <label v-for="l in lanesFor" :key="l.id" class="mm-check"><input v-model="lanes" type="checkbox" :value="l.id" :data-testid="`memory-named-lane-${l.name}`" />{{ l.name }}</label>
          <p class="mm-note">{{ t('memory.who.roleLanes', 'The lane of a role stands for the role too.') }}</p>
        </div>
        <div>
          <span class="mm-field">{{ t('memory.who.may', 'May say yes to') }}</span>
          <label v-for="[k, label] in KIND_WORDS" :key="k" class="mm-check"><input v-model="kinds" type="checkbox" :value="k" :data-testid="`memory-named-kind-${k}`" />{{ label }}</label>
          <label class="mm-field" for="mm-named-until">{{ t('memory.who.until', 'Ends on') }}</label>
          <input id="mm-named-until" v-model="until" type="date" class="mm-input" :min="min" :max="max" data-testid="memory-named-until" />
        </div>
      </div>
      <p v-if="failed" class="mm-warn" role="alert">{{ failed }}</p>
      <div class="mm-btns">
        <button type="submit" class="mm-btn cy" :disabled="busy || !agent || !lanes.length || !kinds.length || !until" data-testid="memory-named-save">{{ t('memory.save', 'Save') }}</button>
        <button v-if="named" type="button" class="mm-btn bad" :disabled="busy" data-testid="memory-named-stop" @click="stop">{{ t('memory.who.stop', 'Stop now') }}</button>
        <button v-else type="button" class="mm-btn q" @click="editing = false">{{ t('memory.cancel', 'Cancel') }}</button>
      </div>
    </form>
    <p v-else-if="failed" class="mm-warn" role="alert">{{ failed }}</p>

    <div class="mm-label">{{ t('memory.who.yoursTitle', 'Yours in every case') }}</div>
    <p class="mm-note" style="margin-top: 0" data-testid="memory-yours">
      {{ named
        ? tp('memory.who.yours', 'This setting · {name}\'s own roles · what {name} wrote · what you said or confirmed · marked entries · a role that asks for more than before · rights and erasing.', { name: named.name })
        : t('memory.who.yoursAny', 'This setting · its own roles · what it wrote · what you said or confirmed · marked entries · a role that asks for more than before · rights and erasing.') }}
    </p>
    <div v-if="named" class="mm-row">
      <span class="mm-main"><span class="mm-title">{{ saidWords }}</span><span class="mm-meta">{{ t('memory.who.stays', 'What it confirmed stays, with its name on it.') }}</span></span>
      <span class="mm-acts"><button v-if="named.said_yes" type="button" class="mm-btn q" data-testid="memory-see-confirmed" @click="see">{{ t('memory.who.see', 'See them') }}</button></span>
    </div>
    <div v-if="confirmed" class="mm-rows" data-testid="memory-confirmed">
      <RouterLink v-for="e in confirmed" :key="e.id" class="mm-row open" :to="{ name: 'memory-entry', params: { id: e.id } }">
        <span class="mm-main"><span class="mm-title">{{ e.title || e.text }}</span>
          <span class="mm-meta">{{ e.lane }} · {{ tp('memory.meta.yesBy', 'yes by {who}', { who: whoName(e.confirmed, t) }) }} · {{ day(e.confirmed_at) }}</span></span>
        <span class="mm-go">&rsaquo;</span>
      </RouterLink>
    </div>
  </div>
</template>
