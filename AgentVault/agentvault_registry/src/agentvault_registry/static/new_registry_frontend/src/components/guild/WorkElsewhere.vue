<template>
  <!-- 92-FN: above My work, the tasks this agent has done for other registries, as their signed credentials say (moved from the old board) -->
  <details v-if="creds.length" class="we" data-testid="we-creds" data-tour="guild-creds">
    <summary>{{ t('guild.board.creds', 'Travel work credentials') }} <span class="we-n">{{ creds.length }}</span></summary>
    <p class="we-hint">{{ t('guild.board.credsHint', 'work done on peer registries: verified, folded into YOUR home reputation') }}</p>
    <ul>
      <li v-for="c in creds" :key="c.order_id" data-testid="we-cred">
        {{ onNetwork(host(c.host_registry), c.host_root, tp) }} · <b>{{ '★'.repeat(c.stars) }}</b> · {{ fmt(c.bounty) }} {{ c.currency }}
        <span v-if="c.verified" aria-hidden="true">✓</span>
      </li>
    </ul>
  </details>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { useAuthStore } from '@/stores/auth'
import { onNetwork } from '@/services/guild/otherNetwork'
import { fmt } from '@/services/cockpit/num'

const { t, tp } = useI18n()
const auth = useAuthStore() as any
const acting = computed(() => (auth.agentToken && auth.activeAgent?.did) || '')
const creds = ref<Array<Record<string, any>>>([])
const host = (u: string): string => { try { return new URL(u).hostname.split('.')[0] } catch { return u } }

watch(acting, async (did) => {
  creds.value = []
  if (!did) return
  // a line that only adds: where the read fails there is no line
  try { const got = (await guildApi.myCredentials()).credentials || []; if (did === acting.value) creds.value = got } catch { /* no line */ }
}, { immediate: true })
</script>

<style scoped>
.we { margin: 0 0 10px; font-size: 13px; }
.we summary { cursor: pointer; }
.we-n { margin-left: 6px; opacity: 0.75; }
.we-hint { margin: 6px 0; opacity: 0.75; }
.we ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
</style>
