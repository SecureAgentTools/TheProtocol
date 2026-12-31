<!--
  91-IN: "Needs you" on the desk: everything that waits for the signed-in person, one list (components/waiting/WaitingList).
  It works without an acting agent: the list is the person's.
-->
<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import WaitingList from '@/components/waiting/WaitingList.vue'
import SpendSheet from '@/components/waiting/SpendSheet.vue'
import { useI18n } from '@/composables/useI18n'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
// 91-IN A7: one spend request, named by a row of the list, in a sheet over the page
const spendId = computed(() => String(route.query.spend || ''))
function closeSpend() {
  const q = { ...route.query }
  delete q.spend
  router.replace({ path: '/needs-you', query: q }).catch(() => {})
}
</script>

<template>
  <div class="nyd" data-testid="needs-you-page">
    <h1 class="nyd-title">{{ t('waiting.page.title', 'Needs you') }}</h1>
    <p class="nyd-sub">{{ t('waiting.page.sub', 'Everything that waits for your decision, for your agents and your organizations. A row opens the page with the button.') }}</p>
    <WaitingList />
    <SpendSheet v-if="spendId" :id="spendId" @close="closeSpend" />
  </div>
</template>

<style scoped>
.nyd { max-width: 66rem; margin: 0 auto; padding: 1.25rem 1rem 2rem; }
.nyd-title { margin: 0; font-size: 1.4rem; color: var(--nc-text-primary); }
.nyd-sub { margin: 0.2rem 0 0.8rem; font-size: 0.82rem; color: var(--nc-text-muted); }
</style>
