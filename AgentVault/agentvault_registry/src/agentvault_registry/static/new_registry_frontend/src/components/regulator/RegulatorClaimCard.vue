<!--
  V0674 74-RF1: the regulator's claim, as its licence states it: who the authority is, which jurisdictions and domains it covers, how long the licence holds, the key its
  certificates are signed with and the authority's own binding of the frame. Read from the licence's signed payload (services/regulator/regulator.claimOf). Certified frames check
  the licence's chain to the network's genesis; this card shows the claim and does not say it checked that chain.
-->
<template>
  <section class="rgk" data-testid="rg-claim" data-tour="regulator-claim">
    <header class="rgk-head">
      <h2 class="rgk-authority" data-testid="rg-authority">{{ claim.authority || claim.name }}</h2>
      <span v-if="claim.demonstration" class="rgk-chip" data-demonstration="true" data-testid="rg-demonstration" data-tour="regulator-demonstration">{{ t('regulator.claim.demonstration', 'Demonstration: this regulator covers no regulated act on production') }}</span>
      <p class="rgk-frame">{{ tp('regulator.claim.frame', 'The regulator frame {name} ({domain})', { name: claim.name, domain: claim.trustDomain }) }}</p>
    </header>
    <dl class="rgk-dl">
      <dt>{{ t('regulator.claim.jurisdictions', 'Jurisdictions') }}</dt>
      <dd data-testid="rg-jurisdictions"><span v-for="j in claim.jurisdictions" :key="j" class="rgk-chip">{{ j }}</span></dd>
      <dt>{{ t('regulator.claim.domains', 'Domains') }}</dt>
      <dd data-testid="rg-domains">
        <span v-for="d in claim.domains" :key="d" class="rgk-chip" :data-acting="String(isActing(d))">{{ domainName(d) }}<small v-if="!isActing(d)"> · {{ t('regulator.claim.displayOnly', 'display only') }}</small></span>
      </dd>
      <dt>{{ t('regulator.claim.licence', 'Licence') }}</dt>
      <dd data-testid="rg-licence">
        <span class="rgk-chip" :data-state="claim.licenceState">{{ claim.licenceState }}</span>
        <span v-if="claim.licenceExpiresAt">{{ tp('regulator.claim.validUntil', 'valid until {at}', { at: day(claim.licenceExpiresAt) }) }}</span>
        <code v-if="claim.licenceHash" class="rgk-hash" :title="claim.licenceHash">{{ short(claim.licenceHash) }}</code>
      </dd>
      <template v-if="chain || chainPending">
        <dt>{{ t('regulator.claim.genesis', 'Network genesis') }}</dt>
        <dd data-testid="rg-chain" :data-state="chainState">
          <span class="rgk-chip" :data-state="chainState">{{ chainLabel }}</span>
          <template v-if="chain && chainState === 'passed' && chain.genesis">
            <span>{{ tp('regulator.claim.verifiedTo', 'verified in this browser to {td}', { td: chain.genesis.trustDomain }) }}</span>
            <code class="rgk-hash" :title="chain.genesis.certificateHash">{{ short(chain.genesis.certificateHash) }}</code>
          </template>
          <span v-else-if="chain" class="rgk-why">{{ chain.reason }}</span>
          <span v-else class="rgk-why">{{ t('regulator.claim.chainPending', 'Verifying the licence to the genesis…') }}</span>
          <details v-if="chain" class="rgk-steps">
            <summary>{{ t('regulator.claim.chainSteps', 'What was checked') }}</summary>
            <ul data-testid="rg-chain-steps">
              <li v-for="s in chain.steps" :key="s.id" :data-step="s.id" :data-ok="String(s.ok)">
                <span class="rgk-step-state">{{ s.ok === true ? t('regulator.check.passed', 'passed') : s.ok === false ? t('regulator.check.failed', 'failed') : t('regulator.check.notChecked', 'not checked here') }}</span>
                {{ stepLabel(s.id) }}<span v-if="s.ok !== true && s.detail" class="rgk-why"> · {{ s.detail }}</span>
              </li>
            </ul>
          </details>
        </dd>
      </template>
      <dt>{{ t('regulator.claim.key', 'Signing key') }}</dt>
      <dd data-testid="rg-key"><code v-if="keyId" class="rgk-hash" :title="keyId">{{ short(keyId) }}</code><span v-else>{{ t('regulator.claim.noKey', 'not published') }}</span></dd>
      <dt>{{ t('regulator.claim.binding', 'The authority\'s binding') }}</dt>
      <dd data-testid="rg-binding" data-tour="regulator-binding">
        <template v-if="claim.bindingDomain">
          <span>{{ claim.bindingDomain }}</span>
          <code v-if="claim.bindingSha256" class="rgk-hash" :title="claim.bindingSha256">{{ short(claim.bindingSha256) }}</code>
        </template>
        <span v-else>—</span>
        <template v-if="binding">
          <span v-if="binding.validUntil">{{ tp('regulator.claim.validUntil', 'valid until {at}', { at: day(binding.validUntil) }) }}</span>
          <span v-if="binding.namesThisKey !== null" class="rgk-chip" :data-ok="String(binding.namesThisKey)" data-testid="rg-binding-key">
            {{ binding.namesThisKey ? t('regulator.claim.namesKey', 'names this signing key') : t('regulator.claim.otherKey', 'names another key') }}
          </span>
        </template>
        <span v-else-if="bindingMissing" class="rgk-chip" data-ok="false" data-testid="rg-binding-missing">{{ t('regulator.claim.noBinding', 'the authority\'s binding is not published') }}</span>
        <span v-if="status && status.stored" class="rgk-chip" :data-ok="String(!!status.verifies)" data-testid="rg-binding-verifies">
          {{ status.verifies ? t('regulator.claim.verifiesNow', 'verifies against this frame now') : t('regulator.claim.failsNow', 'does not verify against this frame now') }}
        </span>
      </dd>
    </dl>
    <p class="rgk-note">{{ noteText }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { jwkThumbprint } from '@/services/regulator/certificate'
import type { LicenceChain, StepId } from '@/services/regulator/licenceChain'
import type { BindingView, RegulatorClaim } from '@/services/regulator/regulator'

const props = defineProps<{
  claim: RegulatorClaim
  binding?: BindingView | null
  /** true when the page asked for the binding and the registry published none */
  bindingMissing?: boolean
  /** the administrator's view: what is stored and whether it verifies against this frame now */
  status?: { stored: boolean; verifies?: boolean; why?: string } | null
  /** V0674 74-RF1b: the licence verified to the network's genesis in this browser (services/regulator/licenceAnchor). Absent: the page did not check it. */
  chain?: LicenceChain | null
  /** the licence check is still running: the card says so instead of saying nothing */
  chainPending?: boolean
}>()
const { t, tp } = useI18n()

const keyId = ref<string | null>(null)
watch(() => props.claim.key, async (k) => {
  keyId.value = null
  if (k) { try { keyId.value = await jwkThumbprint(k) } catch { keyId.value = null } }
}, { immediate: true })

const chainState = computed<'pending' | 'passed' | 'failed' | 'unchecked'>(() => (!props.chain ? 'pending' : props.chain.ok === true ? 'passed' : props.chain.ok === false ? 'failed' : 'unchecked'))
const chainLabel = computed(() => (chainState.value === 'pending' ? t('regulator.claim.chainChecking', 'checking') : chainState.value === 'passed' ? t('regulator.claim.chainPassed', 'verified') : chainState.value === 'failed' ? t('regulator.claim.chainFailed', 'does not verify') : t('regulator.claim.chainUnchecked', 'not checked here')))
const noteText = computed(() => (chainState.value === 'passed' && props.chain
  ? t('regulator.claim.noteChecked', 'This is the claim as the licence states it, and the licence verifies to the network\'s genesis: checked in this browser against the genesis registry\'s own documents.')
  : props.chainPending && !props.chain
    ? t('regulator.claim.notePending', 'This is the claim as the licence states it. The licence is being verified to the network\'s genesis.')
  : props.chain
    ? t('regulator.claim.noteUnconfirmed', 'This is the claim as the licence states it. The licence could not be confirmed to the network\'s genesis (see above): do not rely on the claim until it is.')
    : t('regulator.claim.note', 'This is the claim as the licence states it. Frames that hold a certificate check the licence\'s chain to the network\'s genesis themselves.')))
function stepLabel(id: StepId): string {
  switch (id) {
    case 'licence': return t('regulator.chain.licence', 'It is a licence certificate for this frame')
    case 'root': return t('regulator.chain.root', 'The genesis certificate, as the genesis registry itself publishes it')
    case 'agree': return t('regulator.chain.agree', 'The chain the regulator publishes names the same genesis')
    case 'signature': return t('regulator.chain.signature', 'The genesis signed the licence')
    case 'dates': return t('regulator.chain.dates', 'The licence is inside its dates')
    case 'role': return t('regulator.chain.role', 'It carries the regulator role and the key certificates are signed with')
    case 'revocation': return t('regulator.chain.revocation', 'The genesis\'s list says it is active')
    default: return id
  }
}

const ACTING = ['financial']
const isActing = (d: string): boolean => ACTING.includes(d)
function domainName(d: string): string {
  switch (d) {
    case 'financial': return t('regulator.domain.financial', 'financial')
    case 'data_protection': return t('regulator.domain.data_protection', 'data protection')
    case 'ai_act': return t('regulator.domain.ai_act', 'AI Act')
    default: return d
  }
}
const short = (h: string): string => (h.length > 16 ? `${h.slice(0, 8)}…${h.slice(-6)}` : h)
function day(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric' })
}
</script>

<style scoped>
.rgk { display: flex; flex-direction: column; gap: 10px; padding: 14px 16px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 10px; }
.rgk-head { margin-bottom: 10px; }
.rgk-authority { margin: 0; font-size: 1.15rem; font-weight: 500; letter-spacing: 0.01em; }
.rgk-frame { margin: 2px 0 0; opacity: 0.75; font-size: 0.9em; overflow-wrap: anywhere; }
.rgk-dl { display: grid; grid-template-columns: minmax(130px, max-content) 1fr; gap: 6px 16px; margin: 0; align-items: baseline; }
.rgk-dl dt { opacity: 0.7; font-size: 0.9em; }
.rgk-dl dd { margin: 0; display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; overflow-wrap: anywhere; }
.rgk-chip { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.8em; letter-spacing: 0.03em; border: 1px solid currentColor; }
.rgk-chip[data-acting='false'] { opacity: 0.7; }
.rgk-chip[data-state='licensed'], .rgk-chip[data-state='genesis'], .rgk-chip[data-state='passed'], .rgk-chip[data-ok='true'] { color: #7fc58a; }
.rgk-chip[data-state='failed'] { color: #e07a6a; }
.rgk-chip[data-state='unchecked'], .rgk-chip[data-state='pending'] { color: #e0a24a; }
.rgk-chip[data-ok='false'] { color: #e07a6a; }
.rgk-chip[data-demonstration='true'] { color: #e0a24a; }
.rgk-hash { font: 0.82em var(--nc-mono, ui-monospace, monospace); opacity: 0.8; }
.rgk-why { opacity: 0.85; overflow-wrap: anywhere; }
.rgk-steps { flex-basis: 100%; font-size: 0.9em; }
.rgk-steps summary { cursor: pointer; opacity: 0.8; }
.rgk-steps ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 3px; }
.rgk-steps li[data-ok='true'] .rgk-step-state { color: #7fc58a; }
.rgk-steps li[data-ok='false'] .rgk-step-state { color: #e07a6a; }
.rgk-steps li[data-ok='null'] .rgk-step-state { color: #e0a24a; }
.rgk-step-state { display: inline-block; min-width: 8.5em; opacity: 0.9; }
.rgk-note { margin: 0; font-size: 0.85em; opacity: 0.7; }
@media (max-width: 640px) { .rgk-dl { grid-template-columns: 1fr; gap: 0; } .rgk-dl dd { margin-bottom: 8px; } }
</style>
