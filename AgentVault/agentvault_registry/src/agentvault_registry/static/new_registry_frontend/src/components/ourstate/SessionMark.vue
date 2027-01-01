<!-- V0692 92-SP3: the mark of a session's state, drawn by shape as well as colour. Silent: the words stand beside it. -->
<template>
  <svg class="smk" :data-mark="state" :width="size" :height="size" viewBox="0 0 14 14" aria-hidden="true" focusable="false">
    <template v-if="state === 'works' || state === 'closing'">
      <circle cx="7" cy="7" r="6.4" fill="currentColor" opacity=".22" /><circle cx="7" cy="7" r="3.8" fill="currentColor" />
    </template>
    <circle v-else-if="state === 'idle'" cx="7" cy="7" r="4.2" fill="none" stroke="currentColor" stroke-width="1.6" />
    <template v-else-if="state === 'waits'">
      <path d="M7 0 L14 7 L7 14 L0 7Z" fill="currentColor" /><path d="M7 3.6V7.8M7 9.4V10.8" stroke="#1a1206" stroke-width="1.7" />
    </template>
    <template v-else-if="state === 'opening' || state === 'held'">
      <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.4" />
      <path d="M7 2.4A4.6 4.6 0 0 1 7 11.6Z" fill="currentColor" />
    </template>
    <rect v-else-if="state === 'stopped'" x="2.5" y="2.5" width="9" height="9" fill="currentColor" />
    <text v-else-if="state === 'old'" x="7" y="11.5" text-anchor="middle" font-size="13" font-weight="700" fill="currentColor">?</text>
    <path v-else d="M2.5 7H11.5" stroke="currentColor" stroke-width="1.8" />
  </svg>
</template>

<script setup lang="ts">
import type { KeeperState, RowState } from '@/services/chat/sessionsView'

withDefaults(defineProps<{ state: RowState | KeeperState; size?: number }>(), { size: 13 })
</script>

<style scoped>
.smk { flex: none; color: #9aa3b0; }
.smk[data-mark="works"], .smk[data-mark="closing"] { color: var(--nc-primary, #00d2d2); }
.smk[data-mark="waits"], .smk[data-mark="old"] { color: var(--nc-warn, #ff9500); }
.smk[data-mark="opening"], .smk[data-mark="held"] { color: #c4a7ff; }
.smk[data-mark="closed"] { color: #6b7585; }
.smk[data-mark="stopped"] { color: var(--nc-danger, #ff3366); }
</style>
