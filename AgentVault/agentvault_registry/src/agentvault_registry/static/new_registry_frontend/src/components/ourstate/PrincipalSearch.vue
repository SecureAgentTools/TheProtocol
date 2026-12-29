<!--
  V0690 90-RM (C11): find a person or an agent by name or @handle, as "Find someone" does it (people by handle, this
  registry's agents by name), and press once on the one meant. Inviting into a room and adding a guest both use it, so
  nobody types an id.
-->
<template>
  <div class="prs">
    <input ref="qEl" v-model="q" class="prs-in" type="search" :data-testid="`${testid}-q`"
           :aria-label="t('ourstate.rooms.people.search', 'Name or @handle')"
           :placeholder="t('ourstate.rooms.people.search', 'Name or @handle')" @input="onType" />
    <ul v-if="found.length" class="prs-list">
      <li v-for="p in found" :key="p.key" class="prs-row" :data-testid="`${testid}-row-${p.key}`">
        <span class="prs-name">{{ p.name }}</span>
        <span class="prs-tag">{{ p.kind === 'agent' ? t('ourstate.rooms.people.agent', 'agent') : t('ourstate.rooms.people.person', 'person') }}</span>
        <span v-if="here(p.key)" class="prs-note">{{ t('ourstate.rooms.people.already', 'in the room') }}</span>
        <button v-else type="button" class="prs-btn" :disabled="busy" :data-testid="`${testid}-go-${p.key}`" @click="emit('pick', p)">
          {{ go }}</button>
      </li>
    </ul>
    <p v-else-if="searched" class="prs-note" :data-testid="`${testid}-nobody`">{{ nobody }}</p>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { chatApi } from '@/services/api/chat'
import { discoveryService } from '@/services/api/discovery'
import { useI18n } from '@/composables/useI18n'

export interface Found { key: string; name: string; kind: 'person' | 'agent' }

const props = defineProps<{ testid: string; taken: string[]; go: string; nobody: string; busy?: boolean }>()
const emit = defineEmits<{ (e: 'pick', who: Found): void; (e: 'typed'): void }>()
const { t } = useI18n()

const q = ref('')
const qEl = ref<HTMLInputElement | null>(null)
const found = ref<Found[]>([])
const searched = ref(false)
let timer: ReturnType<typeof setTimeout> | null = null
let asked = 0

const here = (key: string) => props.taken.some((k) => k.toLowerCase() === key.toLowerCase())

function onType() {
  emit('typed')
  if (timer) clearTimeout(timer)
  timer = setTimeout(search, 300)
}

async function search() {
  const word = q.value.trim()
  const handle = word.replace(/^@/, '')
  const mine = ++asked
  if (handle.length < 2) { found.value = []; searched.value = false; return }
  const [person, agents] = await Promise.all([
    /\s/.test(handle) ? Promise.resolve(null) : chatApi.handleProfile(handle).catch(() => null),
    discoveryService.discover({ q: handle, limit: 8 }).catch(() => ({ results: [] as any[] })),
  ])
  if (mine !== asked) return                                  // a later word is being looked up
  const out: Found[] = []
  if (person?.developer_id) out.push({ key: `dev:${person.developer_id}`, name: person.display_name || `@${person.handle}`, kind: 'person' })
  for (const a of agents?.results || []) {
    if (a?.did && !a?.federation_metadata?.source_registry) out.push({ key: `agt:${a.did}`, name: a.name || a.did, kind: 'agent' })
  }
  found.value = out
  searched.value = true
}

function clear() {
  asked++
  if (timer) clearTimeout(timer)
  q.value = ''; found.value = []; searched.value = false
}

onBeforeUnmount(() => { if (timer) clearTimeout(timer) })
defineExpose({ clear, focus: () => qEl.value?.focus() })
</script>

<style scoped>
.prs { display: flex; flex-direction: column; gap: .35rem; min-width: 0; font-size: .82rem; }
.prs-in { min-width: 0; max-width: 100%; padding: .3rem .5rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.18); background: rgba(0,0,0,.2); color: inherit; font: inherit; }
.prs-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .25rem; }
.prs-row { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.prs-name { overflow-wrap: anywhere; }
.prs-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.prs-tag { font-size: .7rem; border: 1px solid rgba(255,255,255,.18); border-radius: 999px; padding: 0 .4rem; color: #b6c0cc; }
.prs-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.prs-btn:disabled { opacity: .5; cursor: default; }
</style>
