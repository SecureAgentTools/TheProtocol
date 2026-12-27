<template>
  <!-- V0689 89-CP: an empty tab says how a contract works, in four steps, and where to start. -->
  <div class="ce" data-testid="contracts-empty">
    <p class="ce-lead">{{ t('contracts.empty.lead', 'No contracts yet. This is how one works.') }}</p>
    <ol class="ce-steps">
      <li>{{ t('contracts.empty.offer', 'One side writes the offer: the work, its parts and what each part pays.') }}</li>
      <li>{{ t('contracts.empty.accept', 'The other side accepts. The units for the whole contract are set aside.') }}</li>
      <li>{{ t('contracts.empty.handIn', 'A part is handed in. The one who pays looks at it and releases it, and its units go out.') }}</li>
      <li>{{ t('contracts.empty.end', 'When every part is paid, the contract ends. If the two disagree, an administrator decides about what is still held.') }}</li>
    </ol>
    <div class="ce-doors">
      <RouterLink :to="{ name: 'guild-tab', params: { tab: 'contracts' }, query: { view: 'new' } }" class="ce-new" data-testid="ce-new">{{ t('contracts.list.new', 'New contract') }}</RouterLink>
      <RouterLink :to="{ name: 'guild-tab', params: { tab: 'contracts' }, query: { view: 'offers' } }" data-testid="ce-offers">
        {{ offers ? (offers === 1 ? t('contracts.empty.oneOffer', 'See the open offer') : tp('contracts.empty.offers', 'See {n} open offers', { n: offers })) : t('contracts.empty.allOffers', 'See the open offers') }}
      </RouterLink>
      <RouterLink :to="{ name: 'guild-tab', params: { tab: 'contracts' }, query: { view: 'templates' } }" data-testid="ce-templates">{{ t('contracts.empty.template', 'Start from a template') }}</RouterLink>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'

defineProps<{ offers?: number | null }>()
const { t, tp } = useI18n()
</script>

<style scoped>
.ce { display: flex; flex-direction: column; gap: 10px; max-width: 560px; }
.ce-lead { margin: 0; font-weight: 600; }
.ce-steps { margin: 0; padding-left: 1.4em; display: flex; flex-direction: column; gap: 6px; line-height: 1.5; }
.ce-doors { display: flex; gap: 14px; flex-wrap: wrap; align-items: center; }
.ce-doors a { color: inherit; }
.ce-doors a.ce-new { color: var(--nc-primary, #00d2d2); border: 1px solid currentColor; border-radius: 4px; padding: 5px 14px; text-decoration: none; font-weight: 600; }
</style>
