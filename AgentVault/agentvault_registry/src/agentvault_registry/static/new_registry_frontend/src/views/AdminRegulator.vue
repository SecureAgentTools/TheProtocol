<!--
  V0674 74-RF1: the Regulator, for the regulator frame's administrator (admin_platform). One page: the frame's claim, read from its signed licence; the certificates it issued with their
  state and delivery (deliver again, withdraw behind a confirmation); and issuing, walked through the registry's two-person rule (services/regulator/issueFlow). The public page
  (/regulator, no sign-in) is what a certified frame, a counterparty or a visitor checks a certificate on.
  A registry that is no regulator frame says so here: the admin routes answer 404 there, and this page never draws an empty regulator.
-->
<template>
  <div class="rga" data-testid="admin-regulator">
    <header data-tour="regulator-hero">
      <div class="rga-eyebrow"><Icon name="mdi:scale-balance" :size="14" /> {{ t('regulator.admin.eyebrow', 'WATCHTOWER · REGULATOR') }}</div>
      <h1 class="rga-h1">{{ t('regulator.admin.title', 'Regulator') }}</h1>
      <p class="rga-sub">
        {{ t('regulator.admin.sub', 'This frame certifies other frames for the acts a state authority permits. Here you see its claim, issue a certificate through the two-person approval, deliver it and withdraw it.') }}
        <router-link class="rga-link" to="/regulator" data-testid="rga-public-link" data-tour="regulator-public-link">{{ t('regulator.admin.publicLink', 'The public page, where anyone can check a certificate') }}</router-link>
      </p>
    </header>

    <p v-if="state === 'loading'" class="rga-muted" role="status" data-testid="rga-loading">{{ t('regulator.loading', 'Reading…') }}</p>
    <ReadFailedNotice v-else-if="state === 'failed'" :text="t('regulator.admin.failed', 'The regulator\'s page could not be read just now.')" :retry="load" data-testid="rga-failed" />
    <section v-else-if="state === 'none'" class="rga-card" data-testid="rga-none">
      <h2 class="rga-h2">{{ t('regulator.admin.noneTitle', 'This registry is not a regulator frame') }}</h2>
      <p class="rga-muted">{{ noneReason }}</p>
    </section>

    <template v-else-if="claim">
      <p v-if="banner" class="rga-banner" :data-ok="String(banner.ok)" role="status" data-testid="rga-banner">
        <Icon :name="banner.ok ? 'mdi:check-circle' : 'mdi:alert'" :size="14" /> {{ banner.text }}
      </p>

      <!-- V0679 79-JP: a demonstration authority is framed as one on its officials' page too -->
      <component :is="claim.demonstration ? DemonstrationAuthorityFrame : 'div'"
                 v-bind="claim.demonstration ? { note: t('regulator.admin.demoNote', 'You act for a demonstration authority, not a real regulator: it authorizes nothing. Every certificate you issue says demonstration and covers no regulated act.') } : {}">
        <RegulatorClaimCard :claim="claim" :binding="binding" :binding-missing="!bindingDoc" :status="bindingStatus" :chain="chain" :chain-pending="chainPending" />
      </component>

      <section class="rga-card" data-testid="rga-issue" data-tour="regulator-issue">
        <h2 class="rga-h2">{{ t('regulator.admin.issueTitle', 'Issue a certificate') }}</h2>
        <IssueCertificate :claim="claim" @issued="onIssued" />
      </section>

      <section class="rga-card" data-testid="rga-issued" data-tour="regulator-issued">
        <h2 class="rga-h2">
          {{ t('regulator.admin.issuedTitle', 'Certificates issued') }}
          <span class="rga-count" data-testid="rga-count">{{ rows.length }}</span>
        </h2>
        <IssuedCertificates :rows="rows" :busy-hash="busyHash" @deliver="deliver" @withdraw="withdraw" />
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import IssueCertificate from '@/components/regulator/IssueCertificate.vue'
import IssuedCertificates from '@/components/regulator/IssuedCertificates.vue'
import RegulatorClaimCard from '@/components/regulator/RegulatorClaimCard.vue'
import DemonstrationAuthorityFrame from '@/components/registry/DemonstrationAuthorityFrame.vue'
import { useI18n } from '@/composables/useI18n'
import { useLicenceChain } from '@/composables/useLicenceChain'
import { registryConfigWithin } from '@/composables/useRegistryConfig'
import {
  RegulatorError, bindingView, claimOf, regulatorApi, type BindingDoc, type BindingView, type IssuedCertificate, type RegulatorClaim,
} from '@/services/regulator/regulator'

const { t, tp } = useI18n()
const { chain, pending: chainPending, verify: verifyLicence } = useLicenceChain()

/** the longest reason a withdrawal takes (WithdrawBody.reason, max_length 240) */
const WITHDRAW_REASON_MAX = 240

const state = ref<'loading' | 'ok' | 'none' | 'failed'>('loading')
const noneReason = ref('')
const claim = ref<RegulatorClaim | null>(null)
const rows = ref<IssuedCertificate[]>([])
const bindingDoc = ref<BindingDoc | null>(null)
const binding = ref<BindingView | null>(null)
const bindingStatus = ref<{ stored: boolean; verifies?: boolean; why?: string } | null>(null)
const busyHash = ref<string | null>(null)
const banner = ref<{ ok: boolean; text: string } | null>(null)

const sentence = (e: unknown): string => (e instanceof RegulatorError ? e.message : String((e as any)?.message || t('regulator.admin.actionFailed', 'That did not work.')))

async function load() {
  state.value = 'loading'
  try {
    const licence = await regulatorApi.licence()
    const c = claimOf(licence)
    claim.value = c
    // V0674 (the console proof): the issued list answers 404 on a frame whose regulator role is off, on every visit of the admin's page. The public
    // config says so (regulator_role_enabled === false) and the page gives the same sentence the 404 gave, without asking. Unknown asks as before.
    if ((await registryConfigWithin()).regulator_role_enabled === false) {
      noneReason.value = t('regulator.admin.noneOff', 'The regulator role is switched off here (REGULATOR_ROLE_ENABLED), so it issues no certificates.')
      state.value = 'none'
      return
    }
    try {
      rows.value = await regulatorApi.issued()
    } catch (e) {
      if (e instanceof RegulatorError && (e.status === 404 || e.code === 'no_role')) {
        noneReason.value = e.status === 404
          ? t('regulator.admin.noneOff', 'The regulator role is switched off here (REGULATOR_ROLE_ENABLED), so it issues no certificates.')
          : t('regulator.admin.noneNoRole', 'Its frame licence carries no regulator role, so it certifies nothing.')
        state.value = 'none'
        return
      }
      throw e
    }
    if (!c) {
      noneReason.value = t('regulator.admin.noneNoClaim', 'Its licence carries no regulator claim.')
      state.value = 'none'
      return
    }
    // the binding is secondary: either read failing must not hide the claim, and each says so in its own place
    const [b, st] = await Promise.all([regulatorApi.binding().catch(() => null), regulatorApi.bindingStatus().catch(() => null)])
    bindingDoc.value = b
    bindingStatus.value = st
    binding.value = await bindingView(b, c.key)
    state.value = 'ok'
    verifyLicence(licence)
  } catch {
    state.value = 'failed'
  }
}

async function reloadRows() {
  try { rows.value = await regulatorApi.issued() } catch { /* the list on screen stays; the banner says what happened */ }
}

async function deliver(hash: string) {
  busyHash.value = hash
  banner.value = null
  try {
    const row = await regulatorApi.deliver(hash)
    banner.value = row.delivered_at
      ? { ok: true, text: t('regulator.admin.delivered', 'Delivered: the certified frame took it.') }
      : { ok: false, text: `${t('regulator.admin.notDelivered', 'Not delivered:')} ${row.delivery_error || '—'}` }
  } catch (e) {
    banner.value = { ok: false, text: sentence(e) }
  } finally {
    busyHash.value = null
    await reloadRows()
  }
}

async function withdraw(p: { hash: string; reason: string }) {
  banner.value = null
  if (p.reason.length > WITHDRAW_REASON_MAX) {
    // the registry takes at most 240 characters (routers/regulatory_certificates.py WithdrawBody); say so here rather than send what it must refuse
    banner.value = { ok: false, text: tp('regulator.admin.reasonTooLong', 'The reason is {n} characters; the registry takes at most {max}. Shorten it and withdraw again.', { n: p.reason.length, max: WITHDRAW_REASON_MAX }) }
    return
  }
  busyHash.value = p.hash
  try {
    await regulatorApi.withdraw(p.hash, p.reason)
    banner.value = { ok: true, text: t('regulator.admin.withdrawn', 'Withdrawn: it is on the signed list now, and the certified frame was told.') }
  } catch (e) {
    banner.value = { ok: false, text: sentence(e) }
  } finally {
    busyHash.value = null
    await reloadRows()
  }
}

async function onIssued() {
  banner.value = { ok: true, text: t('regulator.admin.issued', 'Issued: the certificate is in the list below.') }
  await reloadRows()
}

onMounted(load)
</script>

<style scoped>
.rga { max-width: 980px; margin: 0 auto; padding: 20px 16px 56px; display: flex; flex-direction: column; gap: 18px; font-weight: 300; }
.rga-eyebrow { display: flex; align-items: center; gap: 6px; font-size: 0.78rem; letter-spacing: 0.16em; opacity: 0.75; }
.rga-h1 { margin: 6px 0 4px; font-size: 1.7rem; font-weight: 300; letter-spacing: 0.01em; }
.rga-sub { margin: 0; max-width: 66ch; opacity: 0.8; }
.rga-link { display: inline-block; margin-left: 6px; color: var(--nc-primary, #6fb3d9); }
.rga-h2 { margin: 0 0 10px; font-size: 1.02rem; font-weight: 500; letter-spacing: 0.03em; display: flex; align-items: center; gap: 10px; }
.rga-count { font-size: 0.8em; opacity: 0.7; border: 1px solid currentColor; border-radius: 999px; padding: 0 8px; }
.rga-card { padding: 14px 16px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 10px; }
.rga-muted { margin: 0; opacity: 0.75; }
.rga-banner { margin: 0; display: flex; align-items: center; gap: 8px; padding: 8px 12px; border: 1px solid currentColor; border-radius: 8px; overflow-wrap: anywhere; }
.rga-banner[data-ok='true'] { color: #7fc58a; }
.rga-banner[data-ok='false'] { color: #e07a6a; }
</style>
