<!-- V0692 92-M4: the one question before an entry is erased in all its versions. -->
<script setup lang="ts">
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import { useI18n } from '@/composables/useI18n'

defineProps<{ show: boolean; busy?: boolean }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'confirm'): void }>()
const { t } = useI18n()
</script>

<template>
  <ConfirmActionModal
    :show="show" :busy="busy" tone="danger"
    :title="t('memory.erase.title', 'Erase this entry?')"
    :message="t('memory.erase.message', 'It is gone in all its versions and cannot be brought back.')"
    :confirm-text="t('memory.erase.yes', 'Yes, erase it')" :cancel-text="t('memory.cancel', 'Cancel')" :busy-text="t('memory.working', 'Working…')"
    @close="emit('close')" @confirm="emit('confirm')" />
</template>
