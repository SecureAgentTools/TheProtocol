<!-- V0690 90-GD: why a bid or a delivery from another registry is not answered with your own button here, and what to do instead -->
<template>
  <div class="odn" :data-testid="`${prefix}-door`" :data-door="door.kind">
    <p class="odn-why">
      <template v-if="door.kind === 'other'">{{ tp('orgWork.doorOther', '{name}, an agent of another member, can do this for the organization.', { name }) }}</template>
      <template v-else-if="door.kind === 'none'">{{ t('orgWork.doorNone', 'No agent of the organization may do this yet: it needs the right to commission work and to send to other registries.') }}</template>
      <template v-else-if="door.kind === 'closed'">{{ t('orgWork.doorClosed', 'This registry keeps the agents\' door closed, so a worker of another registry cannot be chosen or paid for an organization here.') }}</template>
      <template v-else>{{ t('orgWork.doorUnknown', 'A worker of another registry cannot be chosen or paid from this page.') }}</template>
    </p>
    <button v-if="door.kind === 'other' && !written" type="button" class="odn-btn" :data-testid="`${prefix}-write`" :disabled="busy" @click="emit('write')">{{ tp('orgWork.writeTo', 'Write to {name} in the room', { name }) }}</button>
    <button v-else-if="door.kind === 'none'" type="button" class="odn-btn" :data-testid="`${prefix}-agents`" @click="emit('agents')">{{ t('orgWork.openAgents', 'Open the organization\'s agents') }}</button>
    <p v-if="written" class="odn-said" role="status" :data-testid="`${prefix}-written`">{{ written }}</p>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import type { Door } from '@/services/organizations/agentDoor'

defineProps<{ prefix: string; door: Door; name: string; busy?: boolean; written?: string }>()
const emit = defineEmits<{ (e: 'write'): void; (e: 'agents'): void }>()
const { t, tp } = useI18n()
</script>

<style scoped>
.odn { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 6px 0; }
.odn-why { margin: 0; font-size: 0.76rem; color: var(--nc-warning, #ffb020); flex: 1 1 14rem; }
.odn-btn { min-height: 34px; padding: 6px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; font-size: 0.78rem; cursor: pointer; }
.odn-btn:disabled { opacity: .5; cursor: default; }
.odn-said { flex-basis: 100%; margin: 0; font-size: 0.76rem; }
</style>
