<!--
  V0690 90-RM (C11, C12): the controls a room's owner has on its host: its name and topic, who may invite, whether "Find
  someone" shows it, and handing it to a new owner, who says yes first. The registry decides every press.
-->
<template>
  <section class="roc" data-testid="room-owner-controls">
    <form class="roc-row" data-testid="room-name-form" @submit.prevent="act('title', undefined, name.trim())">
      <label class="roc-label" :for="`roc-name-${uid}`">{{ t('ourstate.rooms.title', 'Room name') }}</label>
      <input :id="`roc-name-${uid}`" v-model="name" class="roc-in" maxlength="160" data-testid="room-name" />
      <button type="submit" class="roc-btn" data-testid="room-name-save" :disabled="busy || !name.trim() || name.trim() === (info.title || '')">
        {{ t('ourstate.rooms.manage.save', 'Save') }}</button>
    </form>
    <form class="roc-row" data-testid="room-topic-form" @submit.prevent="act('topic', undefined, topic.trim())">
      <label class="roc-label" :for="`roc-topic-${uid}`">{{ t('ourstate.rooms.manage.topic', 'Topic') }}</label>
      <input :id="`roc-topic-${uid}`" v-model="topic" class="roc-in" maxlength="200" data-testid="room-topic" />
      <button type="submit" class="roc-btn" data-testid="room-topic-save" :disabled="busy || topic.trim() === (info.topic || '')">
        {{ t('ourstate.rooms.manage.save', 'Save') }}</button>
    </form>
    <div class="roc-row">
      <label class="roc-label" :for="`roc-who-${uid}`">{{ t('ourstate.rooms.manage.whoInvites', 'Who may invite') }}</label>
      <select :id="`roc-who-${uid}`" :key="`who-${tries}`" class="roc-in" :value="info.who_may_invite || 'operators'" :disabled="busy"
              data-testid="room-invite-rule" @change="act('invite_rule', undefined, ($event.target as HTMLSelectElement).value)">
        <option value="operators">{{ t('ourstate.rooms.manage.operators', 'The owner and moderators') }}</option>
        <option value="members">{{ t('ourstate.rooms.manage.everyMember', 'Every member') }}</option>
      </select>
    </div>
    <label v-if="info.join_rule !== 'invited'" class="roc-row roc-check">
      <input :key="`listed-${tries}`" type="checkbox" :checked="!!info.listed" :disabled="busy" data-testid="room-listed"
             @change="act('listed', undefined, ($event.target as HTMLInputElement).checked ? 'on' : 'off')" />
      <span>{{ t('ourstate.rooms.manage.listed', 'Show this room in "Find someone", with its name, topic, your name and how many are in it') }}</span>
    </label>
    <p v-else class="roc-note" data-testid="room-listed-never">
      {{ t('ourstate.rooms.manage.listedNever', 'A room by invitation is never shown in the search.') }}</p>

    <div v-if="info.offer" class="roc-row" data-testid="room-offer-open">
      <span>{{ tp('ourstate.rooms.offer.open', 'Offered to {name}, until {date}.', { name: info.offer.name || info.offer.key, date: formatDateTime(info.offer.until) }) }}</span>
      <button type="button" class="roc-btn" data-testid="room-offer-withdraw" :disabled="busy" @click="act('withdraw_offer')">
        {{ t('ourstate.rooms.offer.withdraw', 'Take the offer back') }}</button>
    </div>
    <div v-else-if="heirs.length" class="roc-row">
      <label class="roc-label" :for="`roc-heir-${uid}`">{{ t('ourstate.rooms.offer.newOwner', 'New owner') }}</label>
      <select :id="`roc-heir-${uid}`" v-model="heir" class="roc-in" data-testid="room-offer-to" :disabled="busy">
        <option value="">{{ t('ourstate.rooms.offer.choose', 'Choose a member') }}</option>
        <option v-for="m in heirs" :key="m.key" :value="m.key">{{ m.name }}</option>
      </select>
      <button type="button" class="roc-btn" data-testid="room-offer-go" :disabled="busy || !heir" @click="act('offer_owner', heir)">
        {{ t('ourstate.rooms.offer.go', 'Offer the room') }}</button>
      <p class="roc-note">{{ t('ourstate.rooms.offer.note', 'They decide. If they say yes, the room is theirs and you stay as a moderator.') }}</p>
    </div>
    <p v-if="error" class="roc-error" data-testid="room-owner-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { chatApi, type RoomAction } from '@/services/api/chat'
import type { RoomMember } from '@/services/chat/rooms'
import { formatDateTime } from '@/utils/date'
import { useI18n } from '@/composables/useI18n'

interface Info {
  title?: string | null
  topic?: string | null
  join_rule: string
  who_may_invite?: string | null
  listed?: boolean
  offer?: { key: string; name?: string | null; mine: boolean; until: string } | null
  members: RoomMember[]
}
const props = defineProps<{ token: string; conversationId: string; info: Info }>()
const emit = defineEmits<{ (e: 'changed', action: string): void }>()
const { t, tp } = useI18n()

const name = ref('')
const topic = ref('')
const heir = ref('')
const busy = ref(false)
const error = ref('')
const tries = ref(0)          // a refused choice: the control is drawn again with what the registry holds
const uid = computed(() => props.conversationId.slice(0, 8))
/** The room is offered to a member of this registry who is in it. */
const heirs = computed(() => props.info.members.filter((m) => m.state === 'active' && !m.remote && m.role !== 'owner'))

// The panel reads the room again after every act: one watch per stored value (a list of sources, so it fires only when one of
// them changed), each putting back its own field and no other
watch([() => props.conversationId, () => props.info.title], () => { name.value = props.info.title || '' }, { immediate: true })
watch([() => props.conversationId, () => props.info.topic], () => { topic.value = props.info.topic || '' }, { immediate: true })
watch(() => props.conversationId, () => { heir.value = ''; error.value = '' })

async function act(action: RoomAction, member?: string, value?: string) {
  busy.value = true
  error.value = ''
  try {
    await chatApi.roomAct(props.token, props.conversationId, { action, member, value })
    heir.value = ''
    emit('changed', action)
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
    tries.value++
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.roc { display: flex; flex-direction: column; gap: .4rem; font-size: .82rem; min-width: 0; }
.roc-row { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin: 0; }
.roc-check { flex-wrap: nowrap; align-items: flex-start; }
.roc-check input { flex: none; margin-top: .2rem; }
.roc-label { color: #8b96a5; font-size: .76rem; min-width: 6rem; }
.roc-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.roc-in { flex: 1 1 10rem; min-width: 0; max-width: 22rem; padding: .3rem .5rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.18); background: rgba(0,0,0,.2); color: inherit; font: inherit; }
.roc-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.roc-btn:disabled { opacity: .5; cursor: default; }
.roc-error { margin: 0; color: #f08a8a; }
</style>
