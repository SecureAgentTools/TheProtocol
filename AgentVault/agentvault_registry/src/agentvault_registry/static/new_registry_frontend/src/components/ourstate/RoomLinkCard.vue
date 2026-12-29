<!--
  V0690 90-RM (C1): what a room's link opens, before anything happens: the room's name, topic, owner and how many are in it,
  and one press to join. The registry answers both; an unknown, used, run out or taken back link answers the same words.
-->
<template>
  <section class="rlc" data-testid="room-link-card" aria-live="polite">
    <template v-if="room">
      <h3 class="rlc-title">{{ room.title }}</h3>
      <p v-if="room.topic" class="rlc-topic">{{ room.topic }}</p>
      <p class="rlc-note">
        <span v-if="room.owner">{{ tp('ourstate.rooms.link.owner', 'Owner: {name}', { name: room.owner }) }} · </span>
        <span>{{ tp('ourstate.rooms.link.members', 'Members: {n}', { n: room.members }) }}</span>
      </p>
      <p v-if="room.in_room" class="rlc-note" data-testid="room-link-in">{{ t('ourstate.rooms.link.inRoom', 'You are in this room already. It is in your list.') }}</p>
      <p v-if="error" class="rlc-error" data-testid="room-link-error">{{ error }}</p>
    </template>
    <p v-else-if="error" class="rlc-error" data-testid="room-link-dead">{{ error }}</p>
    <p v-else class="rlc-note">{{ t('common.loading', 'Loading…') }}</p>
    <div class="rlc-row">
      <button v-if="room && !room.in_room" type="button" class="rlc-go" :disabled="busy" data-testid="room-link-join" @click="join">
        {{ t('ourstate.rooms.link.join', 'Join this room') }}</button>
      <button type="button" class="rlc-btn" data-testid="room-link-close" @click="emit('close')">{{ t('common.close', 'Close') }}</button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { chatApi } from '@/services/api/chat'
import type { RoomLink } from '@/services/chat/rooms'
import { useI18n } from '@/composables/useI18n'

interface Seen { title: string; topic: string | null; owner: string | null; members: number; in_room: boolean }

const props = defineProps<{ token: string; link: RoomLink }>()
const emit = defineEmits<{ (e: 'opened', conversationId: string): void; (e: 'close'): void }>()
const { t, tp } = useI18n()

const room = ref<Seen | null>(null)
const error = ref('')
const busy = ref(false)
let asked = 0

const words = (e: any) => e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')

async function look() {
  const mine = ++asked
  room.value = null; error.value = ''
  if (!props.token) return
  try {
    const r = await chatApi.lookRoomLink(props.token, props.link.secret, props.link.host || undefined)
    if (mine === asked) room.value = r
  } catch (e: any) {
    if (mine === asked) error.value = words(e)
  }
}

async function join() {
  busy.value = true
  error.value = ''
  try {
    const r = await chatApi.joinByRoomLink(props.token, props.link.secret, props.link.host || undefined)
    emit('opened', r.conversation_id)
  } catch (e: any) {
    error.value = words(e)
  } finally {
    busy.value = false
  }
}

watch(() => [props.token, props.link.secret, props.link.host], look, { immediate: true })
</script>

<style scoped>
.rlc { display: flex; flex-direction: column; gap: .35rem; margin: .5rem 0; padding: .7rem .8rem; border: 1px solid var(--nc-primary, #00d2d2); border-radius: .7rem; min-width: 0; }
.rlc-title { margin: 0; font-size: 1rem; overflow-wrap: anywhere; }
.rlc-topic { margin: 0; font-size: .86rem; overflow-wrap: anywhere; }
.rlc-note { margin: 0; color: #8b96a5; font-size: .8rem; }
.rlc-error { margin: 0; color: #f08a8a; font-size: .82rem; }
.rlc-row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
.rlc-go { min-height: 40px; padding: 0 16px; border-radius: 10px; border: 1px solid transparent; background: var(--primary-color, #4fd8c4); color: #06211d; font-weight: 600; cursor: pointer; }
.rlc-go:disabled { opacity: .5; cursor: default; }
.rlc-btn { min-height: 40px; padding: 0 14px; border-radius: 10px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
</style>
