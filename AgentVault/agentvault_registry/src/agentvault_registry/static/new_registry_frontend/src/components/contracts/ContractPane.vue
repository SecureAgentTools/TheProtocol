<template>
  <!-- V0689 89-CP: one contract beside a list: what the Contracts tab shows, and what the desk's other tabs show for a contract among the work. -->
  <div class="cpane" data-testid="contract-pane-body">
    <p v-if="loading && !contract" class="cpane-note">{{ t('common.loading', 'Loading…') }}</p>
    <p v-else-if="error" class="cpane-note" role="alert" data-testid="cd-error">{{ error }}</p>
    <template v-else-if="contract">
      <p v-if="stale" class="cpane-stale" role="status">{{ tp('contracts.read.stale', '{why} Shown: what was read {time}.', { why: stale, time: readAt }) }}</p>
      <ContractBlock compact :contract="contract" :viewer="viewer" @changed="changed" @go="b => go(b, contract!)">
        <template #doors>
          <RouterLink :to="page" class="cpane-door" data-testid="cd-page">{{ t('contracts.pane.asPage', 'Open as a page') }}</RouterLink>
          <button type="button" class="cpane-door" data-testid="cd-copy" @click="copy">{{ copied ? t('contracts.page.copied', 'Copied') : t('contracts.page.copy', 'Copy the link') }}</button>
        </template>
      </ContractBlock>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ContractBlock from './ContractBlock.vue'
import { useContract, useContractViewer } from '@/composables/useContract'
import { useContractDoors } from '@/composables/useContractDoors'
import { useI18n } from '@/composables/useI18n'
import { isGroup } from '@/services/contracts/list'

const props = defineProps<{ id: string }>()
const emit = defineEmits<{ (e: 'changed'): void }>()
const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()

const viewer = useContractViewer()
const { contract, loading, error, stale, readAt, reload } = useContract(computed(() => props.id))
function changed() { void reload(); emit('changed') }
const go = useContractDoors(changed)

const page = computed(() => ({ name: 'guild-contract', params: { id: props.id }, query: isGroup(route.query.show) ? { show: route.query.show } : {} }))
const copied = ref(false)
async function copy() {
  try {
    await navigator.clipboard.writeText(window.location.origin + window.location.pathname + router.resolve(page.value).href)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  } catch { /* the page's address bar holds the link */ }
}
</script>

<style scoped>
.cpane { min-width: 0; }
.cpane-note { margin: 0; color: var(--nc-text-muted, inherit); }
.cpane-stale { margin: 0 0 8px; color: var(--nc-warning, #d98a2b); }
.cpane-door { background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
</style>
