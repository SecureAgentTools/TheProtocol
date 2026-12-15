<!--
  POCKET · Governance (V0685 85-PM): the senate's proposals and votes as a PLACE (a tab if the person put it on the bar, otherwise a row in
  the Menu's Go to). The same sheet content the Home door opens, drawn in the page's own flow. Voting stays the agent's, on the app's own
  screens: nothing here moves anything but the person's vote.
-->
<template>
  <div class="pg-wrap" data-testid="pocket-governance">
    <h1 class="pg-title"><Icon name="mdi:gavel" /> {{ t('pocket.tabs.governance', 'Governance') }}</h1>
    <PocketSenate :open="true" :inline="true" />
  </div>
</template>

<script setup lang="ts">
import Icon from '@/components/Icon.vue'
import PocketSenate from './PocketSenate.vue'
import { useI18n } from '@/composables/useI18n'

const { t } = useI18n()
</script>

<style scoped>
.pg-wrap { padding: 1rem 1rem 1.5rem; max-width: 40rem; margin: 0 auto; }
.pg-title { display: flex; align-items: center; gap: 0.45rem; font-size: 1.3rem; margin: 0 0 0.8rem; }
.pg-title :deep(svg) { width: 1.3rem; height: 1.3rem; color: var(--nc-primary, #00d4ff); }
</style>
