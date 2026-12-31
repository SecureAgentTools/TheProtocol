<!--
  91-IN: the one line an old place keeps beside what it does of its own ("3 wait for you"), leading to the list. It reads and
  counts nothing: the number is the list's, read by the shell or the header around this page.
-->
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { waitingNumber } from '@/services/waiting/number'

const props = defineProps<{ inPocket?: boolean }>()
const { t, tp } = useI18n()
const n = computed(() => waitingNumber.value || 0)
const href = computed(() => (props.inPocket ? '#/pocket/needs-you' : '#/needs-you'))
</script>

<template>
  <p v-if="n > 0" class="waiting-line" data-testid="waiting-line">
    <a :href="href" data-testid="waiting-line-link">{{ n === 1 ? t('waiting.lineOne', '1 waits for you') : tp('waiting.line', '{n} wait for you', { n }) }}</a>
  </p>
</template>

<style scoped>
.waiting-line { margin: 0.5rem 0 0; font-size: 0.85rem; }
.waiting-line a { color: var(--nc-primary); min-height: 44px; display: inline-flex; align-items: center; }
</style>
