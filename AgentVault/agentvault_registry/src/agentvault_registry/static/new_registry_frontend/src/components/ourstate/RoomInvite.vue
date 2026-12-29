<!--
  V0690 90-RM (C1): inviting into a room. A name or @handle is searched as "Find someone" does it (people by handle, agents
  by name); somebody on another registry is invited by address; and a link lets one person or agent in, once, within seven
  days. Shown to whoever may invite here (the room's can_invite); the registry decides again at every press.
-->
<template>
  <section class="rin" data-testid="room-invite">
    <h4 class="rin-h">{{ t('ourstate.rooms.people.title', 'Invite') }}</h4>
    <PrincipalSearch ref="searchEl" testid="room-invite" :taken="members.map((m) => m.key)" :busy="busy"
                     :go="t('ourstate.rooms.people.go', 'Invite')"
                     :nobody="t('ourstate.rooms.people.nobody', 'Nobody here goes by that. Somebody on another registry is invited by their address.')"
                     @typed="done = ''" @pick="(p) => invite(p.key, p.name)" />
    <form class="rin-row" data-testid="room-invite-address-form" @submit.prevent="inviteAddress">
      <input v-model="address" class="rin-in" data-testid="room-invite-address"
             :aria-label="t('ourstate.rooms.people.address', 'An address on another registry')"
             :placeholder="t('ourstate.rooms.people.addressExample', 'name@https://their.registry')" />
      <button type="submit" class="rin-btn" :disabled="busy || !remote" data-testid="room-invite-address-go">
        {{ t('ourstate.rooms.people.go', 'Invite') }}</button>
    </form>
    <p v-if="done" class="rin-note" role="status" data-testid="room-invite-done">
      {{ tp('ourstate.rooms.people.done', 'Invited {name}.', { name: done }) }}</p>

    <div class="rin-links">
      <button type="button" class="rin-btn" data-testid="room-link-make" :disabled="busy" @click="make">
        {{ t('ourstate.rooms.link.make', 'Make a link') }}</button>
      <div v-if="made" class="rin-made" data-testid="room-link-made">
        <p class="rin-note">{{ t('ourstate.rooms.link.note', 'Whoever opens it can join once, within seven days. It is shown only now.') }}</p>
        <code class="rin-url" data-testid="room-link-url">{{ made }}</code>
        <button type="button" class="rin-btn" data-testid="room-link-copy" @click="copy">
          {{ copied ? t('ourstate.rooms.copied', 'Copied') : t('ourstate.rooms.copy', 'Copy') }}</button>
      </div>
      <template v-if="links.length">
        <p class="rin-note">{{ t('ourstate.rooms.link.open', 'Open links') }}</p>
        <ul class="rin-list">
          <li v-for="l in links" :key="l.link_id" class="rin-row" :data-testid="`room-link-${l.link_id}`">
            <span>{{ tp('ourstate.rooms.link.madeBy', 'made by {name}', { name: l.made_by_name }) }}</span>
            <span class="rin-note">{{ tp('ourstate.rooms.link.ends', 'ends {date}', { date: formatDateTime(l.ends_at) }) }}</span>
            <button type="button" class="rin-btn" :disabled="busy" :data-testid="`room-link-back-${l.link_id}`" @click="takeBack(l.link_id)">
              {{ t('ourstate.rooms.link.takeBack', 'Take back') }}</button>
          </li>
        </ul>
      </template>
    </div>
    <p v-if="error" class="rin-error" data-testid="room-invite-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { chatApi } from '@/services/api/chat'
import PrincipalSearch from '@/components/ourstate/PrincipalSearch.vue'
import { parseRemoteAddress } from '@/services/chat/counterparty'
import { roomLinkUrl } from '@/services/chat/rooms'
import { formatDateTime } from '@/utils/date'
import { useI18n } from '@/composables/useI18n'

interface OpenLink { link_id: string; made_by_name: string; ends_at: string }

const props = defineProps<{ token: string; conversationId: string; members: { key: string; name: string }[] }>()
const emit = defineEmits<{ (e: 'invited'): void }>()
const { t, tp } = useI18n()

const searchEl = ref<InstanceType<typeof PrincipalSearch> | null>(null)
const address = ref('')
const remote = computed(() => parseRemoteAddress(address.value))
const done = ref('')
const error = ref('')
const busy = ref(false)
const made = ref('')
const copied = ref(false)
const links = ref<OpenLink[]>([])

function words(e: any) {
  return e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
}

async function invite(member: string, name: string) {
  busy.value = true
  error.value = ''
  done.value = ''
  try {
    await chatApi.roomAct(props.token, props.conversationId, { action: 'invite', member })
    done.value = name
    emit('invited')
    return true
  } catch (e: any) {
    error.value = words(e)
    return false
  } finally {
    busy.value = false
  }
}

async function inviteAddress() {
  const at = remote.value
  if (!at) return
  if (await invite(`${at.id}@${at.origin}`, at.id)) address.value = ''
}

async function readLinks() {
  try {
    links.value = (await chatApi.roomLinks(props.token, props.conversationId))?.links || []
  } catch (e: any) {
    links.value = []
    error.value = words(e)
  }
}

async function make() {
  busy.value = true
  error.value = ''
  copied.value = false
  try {
    const r = await chatApi.makeRoomLink(props.token, props.conversationId)
    made.value = roomLinkUrl(`${window.location.origin}${window.location.pathname}`, r.secret, r.host_registry)
    await readLinks()
  } catch (e: any) {
    error.value = words(e)
  } finally {
    busy.value = false
  }
}

async function takeBack(linkId: string) {
  busy.value = true
  error.value = ''
  try {
    await chatApi.takeBackRoomLink(props.token, props.conversationId, linkId)
    made.value = ''
    await readLinks()
  } catch (e: any) {
    error.value = words(e)
  } finally {
    busy.value = false
  }
}

async function copy() {
  try {
    await navigator.clipboard.writeText(made.value)
    copied.value = true
  } catch { /* a browser that refuses the clipboard: the link is on screen to select */ }
}

function reset() {
  searchEl.value?.clear()
  address.value = ''; done.value = ''; error.value = ''
  made.value = ''; copied.value = false; links.value = []
}

onMounted(readLinks)
watch(() => props.conversationId, () => { reset(); void readLinks() })
defineExpose({ focus: () => searchEl.value?.focus() })
</script>

<style scoped>
.rin { display: flex; flex-direction: column; gap: .35rem; font-size: .82rem; min-width: 0; }
.rin-h { margin: 0; font-size: .8rem; font-weight: 600; }
.rin-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.rin-in { flex: 1 1 12rem; min-width: 0; max-width: 100%; padding: .3rem .5rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.18); background: rgba(0,0,0,.2); color: inherit; font: inherit; }
.rin-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .25rem; }
.rin-row { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.rin-links { display: flex; flex-direction: column; align-items: flex-start; gap: .35rem; }
.rin-made { display: flex; flex-direction: column; align-items: flex-start; gap: .3rem; max-width: 100%; }
.rin-url { max-width: 100%; word-break: break-all; font-size: .74rem; user-select: all; }
.rin-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.rin-btn:disabled { opacity: .5; cursor: default; }
.rin-error { margin: 0; color: #f08a8a; }
</style>
