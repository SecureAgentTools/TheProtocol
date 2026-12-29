<!-- V0690 90-GD: the one question before an act on the desk, where the button was pressed: what will happen, the act in words, and the way back.
     The words come from services/guild/askWords, as on the phone. -->
<template>
  <div class="ask" role="group" :aria-labelledby="`${prefix}-question`" :data-testid="`${prefix}-ask`">
    <p :id="`${prefix}-question`" class="ask-q" :data-testid="`${prefix}-question`">{{ question }}</p>
    <div class="ask-acts">
      <button type="button" class="ask-btn ask-yes" :data-testid="`${prefix}-ask-yes`" :disabled="busy" @click="emit('yes')">{{ yes }}</button>
      <button type="button" class="ask-btn" :data-testid="`${prefix}-ask-back`" :disabled="busy" @click="emit('back')">{{ t('guildNet.back', 'Back') }}</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'

defineProps<{ prefix: string; question: string; yes: string; busy?: boolean }>()
const emit = defineEmits<{ (e: 'yes'): void; (e: 'back'): void }>()
const { t } = useI18n()
</script>

<style scoped>
.ask { border: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .45); border-radius: 4px; padding: 10px 12px; margin: 8px 0; }
.ask-q { margin: 0 0 8px; }
.ask-acts { display: flex; flex-wrap: wrap; gap: 8px; }
.ask-btn { min-height: 34px; padding: 6px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.ask-btn:disabled { opacity: .5; cursor: default; }
.ask-yes { border-color: var(--nc-primary, #00d2d2); background: rgba(var(--nc-primary-rgb, 0, 210, 210), .14); }
</style>
