<template>
  <!-- V0669 T11 (findings 6 and 7 of V2's walk): on a phone the hosting line and the banners are ONE line that opens; on a wide pane the slot renders as it always did.
       Nothing is removed: the folded line says what is behind it, and the text is one tap away. -->
  <!-- something beside it (the room's status board): the same one line, its far end the other's; no row of its own -->
  <div v-if="folded && $slots.beside" class="ccf" data-testid="chrome-fold">
    <div class="ccf-row" data-testid="chrome-fold-row">
      <button type="button" class="ccf-sum ccf-btn" :aria-expanded="open ? 'true' : 'false'" data-testid="chrome-fold-toggle" @click="open = !open">
        <Icon name="mdi:information-outline" aria-hidden="true" />
        <span class="ccf-label">{{ label }}</span>
      </button>
      <span class="ccf-beside"><slot name="beside" /></span>
    </div>
    <div v-show="open" class="ccf-body" data-testid="chrome-fold-body"><slot /></div>
  </div>
  <details v-else-if="folded" class="ccf" data-testid="chrome-fold">
    <summary class="ccf-sum" data-testid="chrome-fold-toggle">
      <Icon name="mdi:information-outline" />
      <span class="ccf-label">{{ label }}</span>
    </summary>
    <div class="ccf-body" data-testid="chrome-fold-body"><slot /></div>
  </details>
  <div v-else class="ccf-open" data-testid="chrome-open"><slot /></div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import Icon from '@/components/Icon.vue'

defineProps<{ folded: boolean; label: string }>()
const open = ref(false)
</script>

<style scoped>
.ccf { border-bottom: 1px solid var(--border-color, rgba(128, 128, 128, .16)); }
.ccf-sum { display: flex; align-items: center; gap: 6px; padding: 5px 12px; min-height: 28px; font-size: .74rem; opacity: .7; cursor: pointer; list-style: none; }
.ccf-sum::-webkit-details-marker { display: none; }
.ccf-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.ccf-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ccf-btn { position: relative; min-width: 0; border: 0; background: none; color: inherit; font-family: inherit; text-align: left; }
.ccf-beside { flex: none; display: flex; padding-right: 12px; font-size: .74rem; }
@media (pointer: coarse) { .ccf-btn::after { content: ''; position: absolute; inset: -8px 0; } }
.ccf-body { display: flex; flex-direction: column; }
.ccf-open { display: contents; }   /* a wide pane: the wrapper adds no box, the slot lays out exactly as it did */
</style>
