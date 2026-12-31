<!--
  91-IN: the Bridge's "Needs you" panel: the one list in the stage column, never over the rails (the live ledger stays in view).
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import WaitingList from '@/components/waiting/WaitingList.vue'
import { useI18n } from '@/composables/useI18n'
import { useFocusTrap } from '@/composables/useFocusTrap'
import { useEscapeClose } from '@/composables/useEscapeClose'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{ show: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const { t } = useI18n()
const auth = useAuthStore() as any
const trapEl = ref<HTMLElement | null>(null)
useFocusTrap(trapEl, { activeWhen: computed(() => props.show) })
useEscapeClose(() => props.show, () => emit('close'), () => true, () => trapEl.value)

const actingName = computed<string>(() => auth.activeAgent?.name
  || (auth.activeAgent?.did ? `${String(auth.activeAgent.did).slice(0, 22)}…` : ''))
</script>

<template>
  <div v-if="show" class="wp-wrap" data-testid="waiting-panel">
    <div class="wp-scrim" @click="emit('close')"></div>
    <section ref="trapEl" class="wp" role="dialog" aria-modal="true" :aria-label="t('bridge.attention.title', 'NEEDS YOU')">
      <header class="wp-hdr">
        <span class="wp-title">{{ t('bridge.attention.title', 'NEEDS YOU') }}</span>
        <span v-if="actingName" class="wp-actor">{{ t('bridge.attention.as', 'as') }}&#32;{{ actingName }}</span>
        <button type="button" class="wp-x" :title="t('common.close', 'Close')" :aria-label="t('common.close', 'Close')" @click="emit('close')">&times;</button>
      </header>
      <div class="wp-body"><WaitingList @opened="emit('close')" /></div>
    </section>
  </div>
</template>

<style scoped>
.wp-wrap { position: fixed; top: 0; bottom: 0; z-index: 12000; left: var(--brg-stage-l, 0px); right: var(--brg-stage-r, 0px);
  display: flex; align-items: flex-start; justify-content: center; padding: 3.2rem 1rem 1rem; }
.wp-scrim { position: absolute; inset: 0; background: rgba(3, 6, 10, 0.55); }
.wp { position: relative; width: min(46rem, 100%); max-height: 80vh; display: flex; flex-direction: column; border: 1px solid var(--nc-border);
  border-radius: 8px; background: var(--nc-elevated); box-shadow: var(--nc-shadow-lg); overflow: hidden; }
.wp-hdr { display: flex; align-items: center; gap: 0.6rem; padding: 0.6rem 0.8rem; border-bottom: 1px solid var(--nc-border); }
.wp-title { letter-spacing: 0.14em; font-size: 0.72rem; color: var(--nc-text-primary); }
.wp-actor { font-size: 0.68rem; color: var(--nc-text-muted); }
.wp-x { margin-left: auto; min-width: 32px; min-height: 32px; background: none; border: 0; color: var(--nc-text-secondary); font-size: 1.1rem; cursor: pointer; }
.wp-body { padding: 0.6rem 0.8rem 0.9rem; overflow-y: auto; min-height: 0; }
</style>
