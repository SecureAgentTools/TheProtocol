<script setup lang="ts">
/**
 * The new recovery keys a password change answers, on top of the page until the person says they saved them (V0691 90-KY).
 * Mounted once, at the root: the page that changed the password may be left in the meantime.
 */
import { computed, ref } from 'vue'
import { handover, recoveryKeysSaved } from '@/composables/useRecoveryKeysHandover'
import { useFocusTrap } from '@/composables/useFocusTrap'
import { useI18n } from '@/composables/useI18n'
import RecoveryKeys from '@/components/auth/RecoveryKeys.vue'

const { t } = useI18n()
const card = ref<HTMLElement | null>(null)
useFocusTrap(card, { activeWhen: computed(() => handover.value !== null) })   // the keyboard stays in the box
</script>

<template>
  <div v-if="handover" class="rkh-backdrop">
    <div ref="card" class="rkh-card" role="dialog" aria-modal="true" aria-labelledby="rkh-title" tabindex="-1">
      <h2 id="rkh-title" class="rkh-title">{{ t('recoveryKeys.newTitle', 'Your new recovery keys') }}</h2>
      <p class="rkh-lede">{{ t('recoveryKeys.earlierEnded', 'Your earlier recovery keys no longer work.') }}</p>
      <RecoveryKeys :keys="handover.keys" :email="handover.email" />
      <button type="button" class="rkh-saved" data-testid="recovery-saved" @click="recoveryKeysSaved">
        {{ t('recoveryKeys.saved', 'I have saved them') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.rkh-backdrop {
  position: fixed; inset: 0; z-index: 10090; display: flex; align-items: flex-start; justify-content: center;
  padding: 16px; overflow-y: auto; background: rgba(4, 8, 14, 0.86);
}
.rkh-card {
  width: 100%; max-width: 440px; margin: auto; display: flex; flex-direction: column; gap: 12px; padding: 22px;
  background: var(--nc-surface, #0a0d16); border: 1px solid var(--nc-border, rgba(0, 210, 210, 0.18)); border-radius: 10px;
}
.rkh-title { font-size: 19px; margin: 0; color: var(--nc-text, #e8eaed); }
.rkh-lede { font-size: 13px; line-height: 1.55; margin: 0; color: var(--nc-text-muted); }
.rkh-saved {
  width: 100%; padding: 10px; border-radius: 6px; font-size: 14px; cursor: pointer; background: transparent;
  color: var(--nc-primary, #00d2d2); border: 1px solid var(--nc-primary, rgba(0, 210, 210, 0.5));
}
</style>
