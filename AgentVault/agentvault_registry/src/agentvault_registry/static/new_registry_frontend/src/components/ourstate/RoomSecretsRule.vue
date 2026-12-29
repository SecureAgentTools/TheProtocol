<!--
  V0690 90-RM (C11): the room rule "no secrets" (V0678 77-L7), with its control for a room made before it was on by itself.
  Switching it on is one press; switching it off asks once. The room's owner switches it; every member reads it.
-->
<template>
  <section class="rsr" data-testid="room-secrets">
    <p class="rsr-note" data-testid="room-secrets-state">{{ on
      ? t('ourstate.rooms.secrets.on', 'This room refuses text that looks like a key or a password.')
      : t('ourstate.rooms.secrets.off', 'This room accepts any text, keys and passwords too.') }}</p>
    <template v-if="maySet">
      <button v-if="!on" type="button" class="rsr-btn" data-testid="room-secrets-on" :disabled="busy" @click="set(true)">
        {{ t('ourstate.rooms.secrets.switchOn', 'Refuse keys and passwords') }}</button>
      <button v-else-if="!asking" type="button" class="rsr-btn" data-testid="room-secrets-off" :disabled="busy" @click="asking = true">
        {{ t('ourstate.rooms.secrets.switchOff', 'Allow them again') }}</button>
      <div v-else class="rsr-confirm" role="group" data-testid="room-secrets-confirm">
        <span>{{ t('ourstate.rooms.secrets.ask', 'Lines that look like a key or a password will be accepted again. Switch it off?') }}</span>
        <button type="button" class="rsr-btn" data-testid="room-secrets-yes" :disabled="busy" @click="set(false)">
          {{ t('ourstate.rooms.secrets.yes', 'Switch it off') }}</button>
        <button type="button" class="rsr-btn" data-testid="room-secrets-keep" :disabled="busy" @click="asking = false">
          {{ t('ourstate.rooms.secrets.keep', 'Keep it on') }}</button>
      </div>
    </template>
    <p v-if="error" class="rsr-error" data-testid="room-secrets-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { chatApi } from '@/services/api/chat'
import { useI18n } from '@/composables/useI18n'

const props = defineProps<{ token: string; conversationId: string; on: boolean; maySet: boolean }>()
const emit = defineEmits<{ (e: 'changed', on: boolean): void }>()
const { t } = useI18n()

const busy = ref(false)
const asking = ref(false)
const error = ref('')
watch(() => [props.conversationId, props.on], () => { asking.value = false; error.value = '' })

async function set(on: boolean) {
  busy.value = true
  error.value = ''
  try {
    await chatApi.setSecretsRule(props.token, props.conversationId, on)
    asking.value = false
    emit('changed', on)
  } catch (e: any) {
    error.value = e?.detail || e?.message || t('ourstate.rooms.actFailed', 'That did not go through.')
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.rsr { display: flex; flex-direction: column; align-items: flex-start; gap: .3rem; font-size: .82rem; }
.rsr-note { margin: 0; color: #8b96a5; font-size: .76rem; }
.rsr-confirm { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; padding: .5rem .65rem; border: 1px solid rgba(255,255,255,.18); border-radius: .5rem; }
.rsr-btn { font-size: .74rem; padding: .1rem .45rem; border-radius: 6px; border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.rsr-btn:disabled { opacity: .5; cursor: default; }
.rsr-error { margin: 0; color: #f08a8a; }
</style>
