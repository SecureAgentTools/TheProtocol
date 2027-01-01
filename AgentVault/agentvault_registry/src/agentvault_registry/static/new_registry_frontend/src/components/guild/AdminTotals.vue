<template>
  <!-- 92-FN: the administrator's line over all orders (moved from the old board's head): whether the Guild is on, the fee, what is held -->
  <p v-if="totals" class="at" data-testid="at-totals">
    <span>{{ totals.enabled ? t('guild.board.live', 'LIVE') : t('guild.board.off', 'OFF') }}</span>
    <span>{{ tp('guild.board.feeRate', 'fee {pct}%', { pct: (totals.fee_bps / 100).toFixed(1) }) }}</span>
    <span>{{ tp('guild.board.escrowed', '{amount} escrowed', { amount: fmt(totals.escrow_held) }) }}</span>
  </p>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { fmt } from '@/services/cockpit/num'

const { t, tp } = useI18n()
const totals = ref<{ enabled: boolean; fee_bps: number; escrow_held: string } | null>(null)
onMounted(async () => {
  // a line that only adds: where the read fails there is no line
  try { const a = await guildApi.adminOrders(); totals.value = { enabled: a.enabled, fee_bps: a.fee_bps, escrow_held: a.escrow_held } } catch { /* no line */ }
})
</script>

<style scoped>
.at { display: flex; flex-wrap: wrap; gap: 12px; margin: 0 0 10px; font-size: 13px; opacity: 0.8; }
</style>
