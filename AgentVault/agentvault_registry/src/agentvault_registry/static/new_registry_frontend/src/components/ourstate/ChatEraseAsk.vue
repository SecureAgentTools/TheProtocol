<script setup lang="ts">
/* 90-ER (V0690): the question before a line is erased for good: what it does and what it cannot do, the reason (one of
   five, picked), and the press. The thread sends it (services/chat/erase.ts). 91-CO: a message made of several parts (the
   words and each file) lists them, all ticked; one reason goes for what stays ticked. */
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { ERASE_REASONS, REASON_KEYS } from '@/services/chat/erase'

const props = defineProps<{ seq: number | string; days: number; busy: boolean; error: string; canTakeBack: boolean
  parts?: Array<{ id: string; label: string }>; stopping?: boolean }>()
const emit = defineEmits<{ confirm: [reason: string, ids?: string[]]; keep: []; takeBack: [] }>()
const { t, tp } = useI18n()
const reason = ref('')
const several = computed(() => (props.parts?.length || 0) > 1)
const ticked = ref<string[]>((props.parts || []).map((p) => p.id))
function go() {
  if (several.value) emit('confirm', reason.value, [...ticked.value])
  else emit('confirm', reason.value)
}
</script>

<template>
  <div class="ost-erase" role="alertdialog" :aria-labelledby="`ost-erase-say-${props.seq}`" :data-testid="`ost-erase-ask-${props.seq}`">
    <p :id="`ost-erase-say-${props.seq}`" class="ost-erase-say">
      {{ props.days > 0
        ? tp('ourstate.erase.sentenceDays', 'This wipes the words here and on every registry that has them. It cannot call back a mail, a push or a webhook that has left, or undo what somebody has already read or copied, and backups keep the words until they run out, here after {days} days.', { days: props.days })
        : t('ourstate.erase.sentence', 'This wipes the words here and on every registry that has them. It cannot call back a mail, a push or a webhook that has left, or undo what somebody has already read or copied, and backups keep the words until they run out.') }}
    </p>
    <fieldset v-if="several" class="ost-erase-why" :disabled="props.busy" :data-testid="`ost-erase-what-${props.seq}`">
      <legend>{{ t('ourstate.erase.what', 'What to erase') }}</legend>
      <label v-for="p in props.parts" :key="p.id">
        <input v-model="ticked" type="checkbox" :value="p.id" :data-testid="`ost-erase-part-${p.id}`" />
        <span class="ost-erase-name">{{ p.label }}</span>
      </label>
    </fieldset>
    <fieldset class="ost-erase-why" :disabled="props.busy">
      <legend>{{ t('ourstate.erase.why', 'Why') }}</legend>
      <label v-for="r in ERASE_REASONS" :key="r">
        <input v-model="reason" type="radio" :name="`ost-erase-${props.seq}`" :value="r" :data-testid="`ost-erase-${r}-${props.seq}`" />
        <span class="ost-erase-word">{{ t(REASON_KEYS[r][0], REASON_KEYS[r][1]) }}</span>
      </label>
    </fieldset>
    <div class="ost-erase-go">
      <button type="button" class="ost-erase-btn" :data-testid="`ost-erase-keep-${props.seq}`" :disabled="props.stopping" @click="emit('keep')">{{ t('ourstate.thread.deleteKeep', 'Keep it') }}</button>
      <button type="button" class="ost-erase-btn primary" :disabled="!reason || props.busy || (several && !ticked.length)" :data-testid="`ost-erase-yes-${props.seq}`" @click="go">{{ t('ourstate.erase.confirm', 'Erase for good') }}</button>
    </div>
    <div v-if="props.error" class="ost-erase-err" role="alert">
      <span>{{ props.error }}</span>
      <button v-if="props.canTakeBack" type="button" class="ost-erase-btn" :data-testid="`ost-erase-takeback-${props.seq}`" @click="emit('takeBack')">{{ t('ourstate.erase.takeBack', 'Take it back instead') }}</button>
    </div>
  </div>
</template>

<style scoped>
.ost-erase { display: grid; gap: 8px; margin-top: 6px; font-size: .84rem; max-width: 34rem; }
.ost-erase-say { margin: 0; }
.ost-erase-why { border: none; margin: 0; padding: 0; display: grid; gap: 2px; }
.ost-erase-why legend { font-weight: 600; padding: 0 0 2px; }
.ost-erase-why label { display: flex; align-items: center; gap: 8px; min-height: 32px; cursor: pointer; }
.ost-erase-word { display: inline-block; }
.ost-erase-word::first-letter { text-transform: uppercase; }
.ost-erase-name { min-width: 0; overflow-wrap: anywhere; }
.ost-erase-go { display: flex; flex-wrap: wrap; gap: 8px; }
.ost-erase-btn { min-height: 36px; padding: 0 12px; border-radius: 8px; border: 1px solid var(--nc-border, rgba(255,255,255,.3)); background: none; color: inherit; font: inherit; font-size: .8rem; cursor: pointer; }
.ost-erase-btn.primary { border-color: var(--nc-primary, #00d2d2); color: var(--nc-primary, #00d2d2); }
.ost-erase-btn:disabled { opacity: .5; cursor: default; }
.ost-erase-err { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: .76rem; color: var(--warning-color, #f59e0b); }
</style>
