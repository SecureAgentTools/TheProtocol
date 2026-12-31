<script setup lang="ts">
/**
 * 91-CO: what can be done with one line, under a finger: each action a whole row. It only names the actions and says which
 * one was pressed; what an action does, and whether it is offered at all, stays the thread's.
 */
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useFocusTrap } from '@/composables/useFocusTrap'
import Icon from '@/components/Icon.vue'
import type { LineAction } from '@/services/chat/lineActions'

const props = defineProps<{
  /** what stands at the head of the sheet: whose line, and its first words */
  title: string
  actions: LineAction[]
}>()
const emit = defineEmits<{ pick: [string]; close: [] }>()
const { t } = useI18n()

const sheetEl = ref<HTMLElement | null>(null)
useFocusTrap(sheetEl, { activeWhen: computed(() => !!props.actions.length) })
/* a press that began on the line (the long one) and ends here closes nothing */
const downOnVeil = ref(false)
</script>

<template>
  <Teleport to="body">
    <div class="ols-veil" data-testid="ost-line-veil" @pointerdown.self="downOnVeil = true" @click.self="downOnVeil && emit('close')">
      <div ref="sheetEl" class="ols" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1" data-testid="ost-line-sheet"
           @keydown.escape.stop="emit('close')">
        <p class="ols-head">{{ title }}</p>
        <button v-for="a in actions" :key="a.key" type="button" class="ols-row" :class="{ bad: a.bad, apart: a.apart }"
                :data-testid="`ost-line-${a.key}`" @click="emit('pick', a.key)">
          <Icon :name="a.icon" class="ols-icon" />
          <span class="ols-words"><span>{{ a.label }}</span><span v-if="a.says" class="ols-says">{{ a.says }}</span></span>
        </button>
        <button type="button" class="ols-row apart" data-testid="ost-line-cancel" @click="emit('close')">
          <Icon name="mdi:close" class="ols-icon" />
          <span class="ols-words"><span>{{ t('common.cancel', 'Cancel') }}</span></span>
        </button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.ols-veil { position: fixed; inset: 0; z-index: 10500; display: flex; align-items: flex-end; justify-content: center; background: rgba(0,0,0,.55); }
.ols { width: 100%; max-width: 480px; max-height: 82dvh; overflow-y: auto; padding: 8px 0 calc(10px + env(safe-area-inset-bottom)); border-radius: 16px 16px 0 0; background: var(--nc-elevated, #181f2e); color: var(--text-primary, #e8eaed); }
.ols-head { margin: 0; padding: 4px 18px 8px; font-size: .8125rem; color: #a9b3c1; border-bottom: 1px solid var(--nc-border, rgba(255,255,255,.18)); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ols-row { display: flex; align-items: center; gap: 14px; width: 100%; min-height: 50px; padding: 4px 18px; border: 0; background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.ols-row:hover, .ols-row:focus-visible { background: rgba(128,128,128,.16); }
.ols-row.apart { border-top: 1px solid var(--nc-border, rgba(255,255,255,.18)); }
.ols-row.bad { color: var(--error-color, #ff6b8b); }
.ols-icon { flex: none; width: 20px; height: 20px; }
.ols-words { display: flex; flex-direction: column; min-width: 0; }
.ols-says { font-size: .8125rem; color: #a9b3c1; }
</style>
