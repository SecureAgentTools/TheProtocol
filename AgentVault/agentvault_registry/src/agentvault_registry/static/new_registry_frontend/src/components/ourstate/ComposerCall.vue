<script setup lang="ts">
/**
 * 91-CO: calling somebody while writing in a room. After an "@" and one letter, the names that fit (arrows, Enter or Tab,
 * a press); where a member's name stands without its "@", one line that offers it. It only ever changes the text in the
 * box: it sends nothing and never holds a send back.
 */
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import Icon from '@/components/Icon.vue'
import OurStateIdentity from '@/components/ourstate/OurStateIdentity.vue'
import type { RoomMember } from '@/services/chat/roomMembers'
import { memberPid } from '@/services/chat/roomMembers'
import { addAt, callables, matchNames, mentionAt, nameWithoutAt, withMention, type Callable } from '@/services/chat/composerNames'

const props = defineProps<{
  text: string
  caret: number
  /** the room's members, as its own member sheet names them; empty outside a room */
  members: RoomMember[]
  /** the key of whoever the box writes as: that one is never offered */
  selfKey: string | null
  /** the box writes as the room's owner: only their "@all" also calls who asked to be called by name */
  owner?: boolean
}>()
const emit = defineEmits<{ replace: [{ text: string; caret: number }] }>()
const { t, tp } = useI18n()

interface Row { key: string; name: string; mention: string; what: string; member: RoomMember | null }

const people = computed(() => callables(props.members, props.selfKey))
const byKey = computed(() => new Map(props.members.map((m) => [m.key, m])))
const typed = computed(() => (props.members.length ? mentionAt(props.text, Math.min(props.caret, props.text.length)) : null))

/* Escape closes the list for the "@" it stands at, not for the next one */
const dismissed = ref(-1)
const active = ref(0)
watch(() => typed.value?.query, () => { active.value = 0 })
watch(() => typed.value?.from ?? -1, (from) => { if (from !== dismissed.value) dismissed.value = -1 })

function what(c: Callable): string {
  if (c.kind === 'agent') return t('ourstate.names.agent', 'agent')
  if (c.kind === 'remote') return t('ourstate.names.remote', 'another registry')
  return t('ourstate.names.person', 'person')
}

const rows = computed<Row[]>(() => {
  const at = typed.value
  if (!at || at.from === dismissed.value) return []
  const q = at.query
  const done = q.trimEnd()
  // the name is written and a space follows it: there is nothing left to choose
  if (q !== done && (done.toLowerCase() === 'all' || people.value.some((c) => c.mention.toLowerCase() === done.toLowerCase()))) return []
  const hits: Row[] = matchNames(people.value, q).map((c) => ({ key: c.key, name: c.name, mention: c.mention, what: what(c), member: byKey.value.get(c.key) ?? null }))
  if (hits.length || 'all'.startsWith(q.toLowerCase())) {
    hits.push({ key: 'all', name: 'all', mention: 'all', member: null,
      what: props.owner ? t('ourstate.names.allOwner', 'everybody here') : t('ourstate.names.all', 'everybody who listens here') })
  }
  return hits
})

/* ── the name without its @ ── */
const closed = ref(new Set<string>())
watch(() => !props.text.trim(), (empty) => { if (empty) closed.value = new Set() })
watch(() => props.members, () => { closed.value = new Set() })
const offer = computed(() => (rows.value.length || props.members.length <= 2 ? null : nameWithoutAt(props.text, people.value, closed.value)))
/* The list and the offer lie over the thread, above the box: in the flow they would push the box and Send under a phone's
   keyboard. The list is no taller than what is there above the box, or its first name would go under the headers. */
const listEl = ref<HTMLElement | null>(null)
const room = ref(0)
function fit() {
  const box = listEl.value?.offsetParent as HTMLElement | null | undefined
  const root = listEl.value?.closest('.ost')
  if (box && root) room.value = Math.round(Math.max(96, Math.min(344, box.getBoundingClientRect().top - root.getBoundingClientRect().top - 8)))
}
watch(rows, () => { void nextTick(fit) })

function pick(row: Row) {
  const at = typed.value
  if (at) emit('replace', withMention(props.text, Math.min(props.caret, props.text.length), at.from, row.mention))
}
function addName() {
  const hit = offer.value
  if (!hit) return
  const text = addAt(props.text, hit)
  // a caret after the name moves with what was put in before it
  const caret = props.caret > hit.at ? props.caret + text.length - props.text.length : props.caret
  emit('replace', { text, caret: Math.min(Math.max(caret, 0), text.length) })
}
function closeOffer() {
  if (offer.value) closed.value = new Set([...closed.value, offer.value.who.key])
}

/** The box hands its keys here first: true where the list used one. */
function onKey(e: KeyboardEvent): boolean {
  const n = rows.value.length
  if (!n || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return false
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') active.value = (active.value + (e.key === 'ArrowDown' ? 1 : n - 1)) % n
  else if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) pick(rows.value[Math.min(active.value, n - 1)])
  else if (e.key === 'Escape') dismissed.value = typed.value?.from ?? -1
  else return false
  e.preventDefault()
  e.stopPropagation()
  return true
}
defineExpose({ onKey })
</script>

<template>
  <div v-if="rows.length" ref="listEl" class="ost-names" :style="room ? { maxHeight: `${room}px` } : undefined" data-testid="ost-names" role="listbox"
       :aria-label="t('ourstate.names.list', 'Who to call')">
    <!-- mousedown is kept from the box, so the keyboard of a phone stays up -->
    <button v-for="(r, i) in rows" :key="r.key" type="button" role="option" class="ost-name" :class="{ on: i === active }"
            :aria-selected="i === active ? 'true' : 'false'" :data-testid="`ost-name-${r.key}`" @mousedown.prevent @click="pick(r)">
      <OurStateIdentity v-if="r.member" :ptype="r.member.ptype || 'developer'" :pid="memberPid(r.member)" :fallback-name="r.name"
                        :stated-identity="r.member.identity || null" size="xs" class="ost-name-face" />
      <span v-else class="ost-name-face ost-name-at" aria-hidden="true">@</span>
      <span class="ost-name-n">{{ r.name }}</span>
      <span class="ost-name-k">{{ r.what }}</span>
    </button>
  </div>
  <div v-else-if="offer" class="ost-call" data-testid="ost-call">
    <span class="ost-call-q">{{ tp('ourstate.names.call', 'Call {name}?', { name: offer.who.name }) }}</span>
    <button type="button" class="ost-call-btn" data-testid="ost-call-add" @mousedown.prevent @click="addName">@{{ offer.who.mention }}</button>
    <button type="button" class="ost-call-x" data-testid="ost-call-close" :aria-label="t('ourstate.names.notNow', 'Not now')"
            @mousedown.prevent @click="closeOffer"><Icon name="mdi:close" /></button>
  </div>
</template>

<style scoped>
.ost-names, .ost-call { position: absolute; left: 0; right: 0; bottom: 100%; margin-bottom: 4px; z-index: 6; border: 1px solid var(--nc-border, rgba(255,255,255,.18)); border-radius: 12px; background: var(--nc-elevated, #181f2e); }
.ost-names { max-height: min(344px, 45dvh); overflow-y: auto; }
.ost-name { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 48px; padding: 4px 12px; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.ost-name + .ost-name { border-top: 1px solid var(--nc-border, rgba(255,255,255,.18)); }
.ost-name.on, .ost-name:hover { background: rgba(0,210,210,.12); }
.ost-name-face { flex: none; }
.ost-name-at { width: 24px; height: 24px; border-radius: 999px; display: grid; place-items: center; background: rgba(128,128,128,.24); font-weight: 700; }
.ost-name-n { min-width: 0; overflow-wrap: anywhere; font-weight: 600; }
.ost-name-k { margin-left: auto; flex: none; max-width: 45%; font-size: .8125rem; color: #a9b3c1; text-align: right; }
.ost-call { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 4px 4px 4px 12px; font-size: .875rem; }
.ost-call-q { min-width: 0; overflow-wrap: anywhere; }
.ost-call-btn { min-height: 44px; max-width: 100%; padding: 0 14px; border: 1px solid var(--nc-primary, #00d2d2); border-radius: 999px; background: none; color: var(--nc-primary, #00d2d2); font: inherit; overflow-wrap: anywhere; cursor: pointer; }
.ost-call-x { margin-left: auto; width: 44px; height: 44px; display: grid; place-items: center; border: 0; background: none; color: #a9b3c1; cursor: pointer; }
</style>
