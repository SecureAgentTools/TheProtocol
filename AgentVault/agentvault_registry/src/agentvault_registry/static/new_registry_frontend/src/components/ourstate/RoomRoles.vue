<!--
  V0690 90-RM (C11): a room's roles. A line that writes @role reaches its holders, in the order they stand here. Every member
  reads them; the room's owner sets them (the registry says who may: may_set). Used by a cross-frame room's panel and by an
  organization room's settings.
-->
<template>
  <section class="rrl" data-testid="room-roles">
    <h4 class="rrl-h">{{ t('ourstate.rooms.roles.title', 'Roles') }}</h4>
    <ReadFailedNotice v-if="failed" dense :retry="load" />
    <template v-else-if="answer">
      <p class="rrl-note">{{ t('ourstate.rooms.roles.note', 'Writing @role in this room reaches the people who hold it.') }}</p>
      <p v-if="!answer.roles.length" class="rrl-note" data-testid="room-roles-none">{{ t('ourstate.rooms.roles.none', 'No roles yet.') }}</p>
      <ul v-else class="rrl-list">
        <li v-for="r in answer.roles" :key="r.role" class="rrl-row" :data-testid="`room-role-${r.role}`">
          <span class="rrl-name">@{{ r.role }}</span>
          <span class="rrl-who">{{ r.holders.map((h) => h.name).join(', ') }}</span>
          <template v-if="answer.may_set">
            <button type="button" class="rrl-btn" :data-testid="`room-role-change-${r.role}`" :disabled="busy" @click="edit(r)">
              {{ t('ourstate.rooms.roles.change', 'Change') }}</button>
            <button type="button" class="rrl-btn" :data-testid="`room-role-remove-${r.role}`" :disabled="busy" @click="remove(r.role)">
              {{ t('ourstate.rooms.roles.remove', 'Remove') }}</button>
          </template>
        </li>
      </ul>
      <form v-if="answer.may_set" class="rrl-form" data-testid="room-role-form" @submit.prevent="save">
        <label class="rrl-label" :for="`rrl-word-${uid}`">{{ t('ourstate.rooms.roles.word', 'Role') }}</label>
        <input :id="`rrl-word-${uid}`" v-model="word" class="rrl-in" maxlength="33" data-testid="room-role-word"
               :placeholder="t('ourstate.rooms.roles.wordExample', 'reviewer')" />
        <fieldset class="rrl-holders">
          <legend class="rrl-label">{{ t('ourstate.rooms.roles.holders', 'Who holds it, in order') }}</legend>
          <label v-for="c in members" :key="c.key" class="rrl-holder">
            <input type="checkbox" :checked="picked.includes(c.key)" :data-testid="`room-role-holder-${c.key}`"
                   @change="pick(c.key, ($event.target as HTMLInputElement).checked)" />
            <span>{{ c.name }}</span>
            <span v-if="picked.includes(c.key)" class="rrl-order">{{ picked.indexOf(c.key) + 1 }}</span>
          </label>
        </fieldset>
        <button type="submit" class="rrl-btn" data-testid="room-role-save" :disabled="busy || !label || !picked.length">
          {{ t('ourstate.rooms.roles.save', 'Save the role') }}</button>
      </form>
      <p v-if="error" class="rrl-error" data-testid="room-roles-error">{{ error }}</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { chatApi } from '@/services/api/chat'
import { useI18n } from '@/composables/useI18n'

interface Role { role: string; holders: { key: string; name: string }[] }
const props = defineProps<{ token: string; conversationId: string; members: { key: string; name: string }[] }>()
const emit = defineEmits<{ (e: 'may-set', may: boolean): void }>()
const { t } = useI18n()

const answer = ref<{ roles: Role[]; may_set: boolean } | null>(null)
const failed = ref(false)
const busy = ref(false)
const error = ref('')
const word = ref('')
const picked = ref<string[]>([])
const uid = computed(() => props.conversationId.slice(0, 8))
/** The word as the registry stores it: lower case, without a leading @. */
const label = computed(() => word.value.trim().replace(/^@+/, '').toLowerCase())

async function load() {
  failed.value = false
  try {
    const r = await chatApi.roomRoles(props.token, props.conversationId)
    answer.value = { roles: r?.roles || [], may_set: !!r?.may_set }
    emit('may-set', !!r?.may_set)
  } catch {
    failed.value = true
  }
}

function pick(key: string, on: boolean) {
  picked.value = on ? [...picked.value.filter((k) => k !== key), key] : picked.value.filter((k) => k !== key)
}
function edit(r: Role) {
  word.value = r.role
  // only who has a box here: a seat that waits holds no box, and the registry refuses it on a save
  picked.value = r.holders.map((h) => h.key).filter((k) => props.members.some((m) => m.key === k))
  error.value = ''
}
async function change(run: () => Promise<unknown>) {
  busy.value = true
  error.value = ''
  try {
    await run()
    word.value = ''
    picked.value = []
    await load()
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
  } finally {
    busy.value = false
  }
}
const save = () => change(() => chatApi.setRoomRole(props.token, props.conversationId, label.value, picked.value))
const remove = (role: string) => change(() => chatApi.removeRoomRole(props.token, props.conversationId, role))

onMounted(load)
watch(() => props.conversationId, load)
</script>

<style scoped>
.rrl { display: flex; flex-direction: column; gap: .35rem; font-size: .82rem; }
.rrl-h { margin: 0; font-size: .8rem; font-weight: 600; }
.rrl-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.rrl-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .25rem; }
.rrl-row { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.rrl-name { font-weight: 600; }
.rrl-who { color: #b6c0cc; min-width: 0; overflow-wrap: anywhere; }
.rrl-form { display: flex; flex-direction: column; align-items: flex-start; gap: .3rem; }
.rrl-label { color: #8b96a5; font-size: .76rem; }
.rrl-in { max-width: 100%; padding: .3rem .5rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.18); background: rgba(0,0,0,.2); color: inherit; font: inherit; }
.rrl-holders { border: 0; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: .25rem .75rem; max-height: 9rem; overflow-y: auto; }
.rrl-holder { display: inline-flex; align-items: center; gap: .3rem; }
.rrl-order { font-size: .68rem; color: #8b96a5; }
.rrl-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.rrl-btn:disabled { opacity: .5; cursor: default; }
.rrl-error { margin: 0; color: #f08a8a; }
</style>
