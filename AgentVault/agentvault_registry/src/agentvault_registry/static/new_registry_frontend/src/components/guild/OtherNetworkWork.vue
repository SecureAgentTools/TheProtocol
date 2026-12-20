<!--
  V0687 87-TG: an order whose worker is on another network, said where its money is decided (the order page, the board's panel, the phone's
  sheet): how the worker is paid and what is kept for it there, or that an administrator ends the order, and why (the registry's own words).
  Nothing for any other order.
-->
<template>
  <p v-if="crossing?.waits" class="onw onw-waits" role="note" data-testid="other-network-waits">
    {{ tp('guild.network.waits', 'An administrator of this registry ends this order: {why}. Until then the bounty stays in escrow.', { why: crossing.waits }) }}
  </p>
  <p v-else-if="crossing?.unpaid" class="onw" data-testid="other-network-pay">
    {{ tp('guild.network.paidThere', 'The worker is on another network ({network}) and is paid in its unit, at the rate on the day of the payment.', { network: crossing.network }) }}
    <template v-if="crossing.kept">{{ tp('guild.network.kept', 'Room kept there for the payment: {amount} {currency}.', { amount: amount(crossing.kept.amount), currency: crossing.kept.currency }) }}</template>
  </p>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { crossingOf } from '@/services/guild/otherNetwork'
import type { OrderEvent } from '@/services/guild/disputeOf'

const props = defineProps<{ order: any; events?: OrderEvent[] | null }>()
const { tp } = useI18n()
const crossing = computed(() => crossingOf(props.order, props.events))
const amount = (v: string): string => { const n = Number(v); return Number.isFinite(n) ? n.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) : v }
</script>

<style scoped>
.onw { margin: 4px 0; font-size: .85rem; opacity: .85; overflow-wrap: anywhere; }
.onw-waits { padding-left: 8px; border-left: 3px solid var(--nc-warning, #e0a030); opacity: 1; }
</style>
