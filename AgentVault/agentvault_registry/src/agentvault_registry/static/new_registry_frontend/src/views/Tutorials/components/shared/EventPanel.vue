<script setup lang="ts">
// V0683 83-TU: no console streams the tutorial sandbox's ledger (the steps run on a sandbox this registry calls through its
// execute route), so the panel says what it cannot show instead of dialling a websocket path nothing serves
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'

defineProps<{
  visible: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const { t } = useI18n()
</script>

<template>
  <transition name="slide-panel">
    <div
      v-if="visible"
      class="w-80 shrink-0 border-l border-gray-700/50 bg-gray-950/80 flex flex-col h-full"
      data-testid="tutorial-events"
    >
      <div class="flex items-center justify-between px-3 py-2.5 border-b border-gray-700/40">
        <span class="text-sm font-semibold text-gray-200"><Icon name="mdi:lightning-bolt" /> Live Events</span>
        <button type="button" @click="emit('close')" class="text-gray-500 hover:text-gray-300 text-xs px-1" aria-label="Close">✕</button>
      </div>
      <p class="px-3 py-3 text-xs text-gray-400">
        {{ t('tutorialRunner.liveEventsNone', "Live events are not shown here: this console does not stream the tutorial sandbox's ledger. Each step shows the answer it got.") }}
      </p>
    </div>
  </transition>
</template>

<style scoped>
.slide-panel-enter-active,
.slide-panel-leave-active {
  transition: all 0.2s ease;
}
.slide-panel-enter-from,
.slide-panel-leave-to {
  transform: translateX(100%);
  opacity: 0;
}
</style>
