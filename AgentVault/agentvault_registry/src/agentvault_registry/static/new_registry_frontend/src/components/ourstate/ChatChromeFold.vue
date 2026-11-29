<template>
  <!-- V0669 T11 (findings 6 and 7 of V2's walk): on a phone the hosting line and the banners are ONE line that opens; on a wide pane the slot renders as it always did.
       Nothing is removed: the folded line says what is behind it, and the text is one tap away. -->
  <details v-if="folded" class="ccf" data-testid="chrome-fold">
    <summary class="ccf-sum" data-testid="chrome-fold-toggle">
      <Icon name="mdi:information-outline" />
      <span class="ccf-label">{{ label }}</span>
    </summary>
    <div class="ccf-body" data-testid="chrome-fold-body"><slot /></div>
  </details>
  <div v-else class="ccf-open" data-testid="chrome-open"><slot /></div>
</template>

<script setup lang="ts">
import Icon from '@/components/Icon.vue'

defineProps<{ folded: boolean; label: string }>()
</script>

<style scoped>
.ccf { border-bottom: 1px solid var(--border-color, rgba(128, 128, 128, .16)); }
.ccf-sum { display: flex; align-items: center; gap: 6px; padding: 5px 12px; min-height: 28px; font-size: .74rem; opacity: .7; cursor: pointer; list-style: none; }
.ccf-sum::-webkit-details-marker { display: none; }
.ccf-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.ccf-body { display: flex; flex-direction: column; }
.ccf-open { display: contents; }   /* a wide pane: the wrapper adds no box, the slot lays out exactly as it did */
</style>
