<!--
  91-IN: the desk header's door to the one list, with its number. The number is the list's: nothing is counted here, and
  none is shown while it is not known.
-->
<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { useWaitingStore } from '@/stores/waiting'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const store = useWaitingStore()
onMounted(() => store.start(1200))     // not before the first paint
onUnmounted(() => store.stop())

const n = computed(() => store.number || 0)
const here = computed(() => route.path === '/needs-you')
const label = computed(() => (n.value
  ? tp('waiting.buttonCount', 'Needs you: {n} waiting', { n: n.value })
  : t('waiting.page.title', 'Needs you')))
function go() { if (!here.value) router.push('/needs-you').catch(() => {}) }
</script>

<template>
  <button type="button" class="wb" :class="{ 'wb-on': here, 'wb-has': n > 0 }" :title="label" :aria-label="label"
          data-testid="waiting-button" data-tour="needs-you" @click="go">
    <Icon name="mdi:clipboard-check-multiple-outline" />
    <span v-if="n > 0" class="wb-n" data-testid="waiting-button-n" aria-hidden="true">{{ n > 99 ? '99+' : n }}</span>
  </button>
</template>

<style scoped>
.wb { position: relative; display: inline-flex; align-items: center; justify-content: center; min-width: 36px; min-height: 36px; padding: 0 8px;
  border: 1px solid rgba(var(--nc-primary-rgb), 0.18); border-radius: 6px; background: transparent; color: var(--nc-text-secondary); cursor: pointer; }
.wb:hover, .wb-on { color: var(--nc-primary); border-color: var(--nc-primary); }
.wb-has { color: var(--nc-text-primary); }
.wb-n { position: absolute; top: -6px; right: -6px; min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--nc-primary);
  color: var(--nc-void); font-size: 0.64rem; font-weight: 800; display: inline-grid; place-items: center; font-variant-numeric: tabular-nums; }
</style>
