<template>
  <!-- V0689 89-CP: one contract on a page of its own, with an address. The same body as the desk's pane (components/contracts/ContractBlock). -->
  <div class="gcp" data-testid="gcp-root">
    <nav>
      <RouterLink :to="back" class="gcp-back" data-testid="gcp-back"><Icon name="mdi:chevron-left" /> {{ t('contracts.page.back', 'Contracts') }}</RouterLink>
    </nav>
    <p v-if="loading && !contract" class="gcp-note" data-testid="gcp-loading">{{ t('common.loading', 'Loading…') }}</p>
    <p v-else-if="error" class="gcp-note" role="alert" data-testid="gcp-error">{{ error }}</p>
    <template v-else-if="contract">
      <p v-if="stale" class="gcp-stale" role="status" data-testid="gcp-stale">{{ tp('contracts.read.stale', '{why} Shown: what was read {time}.', { why: stale, time: readAt }) }}</p>
      <ContractBlock :contract="contract" :viewer="viewer" @changed="reload" @go="b => go(b, contract!)">
        <template #doors>
          <button type="button" class="gcp-door" data-testid="gcp-copy" @click="copy">{{ copied ? t('contracts.page.copied', 'Copied') : t('contracts.page.copy', 'Copy the link') }}</button>
          <span class="gcp-note">{{ tp('contracts.read.at', 'Read {time}', { time: readAt }) }}</span>
        </template>
      </ContractBlock>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ContractBlock from '@/components/contracts/ContractBlock.vue'
import { useContract, useContractViewer } from '@/composables/useContract'
import { useContractDoors } from '@/composables/useContractDoors'
import { useI18n } from '@/composables/useI18n'

const { t, tp } = useI18n()
const route = useRoute()

const id = computed(() => (typeof route.params.id === 'string' && route.params.id ? route.params.id : null))
const viewer = useContractViewer()
const { contract, loading, error, stale, readAt, reload } = useContract(id)
const go = useContractDoors(() => { void reload() })

/** Back to the list as it was: the figure that was pressed travels in the address. */
const back = computed(() => {
  const show = typeof route.query.show === 'string' ? route.query.show : ''
  return { name: 'guild-tab', params: { tab: 'contracts' }, query: show ? { show } : {} }
})

const copied = ref(false)
async function copy() {
  try {
    await navigator.clipboard.writeText(window.location.href)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  } catch { /* the address bar holds the link */ }
}
</script>

<style scoped>
.gcp { font-family: 'IBM Plex Sans', system-ui, sans-serif; max-width: 920px; margin: 0 auto; padding: 16px 16px 32px; display: flex; flex-direction: column; gap: 12px; }
.gcp-back { display: inline-flex; align-items: center; gap: 4px; color: inherit; text-decoration: none; }
.gcp-back:hover { text-decoration: underline; }
.gcp-note { margin: 0; color: var(--nc-text-muted, inherit); }
.gcp-stale { margin: 0; color: var(--nc-warning, #d98a2b); }
.gcp-door { background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
</style>
