<!--
  V0674 74-RF1: "verify a certificate". Paste a regulatory certificate and see, checked HERE against the regulator's published key, who issued it, to whom, for what, until when,
  and whether it is withdrawn. Nothing pasted leaves the browser: the check (services/regulator/certificate.ts) makes no request at all; the page read the regulator's public key
  and its signed withdrawal list before anything was pasted.

  It says what it could not check (no published key, a list it could not read, a browser without Ed25519) instead of passing it, and it shows the facts of a paste as
  "what the pasted text says" until the signature has confirmed them.
-->
<template>
  <div class="rgc" data-testid="rg-check">
    <p class="rgc-private" data-testid="rg-private">
      <Icon name="mdi:shield-check" :size="14" />
      {{ t('regulator.check.private', 'Checked in this browser, against the key this regulator publishes. What you paste is never sent anywhere.') }}
    </p>
    <label class="rgc-label" for="rg-paste">{{ t('regulator.check.pasteLabel', 'Paste a certificate') }}</label>
    <textarea id="rg-paste" v-model="pasted" class="rgc-paste" rows="5" spellcheck="false" autocomplete="off" data-testid="rg-paste" data-tour="regulator-paste"
              :placeholder="t('regulator.check.pastePh', 'eyJhbGciOiJFZERTQSIs…  (the certificate, or the JSON the regulator gave you)')" />
    <div class="rgc-actions">
      <button type="button" class="rgc-btn rgc-btn--go" :disabled="busy || !pasted.trim()" data-testid="rg-run" @click="run">
        {{ busy ? t('regulator.check.checking', 'Checking…') : t('regulator.check.run', 'Check it') }}
      </button>
      <button v-if="pasted || report" type="button" class="rgc-btn" data-testid="rg-clear" @click="clear">{{ t('regulator.check.clear', 'Clear') }}</button>
    </div>

    <p v-if="!keyJwk" class="rgc-warn" role="status" data-testid="rg-nokey">
      {{ t('regulator.check.noKey', 'This registry does not publish a key to check against, so no certificate can be confirmed here.') }}
    </p>

    <section v-if="report && report.verdict !== 'empty'" class="rgc-result" :data-verdict="report.verdict" role="status" data-testid="rg-verdict">
      <h3 class="rgc-verdict">
        <Icon :name="good ? 'mdi:check-circle' : unknown ? 'mdi:help-circle-outline' : 'mdi:alert'" :size="18" />
        {{ verdictTitle }}
      </h3>
      <p class="rgc-why">{{ verdictWhy }}</p>

      <ul class="rgc-checks" data-testid="rg-checks">
        <li v-for="c in report.checks" :key="c.id" class="rgc-check" :data-ok="String(c.ok)" :data-testid="`rg-check-${c.id}`">
          <span class="rgc-check-main">
            <Icon :name="c.ok === true ? 'mdi:check-circle' : c.ok === false ? 'mdi:alert' : 'mdi:help-circle-outline'" :size="14" />
            <span>{{ checkLabel(c.id) }}</span>
          </span>
          <span class="rgc-check-state">{{ c.ok === true ? t('regulator.check.passed', 'passed') : c.ok === false ? t('regulator.check.failed', 'failed') : t('regulator.check.notChecked', 'not checked here') }}</span>
          <span v-if="c.ok !== true && c.detail" class="rgc-check-detail" :data-testid="`rg-check-detail-${c.id}`">{{ c.detail }}</span>
        </li>
      </ul>

      <div v-if="report.facts" class="rgc-facts" data-testid="rg-facts">
        <h4 class="rgc-facts-h">
          {{ report.signed === true && report.verdict !== 'licence_failed' ? t('regulator.check.factsSigned', 'What it certifies') : t('regulator.check.factsSays', 'What the pasted text says (not confirmed)') }}
        </h4>
        <p v-if="report.facts.demonstration" class="rgc-chip" data-demonstration="true" data-testid="rg-f-demonstration">{{ t('regulator.check.demonstration', 'Demonstration: issued by a demonstration regulator, no cover for a regulated act on production') }}</p>
        <dl class="rgc-dl">
          <dt>{{ t('regulator.check.issuedBy', 'Issued by') }}</dt><dd data-testid="rg-f-issuer">{{ report.facts.issuer || '—' }}</dd>
          <dt>{{ t('regulator.check.issuedTo', 'Issued to') }}</dt>
          <dd data-testid="rg-f-subject">{{ report.facts.subjectName ? `${report.facts.subjectName} (${report.facts.subjectTrustDomain || '—'})` : (report.facts.subjectTrustDomain || '—') }}</dd>
          <dt>{{ t('regulator.check.permits', 'For') }}</dt>
          <dd data-testid="rg-f-scope">
            <span v-for="a in report.facts.permittedActions" :key="a" class="rgc-chip" :title="actTitle(a)" :data-act="a">{{ actLabel(a) }}</span>
            <span class="rgc-scope">{{ report.facts.jurisdiction || '—' }} · {{ report.facts.domain || '—' }}</span>
          </dd>
          <dt>{{ t('regulator.check.from', 'From') }}</dt><dd data-testid="rg-f-from">{{ when(report.facts.issuedAt) }}</dd>
          <dt>{{ t('regulator.check.until', 'Until') }}</dt><dd data-testid="rg-f-until">{{ when(report.facts.expiresAt) }}</dd>
          <template v-if="report.facts.decidedByRole">
            <dt>{{ t('regulator.check.decidedBy', 'Decided by (role)') }}</dt><dd>{{ report.facts.decidedByRole }}</dd>
          </template>
          <template v-if="report.facts.coHosted !== null">
            <dt>{{ t('regulator.check.coHosted', 'Regulator on the same host') }}</dt>
            <dd>{{ report.facts.coHosted ? t('regulator.yes', 'yes') : t('regulator.no', 'no') }}</dd>
          </template>
          <dt>{{ t('regulator.check.hash', 'Certificate id') }}</dt><dd class="rgc-hash" data-testid="rg-f-hash">{{ report.hash }}</dd>
        </dl>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { checkCertificate, type CertificateReport, type CheckId, type Jwk, type WithdrawalList } from '@/services/regulator/certificate'

const props = defineProps<{
  /** the regulator's published licence-signing key; null when the page could not read it */
  keyJwk: Jwk | null
  /** the trust domain of the regulator whose page this is */
  regulatorTrustDomain: string | null
  /** its signed withdrawal list, as read and verified by the page (null: not read) */
  list: WithdrawalList | null
  /** V0674 74-RF1b: the regulator's licence verified to the network's genesis (services/regulator/licenceAnchor); absent or null: not checked */
  licence?: LicenceChain | null
}>()
const { t, tp } = useI18n()
const { actLabel, actTitle } = useRegulatedAct()

const pasted = ref('')
const report = ref<CertificateReport | null>(null)
const busy = ref(false)

async function run() {
  busy.value = true
  try {
    report.value = await checkCertificate(pasted.value, { key: props.keyJwk, regulatorTrustDomain: props.regulatorTrustDomain, withdrawn: props.list, licence: props.licence ?? null, now: new Date() })
  } finally { busy.value = false }
}
function clear() { pasted.value = ''; report.value = null }

const good = computed(() => report.value?.verdict === 'in_force')
const unknown = computed(() => ['unverifiable', 'genuine_unchecked'].includes(report.value?.verdict || ''))

function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

const verdictTitle = computed(() => {
  switch (report.value?.verdict) {
    case 'in_force': return t('regulator.verdict.in_force', 'Genuine, and in force')
    case 'withdrawn': return t('regulator.verdict.withdrawn', 'Genuine, and withdrawn')
    case 'expired': return t('regulator.verdict.expired', 'Genuine, and expired')
    case 'not_yet_valid': return t('regulator.verdict.not_yet_valid', 'Genuine, and not valid yet')
    case 'genuine_unchecked': {
      const u = report.value.unchecked ?? []
      if (u.includes('licence') && u.includes('withdrawn')) return t('regulator.verdict.unchecked_both', 'Genuine; the regulator\'s licence and the withdrawal list could not be checked')
      if (u.includes('licence')) return t('regulator.verdict.unchecked_licence', 'Genuine; the regulator\'s licence to the genesis could not be checked')
      return t('regulator.verdict.genuine_unchecked', 'Genuine; whether it is withdrawn could not be checked')
    }
    case 'licence_failed': return t('regulator.verdict.licence_failed', 'Not in force: the regulator\'s licence does not verify')
    case 'forged': return t('regulator.verdict.forged', 'Not genuine: the signature does not verify')
    case 'wrong_regulator': return t('regulator.verdict.wrong_regulator', 'Not this regulator\'s: it names another regulator')
    case 'malformed': return t('regulator.verdict.malformed', 'Not a regulatory certificate')
    case 'unverifiable': return t('regulator.verdict.unverifiable', 'Cannot be checked here')
    default: return ''
  }
})

const verdictWhy = computed(() => {
  const r = report.value
  if (!r) return ''
  switch (r.verdict) {
    case 'in_force': return t('regulator.why.in_force', 'It was signed with the key this regulator publishes, the regulator\'s licence verifies to the network\'s genesis, it is inside its dates and it is not on the withdrawal list.')
    case 'withdrawn': return tp('regulator.why.withdrawn', 'The regulator withdrew it on {at}. It was genuine; it no longer certifies anything.', { at: when(r.withdrawnAt) })
    case 'expired': return t('regulator.why.expired', 'It was signed with the key this regulator publishes; its dates have ended.')
    case 'not_yet_valid': return t('regulator.why.not_yet_valid', 'It was signed with the key this regulator publishes; its dates have not begun.')
    case 'genuine_unchecked': {
      const u = r.unchecked ?? []
      const what = [u.includes('licence') ? t('regulator.why.what_licence', 'the regulator\'s licence to the network\'s genesis') : '', u.includes('withdrawn') ? t('regulator.why.what_list', 'the withdrawal list') : '']
        .filter(Boolean).join(t('regulator.why.and', ' and '))
      return tp('regulator.why.genuine_unchecked_what', 'The signature verifies and it is inside its dates, but this page could not check {what}, so it cannot say it is in force.', { what: what || t('regulator.why.what_list', 'the withdrawal list') })
    }
    case 'licence_failed': return tp('regulator.why.licence_failed', 'It was signed with the key this regulator publishes, but the regulator\'s own licence to the network\'s genesis does not verify: {reason}. Do not rely on it.',
      { reason: r.checks.find((c) => c.id === 'licence')?.detail || t('regulator.why.licence_failed_unknown', 'it did not pass') })
    case 'forged': return t('regulator.why.forged', 'Something in it was changed after the regulator signed it, or it was not signed by this regulator\'s key. Do not rely on it.')
    case 'wrong_regulator': return t('regulator.why.wrong_regulator', 'The facts in it name a different regulator than the one whose page this is.')
    case 'malformed': return t('regulator.why.malformed', 'What was pasted is not a signed regulatory certificate.')
    case 'unverifiable': return props.keyJwk
      ? t('regulator.why.unsupported', 'This browser cannot verify Ed25519 signatures, so the signature could not be checked. Try a current Chrome, Firefox or Safari.')
      : t('regulator.why.nokey', 'There is no published key to check it against.')
    default: return ''
  }
})

function checkLabel(id: CheckId): string {
  switch (id) {
    case 'format': return t('regulator.checks.format', 'It is a signed document')
    case 'type': return t('regulator.checks.type', 'It is a regulatory certificate')
    case 'key': return t('regulator.checks.key', 'It names this regulator\'s published key')
    case 'signature': return t('regulator.checks.signature', 'The signature verifies with that key')
    case 'regulator': return t('regulator.checks.regulator', 'It was issued by this regulator')
    case 'period': return t('regulator.checks.period', 'It is inside its dates')
    case 'licence': return t('regulator.checks.licence', 'The regulator\'s licence verifies to the network\'s genesis')
    case 'withdrawn': return t('regulator.checks.withdrawn', 'It is not on the withdrawal list')
    default: return id
  }
}
</script>

<style scoped>
.rgc { display: flex; flex-direction: column; gap: 10px; }
.rgc-private { margin: 0; display: flex; align-items: center; gap: 6px; font-size: 0.9em; opacity: 0.85; }
.rgc-label { font-size: 0.85em; letter-spacing: 0.04em; opacity: 0.8; }
.rgc-paste { width: 100%; box-sizing: border-box; padding: 10px 12px; font: 0.85em/1.4 var(--nc-mono, ui-monospace, monospace); color: inherit; background: transparent;
  border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.2)); border-radius: 8px; resize: vertical; overflow-wrap: anywhere; }
.rgc-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.rgc-btn { min-height: 36px; padding: 0 14px; border-radius: 8px; cursor: pointer; color: inherit; background: transparent; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); }
.rgc-btn--go { border-color: var(--nc-primary, #6fb3d9); color: var(--nc-primary, #6fb3d9); }
.rgc-check-main { display: inline-flex; align-items: flex-start; gap: 8px; flex: 1 1 0; min-width: 0; }
.rgc-check-detail { flex-basis: 100%; margin-left: 22px; opacity: 0.8; font-size: 0.9em; overflow-wrap: anywhere; }
.rgc-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.rgc-warn { margin: 0; font-size: 0.9em; color: #e0a24a; }
.rgc-result { display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.2)); border-radius: 10px; }
.rgc-result[data-verdict='in_force'] { border-color: #7fc58a; }
.rgc-result[data-verdict='withdrawn'], .rgc-result[data-verdict='expired'], .rgc-result[data-verdict='not_yet_valid'], .rgc-result[data-verdict='genuine_unchecked'],
.rgc-result[data-verdict='unverifiable'] { border-color: #e0a24a; }
.rgc-result[data-verdict='forged'], .rgc-result[data-verdict='wrong_regulator'], .rgc-result[data-verdict='malformed'] { border-color: #e07a6a; }
.rgc-verdict { margin: 0; display: flex; align-items: center; gap: 8px; font-size: 1.05rem; font-weight: 600; }
.rgc-result[data-verdict='in_force'] .rgc-verdict { color: #7fc58a; }
.rgc-result[data-verdict='forged'] .rgc-verdict, .rgc-result[data-verdict='wrong_regulator'] .rgc-verdict, .rgc-result[data-verdict='malformed'] .rgc-verdict { color: #e07a6a; }
.rgc-why { margin: 0; opacity: 0.9; }
.rgc-checks { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.rgc-check { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 0.9em; }
.rgc-check[data-ok='true'] { color: #7fc58a; }
.rgc-check[data-ok='false'] { color: #e07a6a; }
.rgc-check[data-ok='null'] { color: #e0a24a; }
.rgc-check-state { margin-left: auto; opacity: 0.8; font-size: 0.85em; }
.rgc-facts { margin-top: 10px; }
.rgc-facts-h { margin: 6px 0 4px; font-size: 0.85rem; letter-spacing: 0.04em; opacity: 0.85; }
.rgc-dl { display: grid; grid-template-columns: minmax(110px, max-content) 1fr; gap: 4px 14px; margin: 0; }
.rgc-dl dt { opacity: 0.7; font-size: 0.9em; }
.rgc-dl dd { margin: 0; overflow-wrap: anywhere; }
.rgc-chip { display: inline-block; margin: 0 6px 2px 0; padding: 1px 8px; border-radius: 999px; font-size: 0.8em; border: 1px solid currentColor; }
.rgc-scope { opacity: 0.85; }
.rgc-hash { font: 0.8em var(--nc-mono, ui-monospace, monospace); opacity: 0.8; }
@media (max-width: 640px) {
  .rgc-dl { grid-template-columns: 1fr; gap: 0; }
  .rgc-dl dd { margin-bottom: 6px; }
}
</style>
