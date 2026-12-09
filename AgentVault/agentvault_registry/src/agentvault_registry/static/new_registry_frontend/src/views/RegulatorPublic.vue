<!--
  V0674 74-RF1: the Regulator, public (no sign-in). What a regulator frame publishes about itself, and a check anyone can run: paste a certificate and see, verified in this
  browser against the regulator's published key, who issued it, to whom, for what, until when, and whether it is withdrawn. Nothing pasted leaves the browser.

  The page reads three public documents of the registry that serves it (the licence, the authority's binding, the signed withdrawal list), and checks the list's signature
  with the key the licence publishes before it shows a row of it. A registry that is no regulator says so; this page never draws an empty one.
-->
<template>
  <div class="rgp" data-testid="regulator-public">
    <!-- V0679 79-JP: a demonstration authority's own page is framed as one, always: its name and its claim inside the caution frame. -->
    <component :is="claim?.demonstration ? DemonstrationAuthorityFrame : 'div'" class="rgp-authority"
               v-bind="claim?.demonstration ? { note: t('regulator.public.demoNote', 'A demonstration authority, not a real regulator: it authorizes nothing. The certificates it issues are for demonstration only and cover no regulated act.') } : {}">
      <header data-testid="rgp-hero" data-tour="regulator-public-hero">
        <div class="rgp-eyebrow"><Icon name="mdi:scale-balance" :size="14" /> {{ t('regulator.public.eyebrow', 'REGULATOR') }}</div>
        <h1 class="rgp-h1">{{ claim ? claim.authority || claim.name : t('regulator.public.title', 'Regulator') }}</h1>
        <p class="rgp-sub">
          {{ t('regulator.public.sub', 'A regulator frame certifies other frames for the acts a state authority permits. Everything here is published by the regulator itself, and you can check it without trusting this page.') }}
        </p>
      </header>
      <RegulatorClaimCard v-if="claim && state === 'ok'" :claim="claim" :binding="binding" :binding-missing="!bindingDoc" :chain="chain" :chain-pending="chainPending" />
    </component>

    <p v-if="state === 'loading'" class="rgp-muted" role="status" data-testid="rgp-loading">{{ t('regulator.loading', 'Reading…') }}</p>
    <ReadFailedNotice v-else-if="state === 'failed'" :text="t('regulator.public.failed', 'The regulator\'s public documents could not be read just now.')" :retry="load" data-testid="rgp-failed" />
    <section v-else-if="state === 'none'" class="rgp-card" data-testid="rgp-none">
      <h2 class="rgp-h2">{{ t('regulator.public.noneTitle', 'This registry is not a regulator') }}</h2>
      <p class="rgp-muted">{{ t('regulator.public.none', 'Its licence carries no regulator role, so it issues no regulatory certificates and publishes no withdrawal list.') }}</p>
    </section>

    <template v-else-if="claim">

      <section class="rgp-card" data-testid="rgp-verify" data-tour="regulator-verify">
        <h2 class="rgp-h2">{{ t('regulator.public.verifyTitle', 'Verify a certificate') }}</h2>
        <CertificateChecker :key-jwk="claim.key" :regulator-trust-domain="claim.trustDomain" :list="list" :licence="chain" />
      </section>

      <section class="rgp-card" data-testid="rgp-withdrawn" data-tour="regulator-withdrawn">
        <h2 class="rgp-h2">{{ t('regulator.public.withdrawnTitle', 'The certificates it withdrew') }}</h2>
        <WithdrawalListCard :list="list" />
      </section>

      <section class="rgp-card" data-testid="rgp-files" data-tour="regulator-files">
        <h2 class="rgp-h2">{{ t('regulator.public.filesTitle', 'What it publishes') }}</h2>
        <ul class="rgp-files">
          <li><a href="/.well-known/federation-licence.json" target="_blank" rel="noopener">/.well-known/federation-licence.json</a> <span>{{ t('regulator.public.fileLicence', 'its licence and the key its certificates are signed with') }}</span></li>
          <li><a href="/.well-known/theprotocol-regulator.json" target="_blank" rel="noopener">/.well-known/theprotocol-regulator.json</a> <span>{{ t('regulator.public.fileBinding', 'the authority\'s own signed binding of this frame') }}</span></li>
          <li><a href="/.well-known/regulatory-certificates.json" target="_blank" rel="noopener">/.well-known/regulatory-certificates.json</a> <span>{{ t('regulator.public.fileList', 'the signed list of withdrawn certificates') }}</span></li>
        </ul>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import CertificateChecker from '@/components/regulator/CertificateChecker.vue'
import RegulatorClaimCard from '@/components/regulator/RegulatorClaimCard.vue'
import WithdrawalListCard from '@/components/regulator/WithdrawalListCard.vue'
import DemonstrationAuthorityFrame from '@/components/registry/DemonstrationAuthorityFrame.vue'
import { useI18n } from '@/composables/useI18n'
import { useLicenceChain } from '@/composables/useLicenceChain'
import { registryConfigWithin } from '@/composables/useRegistryConfig'
import { readWithdrawalList, type WithdrawalList } from '@/services/regulator/certificate'
import { bindingView, claimOf, regulatorApi, type BindingDoc, type BindingView, type RegulatorClaim } from '@/services/regulator/regulator'

const { t } = useI18n()

const state = ref<'loading' | 'ok' | 'none' | 'failed'>('loading')
const claim = ref<RegulatorClaim | null>(null)
const bindingDoc = ref<BindingDoc | null>(null)
const binding = ref<BindingView | null>(null)
const list = ref<WithdrawalList | null>(null)
const { chain, pending: chainPending, verify: verifyLicence } = useLicenceChain()

async function load() {
  state.value = 'loading'
  try {
    const licence = await regulatorApi.licence()
    const c = claimOf(licence)
    if (!c) { claim.value = null; state.value = 'none'; return }
    claim.value = c
    // the binding and the list are secondary: either failing must not hide the claim, and each says so in its own place.
    // V0674 (the console proof, 18 steps): the signed withdrawal list is published by a REGULATOR frame (/.well-known/regulatory-certificates.json
    // answers 404 anywhere else, on every visit of every visitor: a refused call CrowdSec counts). The public config says whether this frame holds
    // the role (regulator_role_enabled); a frame it says does not is not asked. Unknown (a slow or failed config read, an older registry) asks as before.
    // V0676 76-SF: the authority's binding (/.well-known/theprotocol-regulator.json) is the same kind of document: a frame whose licence still carries a claim
    // but holds no role stores none, and its 404 was asked on every visit too.
    const holdsRole = (await registryConfigWithin()).regulator_role_enabled !== false
    const [b, listJws] = await Promise.all([
      holdsRole ? regulatorApi.binding().catch(() => null) : Promise.resolve(null),
      holdsRole ? regulatorApi.withdrawalList().catch(() => null) : Promise.resolve(null),
    ])
    bindingDoc.value = b
    binding.value = await bindingView(b, c.key)
    list.value = await readWithdrawalList(listJws, c.key)
    state.value = 'ok'
    verifyLicence(licence)
  } catch {
    state.value = 'failed'
  }
}

onMounted(load)
</script>

<style scoped>
.rgp { max-width: 920px; margin: 0 auto; padding: 20px 16px 48px; display: flex; flex-direction: column; gap: 18px; font-weight: 300; }
.rgp-eyebrow { display: flex; align-items: center; gap: 6px; font-size: 0.78rem; letter-spacing: 0.16em; opacity: 0.75; }
.rgp-h1 { margin: 6px 0 4px; font-size: 1.7rem; font-weight: 300; letter-spacing: 0.01em; }
.rgp-sub { margin: 0; max-width: 62ch; opacity: 0.8; }
.rgp-h2 { margin: 0 0 8px; font-size: 1.02rem; font-weight: 500; letter-spacing: 0.03em; }
.rgp-card { padding: 14px 16px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 10px; }
.rgp-muted { margin: 0; opacity: 0.75; }
.rgp-authority { display: flex; flex-direction: column; gap: 14px; }
.rgp-authority :deep(.daf-body) { display: flex; flex-direction: column; gap: 14px; }
.rgp-files { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.rgp-files li { display: flex; flex-wrap: wrap; gap: 2px 12px; align-items: baseline; }
.rgp-files a { font: 0.88em var(--nc-mono, ui-monospace, monospace); color: var(--nc-primary, #6fb3d9); overflow-wrap: anywhere; }
.rgp-files span { opacity: 0.7; font-size: 0.9em; }
</style>
