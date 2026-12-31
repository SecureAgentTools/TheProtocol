<template>
  <!-- V0691 91-PD: the payment a dispute is about, for whoever reads the dispute: what was promised, what the service says it
       delivered, and what the payer said against it. -->
  <div data-testid="dispute-payment">
    <h4 class="dsp-pay__h">{{ t('collect.dispute.title', 'The payment it is about') }}</h4>
    <dl class="dsp-pay__kv">
      <dt>{{ t('collect.dispute.amount', 'Amount') }}</dt>
      <dd>{{ amount(payment.amount) }} {{ payment.currency }}</dd>
      <dt>{{ t('collect.dispute.takenUp', 'Work taken up') }}</dt>
      <dd>{{ when(payment.taken_up_at) }}</dd>
      <dt>{{ t('collect.dispute.delivered', 'Said delivered') }}</dt>
      <dd>{{ when(payment.delivered_at) }}</dd>
      <template v-if="payment.answer_digest">
        <dt>{{ t('collect.dispute.fingerprint', 'Fingerprint of the answer, as the service says it sent it') }}</dt>
        <dd class="dsp-pay__mono">{{ payment.answer_digest }}</dd>
      </template>
      <template v-if="payment.delivered_note">
        <dt>{{ t('collect.dispute.serviceLine', 'The service\'s line') }}</dt>
        <dd data-testid="dispute-payment-line">{{ payment.delivered_note }}</dd>
      </template>
      <template v-if="payment.refused_at">
        <dt>{{ t('collect.dispute.refusedAt', 'Refused') }}</dt>
        <dd>{{ when(payment.refused_at) }}</dd>
      </template>
      <template v-if="payment.reason">
        <dt>{{ t('collect.dispute.reason', 'Reason') }}</dt>
        <dd data-testid="dispute-payment-reason">{{ reason(payment.reason) }}</dd>
      </template>
      <template v-if="payment.settled_at">
        <dt>{{ t('collect.dispute.paid', 'Paid') }}</dt>
        <dd data-testid="dispute-payment-paid">{{ when(payment.settled_at) }}</dd>
      </template>
      <template v-if="payment.payer_words">
        <dt>{{ t('collect.dispute.payerWords', 'The payer\'s words') }}</dt>
        <dd data-testid="dispute-payment-words">{{ payment.payer_words }}</dd>
      </template>
    </dl>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import { useCollectWords } from '@/composables/useCollectWords'
import { appLocale } from '@/services/appLocale'
import type { DisputePayment } from '@/services/api/disputes'

defineProps<{ payment: DisputePayment }>()
const { t } = useI18n()
const { reason } = useCollectWords()

function amount(v: string): string {
  const n = Number(v)
  return Number.isFinite(n) ? n.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) : v
}

function when(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'short' }) : '—'
}
</script>

<style scoped>
.dsp-pay__h { font-size: 13px; margin: 0 0 8px; color: var(--nc-text, #e8eaed); }
.dsp-pay__kv { display: grid; grid-template-columns: minmax(120px, 40%) 1fr; gap: 6px 12px; margin: 0; font-size: 13px; }
.dsp-pay__kv dt { color: var(--nc-text-muted); }
.dsp-pay__kv dd { margin: 0; overflow-wrap: anywhere; }
.dsp-pay__mono { font-family: var(--nc-font-mono, monospace); font-size: 11.5px; }
</style>
