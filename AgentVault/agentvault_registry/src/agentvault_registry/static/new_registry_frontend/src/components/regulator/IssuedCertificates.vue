<!--
  V0674 74-RF1: the certificates this regulator issued. Each row: the frame it certifies, what it permits, when it was issued and expires, its state (live, withdrawn or expired)
  and its delivery (delivered, failed with the registry's own error, or waiting). The actions are the registry's two: deliver again (a live certificate whose delivery did not land),
  and withdraw, which goes behind a confirmation that asks for the reason: a withdrawal goes on the regulator's signed public list and is pushed to the frame, and cannot be undone.
-->
<template>
  <section data-testid="rg-issued">
    <p v-if="!rows.length" class="rgi-empty" data-testid="rg-issued-empty">{{ t('regulator.issued.empty', 'This regulator has issued no certificate yet.') }}</p>
    <ul v-else class="rgi-list">
      <li v-for="c in rows" :key="c.hash" class="rgi-row" :data-state="stateOf(c, now)" :data-testid="`rg-cert-${c.hash.slice(0, 8)}`">
        <div class="rgi-main">
          <span class="rgi-subject">{{ c.subject_name || c.subject_trust_domain }}</span>
          <span v-if="c.subject_name" class="rgi-td">{{ c.subject_trust_domain }}</span>
          <span class="rgi-chip" :data-state="stateOf(c, now)" data-testid="rg-cert-state">{{ stateLabel(stateOf(c, now)) }}</span>
          <span v-if="c.demonstration" class="rgi-chip" data-demonstration="true" data-testid="rg-cert-demonstration">{{ t('regulator.issued.demonstration', 'Demonstration') }}</span>
        </div>
        <div v-if="scope(c)" class="rgi-scope" data-testid="rg-cert-scope">
          <span v-for="a in scope(c)!.actions" :key="a" class="rgi-chip rgi-chip--action" :title="actTitle(a)" :data-act="a">{{ actLabel(a) }}</span>
          <span class="rgi-j">{{ scope(c)!.jurisdiction || '—' }} · {{ scope(c)!.domain || '—' }}</span>
        </div>
        <div class="rgi-dates">
          <span>{{ tp('regulator.issued.issuedAt', 'issued {at}', { at: when(c.issued_at) }) }}</span>
          <span>{{ tp('regulator.issued.expiresAt', 'expires {at}', { at: when(c.expires_at) }) }}</span>
        </div>
        <p class="rgi-delivery" :data-delivery="deliveryOf(c)" data-testid="rg-cert-delivery" data-tour="regulator-delivery">
          <template v-if="deliveryOf(c) === 'delivered'">{{ tp('regulator.issued.delivered', 'delivered {at}', { at: when(c.delivered_at) }) }}</template>
          <template v-else-if="deliveryOf(c) === 'failed'">{{ tp('regulator.issued.failed', 'not delivered: {error}', { error: c.delivery_error || '' }) }}</template>
          <template v-else>{{ t('regulator.issued.waiting', 'not delivered yet') }}</template>
        </p>
        <p v-if="c.withdrawn_at" class="rgi-withdrawn" data-testid="rg-cert-withdrawn" data-tour="regulator-cert-withdrawn">
          {{ tp('regulator.issued.withdrawnAt', 'withdrawn {at}: {reason}', { at: when(c.withdrawn_at), reason: c.withdrawn_reason || '—' }) }}
        </p>
        <div class="rgi-actions">
          <button type="button" class="rgi-btn" data-testid="rg-copy" @click="copy(c)">
            <Icon name="mdi:content-copy" :size="13" /> {{ copied === c.hash ? t('regulator.issued.copied', 'Copied') : t('regulator.issued.copy', 'Copy certificate') }}
          </button>
          <button v-if="canDeliverAgain(c, now)" type="button" class="rgi-btn" :disabled="busyHash !== null" data-testid="rg-deliver" @click="emit('deliver', c.hash)">
            <Icon name="mdi:send" :size="13" /> {{ busyHash === c.hash ? t('regulator.issued.delivering', 'Delivering…') : t('regulator.issued.deliver', 'Deliver again') }}
          </button>
          <button v-if="canWithdraw(c)" type="button" class="rgi-btn rgi-btn--danger" :disabled="busyHash !== null" data-testid="rg-withdraw" data-tour="regulator-withdraw" @click="ask = c">
            <Icon name="mdi:cancel" :size="13" /> {{ t('regulator.issued.withdraw', 'Withdraw') }}
          </button>
        </div>
      </li>
    </ul>

    <ConfirmActionModal
      :show="!!ask" tone="danger" reason-required :reason-min-length="8" :busy="busyHash !== null"
      :title="t('regulator.withdraw.title', 'Withdraw this certificate?')"
      :message="withdrawMessage"
      :warning="t('regulator.withdraw.warning', 'The withdrawal goes on this regulator\'s signed public list and is pushed to the certified frame. It cannot be undone; a new certificate would have to be issued.')"
      :reason-placeholder="t('regulator.withdraw.reason', 'The reason, as it will be recorded (at least 8 characters)')"
      :confirm-text="t('regulator.withdraw.confirm', 'Withdraw it')" :busy-text="t('regulator.withdraw.busy', 'Withdrawing…')"
      :cancel-text="t('regulator.withdraw.cancel', 'Keep it')"
      @close="ask = null" @confirm="confirmWithdraw" />
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { canDeliverAgain, canWithdraw, deliveryOf, scopeOf, stateOf, type CertState, type IssuedCertificate } from '@/services/regulator/regulator'

withDefaults(defineProps<{
  rows: IssuedCertificate[]
  /** the hash of the row whose action is in flight; while one is, no other action can start */
  busyHash?: string | null
  now?: Date
}>(), { busyHash: null, now: () => new Date() })
const emit = defineEmits<{
  (e: 'deliver', hash: string): void
  (e: 'withdraw', payload: { hash: string; reason: string }): void
}>()
const { t, tp } = useI18n()
const { actLabel, actTitle } = useRegulatedAct()

const ask = ref<IssuedCertificate | null>(null)
const copied = ref<string | null>(null)

const scope = (c: IssuedCertificate) => scopeOf(c)

const withdrawMessage = computed(() => {
  const c = ask.value
  if (!c) return ''
  const who = (c.subject_name || c.subject_trust_domain).replace(/[<>&"']/g, '')
  return tp('regulator.withdraw.message', 'You withdraw the certificate of {who}.', { who })
})

function confirmWithdraw(reason: string) {
  const c = ask.value
  if (!c) return
  ask.value = null
  emit('withdraw', { hash: c.hash, reason: reason.trim() })
}

async function copy(c: IssuedCertificate) {
  try {
    await navigator.clipboard.writeText(c.certificate)
    copied.value = c.hash
    setTimeout(() => { if (copied.value === c.hash) copied.value = null }, 2000)
  } catch { copied.value = null }
}

function stateLabel(s: CertState): string {
  return s === 'live' ? t('regulator.state.live', 'live') : s === 'withdrawn' ? t('regulator.state.withdrawn', 'withdrawn') : t('regulator.state.expired', 'expired')
}

function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
</script>

<style scoped>
.rgi-empty { margin: 0; opacity: 0.75; }
.rgi-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.rgi-row { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 10px; }
.rgi-row[data-state='withdrawn'], .rgi-row[data-state='expired'] { opacity: 0.85; }
.rgi-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; }
.rgi-subject { font-weight: 500; overflow-wrap: anywhere; }
.rgi-td { font: 0.85em var(--nc-mono, ui-monospace, monospace); opacity: 0.7; overflow-wrap: anywhere; }
.rgi-chip { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.8em; letter-spacing: 0.03em; border: 1px solid currentColor; }
.rgi-chip[data-state='live'] { color: #7fc58a; }
.rgi-chip[data-state='withdrawn'] { color: #e07a6a; }
.rgi-chip[data-state='expired'] { color: #e0a24a; }
.rgi-chip[data-demonstration='true'] { color: #e0a24a; }
.rgi-chip--action { opacity: 0.85; margin-right: 6px; }
.rgi-scope { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 0; }
.rgi-j { opacity: 0.8; font-size: 0.9em; }
.rgi-dates { display: flex; flex-wrap: wrap; gap: 2px 18px; font-size: 0.9em; opacity: 0.8; }
.rgi-delivery { margin: 0; font-size: 0.9em; overflow-wrap: anywhere; }
.rgi-delivery[data-delivery='delivered'] { color: #7fc58a; }
.rgi-delivery[data-delivery='failed'] { color: #e07a6a; }
.rgi-delivery[data-delivery='waiting'] { color: #e0a24a; }
.rgi-withdrawn { margin: 0; font-size: 0.9em; color: #e07a6a; overflow-wrap: anywhere; }
.rgi-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 2px; }
.rgi-btn { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 0 12px; border-radius: 8px; cursor: pointer; color: inherit; background: transparent; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); }
.rgi-btn--danger { color: #e07a6a; border-color: #e07a6a; }
.rgi-btn:disabled { opacity: 0.45; cursor: not-allowed; }
</style>
