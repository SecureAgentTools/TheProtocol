<script setup lang="ts">
import { registryLogo } from '@/services/peerAssets'
import { safeExternalUrl } from '@/utils/safeUrl'
import { appLocale } from '@/services/appLocale'
// SovereignRegistryCard — reusable, read-only viewer for a v0.4 Registry Card.
// (formerly RegistryCardModal). Shows the FULL signed card for a registry —
// the local one or a federated peer — fetched via registryCardView (public
// endpoint). Self-contained teleported overlay, AAA+ "sovereign codex" aesthetic.
// Reused by AgentWorld, GalacticMap, UniverseView and Discovery on node/orb click.
import { ref, watch, computed, defineAsyncComponent } from 'vue'
import { Teleport } from 'vue'
import { registryCardView, type RegistrySourceEnvelope } from '@/services/api/registryCardView'
import { licenceLabel as licLabel, licenceOk as licOk, licenceRow } from '@/services/licenceVerdict'
import FlareEncirclement from '@/components/common/FlareEncirclement.vue'
import UserAvatar from '@/components/common/UserAvatar.vue'
import RegistryCardView from '@/components/registry/RegistryCardView.vue'
import RegistryPlate from '@/components/registry/RegistryPlate.vue'
import DemonstrationAuthorityFrame from '@/components/registry/DemonstrationAuthorityFrame.vue'
import { regulationLines, regulatorDomains, lineStatements, cardModes, certificateEntries, demonstrationCertifies,
  type RegulationLine, type Holding } from '@/services/registryCard/regulation'
import { verifyCertificate, directDeps, type VerifyResult, type VerifyVerdict } from '@/services/registryCard/verify'
import { jwsHash } from '@/services/regulator/certificate'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useCardPlate } from '@/services/registryCard/usePlate'
import { useI18n } from '@/composables/useI18n'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { regulatedActWords } from '@/services/permissionLabel'

// §VCSIGN: lazy — this component rides inside the GPU views' stacks, and the
// attestation modal only matters after a click on a countersigned chip.
const ContractAttestationModal = defineAsyncComponent(() =>
  import('@/components/common/ContractAttestationModal.vue'))

import { useFederationTopology } from '@/composables/useFederationTopology'
import { hasAdminFlag } from '@/composables/usePermissions'
import { cardCertificates } from '@/services/regulatory'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  show: boolean
  peerName?: string | null     // source registry name; null/"Local" → this registry
  fallbackName?: string | null // shown in the header while loading
}>()
const emit = defineEmits<{ 'update:show': [v: boolean] }>()
const { t, tp } = useI18n()
// V0680 80-MP items 5 and 6: a regulated act is drawn in the one label map's words (regulatedAct.*), its API id only on hover, as 77-RW
// ruled for the regulator pages; an act the map does not know keeps the profile's own label (and, with none, reads by its id)
const { actLabel, actTitle } = useRegulatedAct()
const actLine = (l: { action: string, label: string, i18nKey?: string | null }): string => {
  // the map's words run inside a sentence ("the purchase lane"); where they head a line, their first letter is a capital
  const words = regulatedActWords(l.action) ? actLabel(l.action) : (l.i18nKey ? t(l.i18nKey, l.label) : l.label)
  return words.charAt(0).toLocaleUpperCase(appLocale()) + words.slice(1)
}

const loading = ref(false)
const error = ref<string | null>(null)
const env = ref<RegistrySourceEnvelope | null>(null)
let lastKey = ''

function close() { emit('update:show', false) }

async function load() {
  const key = (props.peerName || '').trim().toLowerCase()
  if (env.value && lastKey === key) return       // cached for this source
  loading.value = true; error.value = null; env.value = null
  try {
    env.value = await registryCardView.fetchSource(props.peerName)
    lastKey = key
  } catch (e: any) {
    error.value = e?.response?.status === 404
      ? 'This registry has not shared a signed card yet.'
      : 'Could not load the registry card.'
  } finally { loading.value = false }
}

watch(() => props.show, (s) => { if (s) { load(); if (canReadPeerTrust.value) fetchTopology().catch(() => {}) } })

function onKey(e: KeyboardEvent) { if (e.key === 'Escape' && props.show) close() }
watch(() => props.show, (s) => {
  if (typeof window === 'undefined') return
  if (s) window.addEventListener('keydown', onKey)
  else window.removeEventListener('keydown', onKey)
})

// ── card accessors ─────────────────────────────────────────────────────────
const card = computed<any>(() => env.value?.card || {})
const ident = computed(() => card.value.identity || {})
const op = computed(() => card.value.operator || {})
const vis = computed(() => card.value.visual || {})
const fed = computed(() => card.value.federation || {})
// §FEDLICENCE (2026-09-28): the derived, signed network licence (and on an operator its own operator licence)
const lic = computed(() => ((fed.value as any).licence || {}) as Record<string, any>)
const opLic = computed(() => (lic.value.operator || null) as Record<string, any> | null)
const stats = computed(() => card.value.stats || {})
const commit = computed(() => card.value.commitments || {})
const life = computed(() => card.value.lifecycle || {})
// The registry's OWN declaration of the feature scope it runs, signed into its card.
// Absent block = no profile declared (which is a different statement from 'all allowed').
const juris = computed<any>(() => (card.value as any)?.compliance?.jurisdiction_profile || null)
// REGAUTH (card v0.6): declared regulated actions + recorded regulatory
// authorizations. Authorizations publish even without a profile (they are an
// attestation in their own right), so the section keys on either.
const regAuths = computed<any[]>(() => (card.value as any)?.compliance?.regulatory_authorizations || [])
// V0674 74-RF2: the regulator(s) this frame's card names: the regulatory certificates it publishes, read from the card (services/regulatory.ts); not verified here
const regCerts = computed(() => cardCertificates(card.value))
// §VCSIGN: the countersigned chip opens the attestation contract, fetched from
// the card's OWN registry, and re-verifies its digest in this browser.
const attestShow = ref(false)
const attestCid = ref<string | null>(null)
const attestRef = ref<string | null>(null)
// §TRUSTWIRE — our own Bayesian observation of this peer, read from OUR peer row rather than from
// the card we just fetched. Three states, never two: a peer nobody has transacted with is
// UNMEASURED and must not wear the colour of a peer we have downgraded.
// The row reads the ADMIN topology rail (admin_federation); the public topology carries no trust evidence. So only a
// viewer holding the flag asks: a visitor asking was a 401 on every card opened on the public Discovery page, and a
// signed-in non-admin was refused 403 and shown "unmeasured" from a public row that never carried the numbers.
const auth = useAuthStore()
const canReadPeerTrust = computed(() => hasAdminFlag(auth.user, 'federation'))
const { allPeers, fetchTopology } = useFederationTopology({ admin: true })
const peerTrust = computed(() => {
  if (!canReadPeerTrust.value) return null
  const name = (props.peerName || '').trim().toLowerCase()
  if (!name) return null
  const row: any = (allPeers.value || []).find(
    (p: any) => String(p?.name || '').trim().toLowerCase() === name)
  if (!row) return null
  // Neither the verdict nor the interaction count: a public row (the composable's fallback when the rail refuses
  // a flag the frontend believed in). It carries no evidence, so it is not graded at all.
  if (!(row.trust && typeof row.trust === 'object') && !('total_interactions' in row)) return null
  const n = Number(row.total_interactions ?? 0) || 0

  // §TRUSTPOLICY (2026-09-11) — ONE MODEL, ONE IMPLEMENTATION. The topology rail now carries the
  // backend's verdict, computed against THIS FRAME'S declared thresholds. This block used to be a
  // THIRD opinion on the same question (after the evaluator and FederationDiscovery), with 75/40
  // cut-offs that belonged to nobody's policy, so a frame that tightened its thresholds would see
  // the number go amber on one screen and stay green on another.
  const v: any = row.trust
  if (v && typeof v === 'object' && v.state && v.state !== 'unavailable') {
    if (v.state === 'unmeasured') {
      return { text: 'unmeasured', cls: 'rcm-trust--unmeasured', hint: String(v.reason || '') }
    }
    const pctV = Math.round((Number(row.bayesian_discount ?? 0.5) || 0.5) * 100)
    return {
      text: v.state === 'ok' ? `${pctV}%` : `${pctV}% · ${v.state}`,
      cls: v.state === 'restricted' || v.state === 'suspended' ? 'rcm-trust--low'
        : v.state === 'warn' ? 'rcm-trust--mid' : 'rcm-trust--good',
      hint: String(v.reason || '') + (v.enforced ? '' : ' (observing only — this frame is not acting on it)'),
    }
  }

  if (!n) {
    return {
      text: 'unmeasured', cls: 'rcm-trust--unmeasured',
      hint: 'No settled cross-registry interaction with this peer has been recorded yet. An absence of evidence, not a judgement.',
    }
  }
  const lost = Number(row.disputes_lost_with ?? 0) || 0
  const pct = Math.round((Number(row.bayesian_discount ?? 0.5) || 0.5) * 100)
  return {
    text: `${pct}%`,
    cls: pct >= 75 ? 'rcm-trust--good' : pct >= 40 ? 'rcm-trust--mid' : 'rcm-trust--low',
    hint: `Beta(1,1) point estimate over ${n} settled interactions, ${lost} of which we lost a dispute on. Our own observation, not this registry's claim.`,
  }
})

const isLocalSource = computed(() => !props.peerName || /^local$/i.test(String(props.peerName)))
// §FEDLICENCE (agentvault2-a4's review item 5): a peer signs its own card, so for a peer the licence row shows THIS
// registry's verdict (the envelope, from our peer row) and the card's own value on a row of its own; the rule lives in
// services/licenceVerdict.ts. On self the card's block IS our own derivation.
const licIsSelf = computed(() => env.value?.is_self === true)
const licRow = computed(() => licenceRow({
  isSelf: licIsSelf.value,
  cardState: lic.value.state,
  ourState: env.value?.licence_state,
  ourReason: env.value?.licence_reason,
  ourCheckedAt: env.value?.licence_checked_at,
  // an operator's card carries its frame's licence (and its own operator licence beside it); operators share their
  // frame's trust domain, so the card's own trust domain names that frame
  ridesFrame: opLic.value && opLic.value.hash ? String(ident.value.trust_domain || lic.value.network || '') : null,
}))
const LIC_TONE_CLASS: Record<string, string> = { ok: 'rcm-ok', refused: 'rcm-bad', neutral: 'rcm-dim', unmeasured: 'rcm-unmeasured' }
const attestBase = computed(() => {
  if (isLocalSource.value) return ''
  const pu = ident.value.public_url
  try { if (pu) { const p = new URL(pu); return `${p.protocol}//${p.hostname}` } } catch { /* fall through */ }
  return ''
})
function openAttestation(a: any) {
  attestCid.value = a.contract_ref || null
  attestRef.value = a.reference_id || null
  attestShow.value = true
}
// Quarantine is the single most consequential fact on a peer's card and it was not rendered
// anywhere: a quarantined registry is severed from the economic rails. Surface it loudly.
const lifeStatus = computed(() => String((card.value.lifecycle || {}).status || '').toLowerCase())
const isQuarantined = computed(() => lifeStatus.value.includes('quarantin') || lifeStatus.value === 'blacklisted')
const sig = computed(() => card.value.signature || {})
// V0677 77-KP: the card's plates, each certificate checked in this browser (an unopened card fetches nothing)
const plate = useCardPlate(computed(() => (env.value?.card ? env.value.card : null)))
// V0679 79-JP: everything that can be regulated, each with this registry's state and who holds it (services/registryCard/regulation.ts); a demonstration
// authority's lines are drawn in its caution frame (DemonstrationAuthorityFrame)
// V0679 79-JS: the acts and domains in this registry's own catalogue (registry-config `regulation_catalogue`), its copy for an older registry
const { config: regCfg } = useRegistryConfig()
const regCatalogue = computed(() => (regCfg.value as any)?.regulation_catalogue)
const regLines = computed(() => regulationLines(card.value, regCerts.value.certificates, plate.plates.value, Date.now(), regCatalogue.value))
const regDomains = computed(() => regulatorDomains(regCatalogue.value))
// V0680 80-RC: the two regulation gates' modes, from this registry's own configuration and only for its own card (a card does not state
// them: its shapes are frozen); each certificate once with every act it names; the section framed when a demonstration authority certifies
const regModes = computed(() => cardModes(card.value, isLocalSource.value ? regCfg.value : null))
const regEntries = computed(() => certificateEntries(regCerts.value.certificates, regCatalogue.value))
const demoCertifies = computed(() => demonstrationCertifies(regLines.value))
// V0685 85-LA4: a certificate is drawn once, in "Regulated by"; what its holdings under the acts share (its authority's own page, whether its
// signature was checked here) is read from the first of them and drawn with the certificate, never again under each act it covers
const holdingByJws = computed(() => {
  const m: Record<string, Holding> = {}
  for (const l of regLines.value) for (const h of l.holdings) if (h.jws && !m[h.jws]) m[h.jws] = h
  return m
})
// the one-line reference under an act: the first twelve characters of the certificate's id, as the certificate's own row shows it
function certRef(h: Holding): string { return h.jws && certIds.value[h.jws] ? certIds.value[h.jws].slice(0, 12) + '…' : '…' }
// each certificate's id: the sha256 of its text, as the regulator's own checker names it (computed in this browser)
const certIds = ref<Record<string, string>>({})
watch(() => regCerts.value.certificates.map((c) => c.jws), async (list) => {
  const out: Record<string, string> = {}
  for (const j of list) {
    try { out[j] = await jwsHash(j) } catch { /* no id is shown rather than a wrong one */ }
  }
  certIds.value = out
}, { immediate: true })
function lineSays(l: RegulationLine) { return lineStatements(l, regModes.value, certIds.value) }
// the Verify door: checked in this browser against the issuing regulator's own documents (services/registryCard/verify.ts)
const certChecking = ref<Record<string, boolean>>({})
const certVerdicts = ref<Record<string, VerifyResult>>({})
async function verifyOne(jws: string) {
  certChecking.value = { ...certChecking.value, [jws]: true }
  try {
    const r = await verifyCertificate(jws, await directDeps())
    certVerdicts.value = { ...certVerdicts.value, [jws]: r }
  } finally {
    certChecking.value = { ...certChecking.value, [jws]: false }
  }
}
const ANSWER: Record<string, string> = {
  valid: t('sovereignRegistryCard.regulation.answer.valid', 'VALID'),
  not_valid: t('sovereignRegistryCard.regulation.answer.notValid', 'NOT VALID'),
  cannot_tell: t('sovereignRegistryCard.regulation.answer.cannotTell', 'CANNOT BE CHECKED HERE'),
}
const VERDICT: Record<VerifyVerdict, [string, string]> = {
  in_force: ['sovereignRegistryCard.regulation.verdict.inForce', 'In force: signed by its regulator, whose licence verifies to the network\'s genesis; within its period; not withdrawn.'],
  withdrawn: ['sovereignRegistryCard.regulation.verdict.withdrawn', 'Withdrawn by its regulator.'],
  expired: ['sovereignRegistryCard.regulation.verdict.expired', 'Expired.'],
  not_yet_valid: ['sovereignRegistryCard.regulation.verdict.notYetValid', 'Not valid yet: its period has not begun.'],
  forged: ['sovereignRegistryCard.regulation.verdict.forged', 'The signature does not verify with the key its regulator publishes.'],
  wrong_regulator: ['sovereignRegistryCard.regulation.verdict.wrongRegulator', 'It names a regulator other than the one whose key signs it.'],
  licence_failed: ['sovereignRegistryCard.regulation.verdict.licenceFailed', 'The regulator\'s licence does not verify to the network\'s genesis.'],
  malformed: ['sovereignRegistryCard.regulation.verdict.malformed', 'This text is not a certificate a registry would issue.'],
  not_a_regulator: ['sovereignRegistryCard.regulation.verdict.notARegulator', 'Its issuer\'s licence holds no regulator role.'],
  genuine_unchecked: ['sovereignRegistryCard.regulation.verdict.genuineUnchecked', 'The signature verifies, but not everything could be checked here: {parts}.'],
  unverifiable: ['sovereignRegistryCard.regulation.verdict.unverifiable', 'This browser cannot check an Ed25519 signature.'],
  regulator_unknown: ['sovereignRegistryCard.regulation.verdict.regulatorUnknown', 'The regulator\'s address is not known here.'],
  regulator_unreadable: ['sovereignRegistryCard.regulation.verdict.regulatorUnreadable', 'The regulator\'s documents could not be read just now.'],
  empty: ['sovereignRegistryCard.regulation.verdict.empty', 'There is no certificate to check.'],
}
const CHECK: Record<string, string> = {
  format: t('sovereignRegistryCard.regulation.check.format', 'its text'),
  type: t('sovereignRegistryCard.regulation.check.type', 'its kind'),
  key: t('sovereignRegistryCard.regulation.check.key', 'the key it names'),
  signature: t('sovereignRegistryCard.regulation.check.signature', 'the signature'),
  regulator: t('sovereignRegistryCard.regulation.check.regulator', 'the regulator it names'),
  licence: t('sovereignRegistryCard.regulation.check.licence', 'the regulator\'s licence, to the genesis'),
  period: t('sovereignRegistryCard.regulation.check.period', 'its period'),
  withdrawn: t('sovereignRegistryCard.regulation.check.withdrawn', 'the withdrawal list'),
}
function verdictText(r: VerifyResult): string {
  const said = VERDICT[r.verdict]
  const parts = (r.unchecked || []).map((c) => CHECK[c] || c).join(', ')
  return said ? tp(said[0], said[1], { parts }) : String(r.verdict)
}
const REG_STATE: Record<string, string> = {
  held: t('sovereignRegistryCard.regulation.held', 'held'),
  held_demonstration: t('sovereignRegistryCard.regulation.heldDemo', 'held from a demonstration authority'),
  recorded: t('sovereignRegistryCard.regulation.recorded', 'authorization recorded by the operator'),
  none: t('sovereignRegistryCard.regulation.none', 'none held'),
}

const headerName = computed(() =>
  ident.value.display_name || ident.value.registry_name || env.value?.name || props.fallbackName || 'Registry')
const tier = computed(() => ident.value.tier || null)
const persona = computed(() => vis.value.persona || vis.value.tagline || null)
const verified = computed(() => env.value?.card_signature_verified === true)
const sovereign = computed(() => fed.value.is_sovereign_frame === true || /sovereign|mainframe/i.test(String(tier.value || '')))
const orbC = computed(() => vis.value.orb_color || '#00d2d2')
const orbG = computed(() => vis.value.orb_glow_color || orbC.value)
const orbStyle = computed(() => ({
  background: `radial-gradient(circle at 34% 28%, #ffffffcc, ${orbC.value} 62%, ${orbG.value})`,
  boxShadow: `0 0 22px ${orbG.value}, 0 0 48px ${orbG.value}66, inset 0 0 14px #ffffff55`,
}))
const haloStyle = computed(() => ({
  background: `conic-gradient(from 0deg, ${orbC.value}00, ${orbG.value}cc, ${orbC.value}00 60%)`,
}))
const heroTint = computed(() => ({
  background: `radial-gradient(120% 160% at 0% 0%, ${orbG.value}22, transparent 55%),
               linear-gradient(110deg, ${orbC.value}1f, transparent 62%)`,
}))
// T10 (Batch B P5 O2): the card's logo is drawn by NAME from this registry's route (services/peerAssets.registryLogo) when the card is a PEER's: a registry's icon_url is a
// path on its own origin, and this modal used to draw an absolute card icon as it was (every reader's browser dialled it) and a relative one against the card's public host
// (a refused address for a peer on this host). The registry's own card (the local source) keeps its own origin.
const resolvedIconUrl = computed<string | undefined>(() =>
  registryLogo(props.peerName, vis.value.icon_url, ident.value.public_url, isLocalSource.value))   // the source's name as the topology knows it, never the card's own claim (a relayed row could carry the same)

// ── formatting helpers ───────────────────────────────────────────────────────
function dt(v: any): string { if (!v) return '—'; try { return new Date(v).toLocaleString(appLocale()) } catch { return String(v) } }
function pct(v: any): string { return (v === null || v === undefined || v === '') ? '—' : `${v}%` }
function shortHash(h: any): string { return typeof h === 'string' && h.length > 16 ? h.slice(0, 16) + '…' : String(h || '—') }
function val(v: any): string {
  if (v === null || v === undefined || v === '') return '—'
  // §2026-06-14 — objects (e.g. operator.support_contact = {email, matrix, signal})
  // were rendered via String() → "[object Object]". Surface the useful string bits.
  if (typeof v === 'object') {
    const parts = Object.values(v).filter((x) => typeof x === 'string' && x.trim())
    return parts.length ? parts.join(' · ') : '—'
  }
  return String(v)
}
const copied = ref(false)
async function copy(s?: string | null) { try { if (s) { await navigator.clipboard.writeText(s); copied.value = true; setTimeout(() => copied.value = false, 1200) } } catch { /* ignore */ } }
</script>

<template>
  <Teleport to="body">
    <transition name="rcm-fade">
      <div v-if="show" class="rcm-overlay" @click.self="close">
        <div class="rcm-panel" :class="{ 'rcm-panel--sov': sovereign }" role="dialog" aria-label="Registry card" @click.stop>

          <!-- Hero header -->
          <header class="rcm-hero" :style="heroTint">
            <div class="rcm-hero-sheen"></div>
            <div class="rcm-orbwrap">
              <!-- Restore the registry's encirclement flare (blackhole/glitch/etc.)
                   — the signature sovereign visual. Falls back to icon, then orb. -->
              <FlareEncirclement
                v-if="vis.flare_encirclement_variant"
                tier="shadow_chancellor"
                :variant="vis.flare_encirclement_variant"
                :overlay="vis.flare_encirclement_overlay || null"
                :avatar-url="resolvedIconUrl"
                :initials="(headerName || 'R').slice(0,2).toUpperCase()"
                size="lg"
              />
              <UserAvatar
                v-else-if="vis.icon_url"
                :avatar-url="resolvedIconUrl"
                :display-name="headerName"
                size="lg"
              />
              <template v-else>
                <div class="rcm-halo" :style="haloStyle"></div>
                <div class="rcm-orb" :style="orbStyle"></div>
              </template>
            </div>
            <div class="rcm-hero-main">
              <div class="rcm-hero-titlerow">
                <h2 class="rcm-title">{{ headerName }}</h2>
                <span v-if="tier" class="rcm-tier" :class="{ 'rcm-tier--sov': sovereign }">{{ tier }}</span>
                <span v-if="env && env.is_self" class="rcm-selfchip">this registry</span>
              </div>
              <div v-if="persona" class="rcm-persona">{{ persona }}</div>
              <div class="rcm-hero-chips">
                <span v-if="ident.trust_domain" class="rcm-hpill rcm-hpill--td" :title="'Trust domain'">{{ ident.trust_domain }}</span>
                <span v-if="ident.software_version" class="rcm-hpill" :title="'Software version'">{{ ident.software_version }}</span>
                <span v-if="ident.founded_at" class="rcm-hpill" :title="'Founded'">since {{ new Date(ident.founded_at).getFullYear() }}</span>
              </div>
              <!-- V0677 77-KP: the plate, drawn only from a certificate (or a regulator frame's licence) that verified in this browser -->
              <RegistryPlate :plates="plate.plates.value" :frame="plate.frame.value" />
            </div>
            <div class="rcm-hero-right">
              <!-- §TRUSTWIRE (2026-09-10) — OUR observed trust in this peer. It sits apart from the
                   signed seal on purpose: everything else on this card is what THEY publish about
                   themselves, and this one line is what WE have observed about them. It is never on
                   their registry card, and it never could be. -->
              <div v-if="!isLocalSource && peerTrust" class="rcm-trust" :class="peerTrust.cls" :title="peerTrust.hint">
                <span class="rcm-trust-lbl">our trust</span>
                <span class="rcm-trust-val" data-testid="rcm-peer-trust">{{ peerTrust.text }}</span>
              </div>
              <div v-if="env" class="rcm-seal" :class="verified ? 'rcm-seal--ok' : 'rcm-seal--warn'"
                   :title="'Card signature ' + (verified ? 'verified · ' + (sig.alg || '') : 'not verified')">
                <span class="rcm-seal-glyph">{{ verified ? '🛡' : '⚠' }}</span>
                <span class="rcm-seal-txt">{{ verified ? 'SIGNED' : 'UNVERIFIED' }}</span>
                <span v-if="verified && sig.alg" class="rcm-seal-alg">{{ sig.alg }}</span>
              </div>
            </div>
            <button class="rcm-x" @click="close" aria-label="Close">✕</button>
          </header>

          <!-- Body -->
          <div class="rcm-body">
            <div v-if="loading" class="rcm-state">
              <div class="rcm-spinner"></div><span>Loading sovereign card…</span>
            </div>
            <div v-else-if="error" class="rcm-state rcm-state--err">{{ error }}</div>

            <template v-else-if="env">
              <div v-if="isQuarantined" class="rcm-quarantine" role="alert">
                <strong>{{ lifeStatus.toUpperCase() }}</strong>
                <span>This registry is severed from the federated economic rails.<template v-if="life.quarantine_reason"> Reason: {{ life.quarantine_reason }}.</template></span>
              </div>

              <!-- V0685 85-LA4 (design 5.6): the identity section first, above the regulation sections and their certificates -->
              <RegistryCardView class="rcm-identity" data-testid="rcm-identity" :card="card" :signature-verified="env.card_signature_verified ?? null" :only="['identity']" />

              <div class="rcm-grid">
                <!-- V0677 77-KC: the card's own fields are drawn once, whole, by RegistryCardView; what stays here is this
                     registry's view of the card: its licence verdict (from our own peer row for a peer), never the card's claim.
                     V0680 80-MP made it a compact strip across both columns; V0685 85-LA4 (design 5.6) puts that strip first in the grid,
                     under the identity section and above the first certificate, because it answers whether this registry accepts the card. -->
                <section class="rcm-sec rcm-sec--ours" v-if="licRow || (opLic && opLic.hash)" data-testid="rcm-our-view">
                  <h3 class="rcm-sec-h"><i class="rcm-bar rcm-bar--fed"></i>{{ t('sovereignRegistryCard.ourView', 'Our view') }}</h3>
                  <dl>
                    <!-- §FEDLICENCE (2026-09-28): three different licences meet on this card, so each row names its own. -->
                    <div class="rcm-row" v-if="licRow" data-testid="rcm-licence"><dt>Network licence</dt><dd :title="licRow.hint"><span :class="LIC_TONE_CLASS[licRow.tone]" data-testid="rcm-licence-verdict">{{ licRow.text }}</span><span class="rcm-dim" v-if="!licIsSelf"> · our verdict</span><span class="rcm-dim" v-if="licIsSelf && lic.plan && lic.state !== 'genesis'"> · {{ lic.plan }}</span><span class="rcm-dim" v-if="licIsSelf && lic.issuer && lic.state !== 'genesis'"> · signed by {{ lic.issuer }}</span></dd></div>
                    <div class="rcm-row" v-if="licRow && licRow.cardSays" data-testid="rcm-licence-card-says"><dt>As the card states</dt><dd><span class="rcm-dim">{{ licRow.cardSays }}</span><span class="rcm-dim" v-if="lic.plan && lic.state !== 'genesis'"> · {{ lic.plan }}</span><span class="rcm-dim" v-if="lic.issuer && lic.state !== 'genesis'"> · signed by {{ lic.issuer }}</span></dd></div>
                    <div class="rcm-row" v-if="opLic && opLic.hash" data-testid="rcm-operator-licence"><dt>Operator licence</dt><dd><span :class="licIsSelf && licOk(opLic.state) ? 'rcm-ok' : 'rcm-dim'">{{ licLabel(opLic.state) }}</span><span class="rcm-dim" v-if="opLic.plan"> · {{ opLic.plan }}</span> <span class="rcm-mono rcm-dim" :title="opLic.hash">{{ shortHash(opLic.hash) }}</span><span class="rcm-dim" v-if="!licIsSelf"> · as the card states</span></dd></div>
                  </dl>
                </section>
                <!-- V0674 74-RF2: who regulates this frame, from the certificates its card publishes (compliance.regulatory_certificates).
                     V0680 80-RC: each certificate once, with its id (the sha256 of its text, as the regulator's own checker names it), every act it
                     names (one id stands for all of them), and a Verify door that checks it in this browser against its regulator's own published key
                     (services/registryCard/verify.ts). -->
                <section class="rcm-sec" v-if="regCerts.certificates.length || regCerts.unreadable" data-testid="rcm-regulator">
                  <h3 class="rcm-sec-h"><i class="rcm-bar rcm-bar--commit"></i>Regulated by</h3>
                  <component :is="e.certificate.demonstration ? DemonstrationAuthorityFrame : 'div'" v-for="(e, i) in regEntries" :key="i"
                             v-bind="e.certificate.demonstration ? { note: t('sovereignRegistryCard.regulation.demoCertNote2', 'Issued by a demonstration authority: a demonstration certificate. It authorizes nothing, and outside a sandbox it is never cover for a regulated act.') } : {}">
                    <dl data-testid="rcm-regulator-row" :data-state="e.certificate.state" :data-certificate="certIds[e.certificate.jws] || ''">
                      <div class="rcm-row"><dt>Regulator</dt><dd>{{ val(e.certificate.regulator) }}<template v-if="e.certificate.regulatorTrustDomain && e.certificate.regulatorTrustDomain !== e.certificate.regulator"> <span class="rcm-mono">({{ e.certificate.regulatorTrustDomain }})</span></template>
                        <span v-if="e.certificate.coHosted" class="rcm-regtier" data-testid="rcm-regulator-cohosted" title="The regulator runs on the same host as this frame">same host</span>
                        <span v-if="e.certificate.demonstration" class="rcm-regtier rcm-regtier--demo" data-testid="rcm-regulator-demonstration" :title="t('sovereignRegistryCard.demoTitle2', 'A demonstration regulator issued this certificate: it authorizes nothing')">{{ t('sovereignRegistryCard.demonstration', 'DEMONSTRATION') }}</span>
                        <span v-if="holdingByJws[e.certificate.jws] && !holdingByJws[e.certificate.jws].verified" class="rcm-dim" data-testid="rcm-certificate-unverified" :title="t('sovereignRegistryCard.regulation.unverifiedTitle', 'Read from the certificate the card publishes; its signature has not been checked in this browser')"> · {{ t('sovereignRegistryCard.regulation.unverified', 'as the card states') }}</span></dd></div>
                      <div class="rcm-row" v-if="holdingByJws[e.certificate.jws]?.page" data-testid="rcm-certificate-page"><dt>{{ t('sovereignRegistryCard.regulation.page', 'Its page') }}</dt><dd><a :href="holdingByJws[e.certificate.jws].page!" target="_blank" rel="noopener noreferrer" data-testid="rcm-certificate-page-link">{{ holdingByJws[e.certificate.jws].page!.replace(/^https:\/\//, '').replace(/\/ui\/#\/regulator$/, '') }}</a></dd></div>
                      <div class="rcm-row" data-testid="rcm-certificate-id"><dt>{{ t('sovereignRegistryCard.regulation.certificateId', 'Certificate id') }}</dt>
                        <dd class="rcm-mono rcm-certid" :title="t('sovereignRegistryCard.regulation.certificateIdTitle', 'The sha256 of the certificate\'s text: the id the regulator\'s own page shows for it')">{{ certIds[e.certificate.jws] || t('regulator.loading', 'Reading…') }}</dd></div>
                      <div class="rcm-row" v-if="e.acts.length" data-testid="rcm-certificate-acts"><dt>{{ t('sovereignRegistryCard.regulation.names', 'Names') }}</dt>
                        <dd><template v-for="(a, j) in e.acts" :key="a">{{ j ? ' · ' : '' }}<span :title="actTitle(a)" :data-act="a">{{ actLabel(a) }}</span></template><span v-if="e.acts.length > 1" class="rcm-dim" data-testid="rcm-certificate-one-id"> · {{ tp('sovereignRegistryCard.regulation.oneIdForAll', 'one certificate id for all {n}', { n: e.acts.length }) }}</span></dd></div>
                      <div class="rcm-row"><dt>Scope</dt><dd>{{ val(e.certificate.jurisdiction) }}<template v-if="e.certificate.domain"> · {{ e.certificate.domain }}</template></dd></div>
                      <div class="rcm-row"><dt>Valid</dt><dd><template v-if="e.certificate.issuedAt">{{ dt(e.certificate.issuedAt) }} to </template>{{ e.certificate.expiresAt ? dt(e.certificate.expiresAt) : '—' }}
                        <span v-if="e.certificate.state === 'expired'" class="rcm-regmode rcm-regmode--enforce">expired</span></dd></div>
                      <div class="rcm-row" data-testid="rcm-verify-row"><dt>{{ t('sovereignRegistryCard.regulation.verify', 'Verify') }}</dt>
                        <dd>
                          <button type="button" class="rcm-verify" data-testid="rcm-verify" :disabled="certChecking[e.certificate.jws] === true" @click.stop="verifyOne(e.certificate.jws)">
                            {{ certChecking[e.certificate.jws] === true ? t('sovereignRegistryCard.regulation.verifying', 'Checking…') : (certVerdicts[e.certificate.jws] ? t('sovereignRegistryCard.regulation.verifyAgain', 'Check again') : t('sovereignRegistryCard.regulation.verifyNow', 'Verify')) }}
                          </button>
                          <template v-if="certVerdicts[e.certificate.jws]">
                            <span class="rcm-verdict" :class="'rcm-verdict--' + certVerdicts[e.certificate.jws].answer" data-testid="rcm-verify-answer" :data-answer="certVerdicts[e.certificate.jws].answer" :data-verdict="certVerdicts[e.certificate.jws].verdict">{{ ANSWER[certVerdicts[e.certificate.jws].answer] }}</span>
                            <span class="rcm-dim rcm-verify-why" data-testid="rcm-verify-why">{{ verdictText(certVerdicts[e.certificate.jws]) }}</span>
                            <ul v-if="certVerdicts[e.certificate.jws].checks.length" class="rcm-checks" data-testid="rcm-verify-checks">
                              <li v-for="c in certVerdicts[e.certificate.jws].checks" :key="c.id" :data-check="c.id" :data-ok="c.ok === null ? 'unchecked' : String(c.ok)">
                                <span :class="c.ok === true ? 'rcm-ok' : c.ok === false ? 'rcm-bad' : 'rcm-dim'">{{ c.ok === true ? '✓' : c.ok === false ? '✗' : '–' }}</span> {{ CHECK[c.id] || c.id }}
                              </li>
                            </ul>
                            <span v-if="certVerdicts[e.certificate.jws].origin" class="rcm-dim rcm-checked-at" data-testid="rcm-verify-origin">{{ tp('sovereignRegistryCard.regulation.checkedAt', 'Read from the regulator\'s own address, {origin}', { origin: certVerdicts[e.certificate.jws].origin }) }}</span>
                          </template>
                        </dd></div>
                    </dl>
                  </component>
                  <p v-if="regCerts.unreadable" class="rcm-note" data-testid="rcm-regulator-unread">{{ regCerts.unreadable }} certificate{{ regCerts.unreadable === 1 ? '' : 's' }} on this card could not be read here and {{ regCerts.unreadable === 1 ? 'is' : 'are' }} not shown.</p>
                  <p class="rcm-note" data-testid="rcm-regulator-note">{{ t('sovereignRegistryCard.regulation.regulatorNote', 'Each certificate is its regulator\'s own signed statement, published whole on this card. Verify checks it in this browser: its signature against the key the regulator publishes in its licence, read at the regulator\'s own address; that licence to the network\'s genesis; its period; and the regulator\'s signed withdrawal list. The certificate id is the sha256 of the certificate\'s text, the id the regulator\'s own page shows. TheProtocol certifies and endorses nothing about any regulator or frame.') }}</p>
                </section>

                <!-- V0679 79-JP: a regulator frame's own card: the authority its licence's role claim names (verified to the genesis in this browser,
                     services/registryCard/plate.ts), framed DEMONSTRATION AUTHORITY when the genesis signed the claim as a demonstration. -->
                <section class="rcm-sec" v-if="plate.frame.value" data-testid="rcm-authority">
                  <h3 class="rcm-sec-h"><i class="rcm-bar rcm-bar--commit"></i>{{ t('sovereignRegistryCard.regulation.authorityHead', 'Regulator frame') }}</h3>
                  <component :is="plate.frame.value.demonstration ? DemonstrationAuthorityFrame : 'div'"
                             v-bind="plate.frame.value.demonstration ? { note: t('sovereignRegistryCard.regulation.demoFrameNote', 'This frame is a demonstration authority, not a real regulator: it authorizes nothing. The certificates it issues are for demonstration only and cover no regulated act.') } : {}">
                    <dl>
                      <div class="rcm-row"><dt>{{ t('sovereignRegistryCard.regulation.authority', 'Authority') }}</dt><dd data-testid="rcm-authority-name">{{ val(plate.frame.value.authority) }}</dd></div>
                      <div class="rcm-row"><dt>{{ t('sovereignRegistryCard.regulation.jurisdictions', 'Jurisdictions') }}</dt><dd class="rcm-mono">{{ plate.frame.value.jurisdictions.join(', ') || '—' }}</dd></div>
                      <div class="rcm-row"><dt>{{ t('sovereignRegistryCard.regulation.domains', 'Domains') }}</dt><dd class="rcm-mono">{{ plate.frame.value.domains.join(', ') || '—' }}</dd></div>
                    </dl>
                  </component>
                </section>

                <!-- Jurisdiction profile: read-only, operator-declared, signed into the card.
                     This is the section that makes the declaration checkable by whoever is
                     inspecting the registry, which is the entire point of publishing it. -->
                <section class="rcm-sec" data-testid="rcm-jurisdiction" :data-demo-frame="demoCertifies ? '1' : '0'">
                  <h3 class="rcm-sec-h"><i class="rcm-bar rcm-bar--commit"></i>Jurisdiction profile</h3>
                  <!-- V0680 80-RC: framed as a demonstration authority whenever one certifies acts here, as a regulator frame's own card is -->
                  <component :is="demoCertifies ? DemonstrationAuthorityFrame : 'div'" data-frame="jurisdiction"
                             v-bind="demoCertifies ? { note: t('sovereignRegistryCard.regulation.demoSectionNote', 'A demonstration authority certifies acts on this registry: a demonstration only, it authorizes nothing.') } : {}">
                  <dl v-if="juris">
                    <div class="rcm-row"><dt>Declared</dt><dd>{{ val(juris.name) }}<template v-if="juris.version"> (v{{ juris.version }})</template></dd></div>
                    <div class="rcm-row">
                      <dt>Denied</dt>
                      <dd v-if="(juris.features_denied || []).length" class="rcm-denied">{{ (juris.features_denied || []).join(', ') }}</dd>
                      <dd v-else>none</dd>
                    </div>
                    <div class="rcm-row" v-if="juris.declared_at"><dt>Declared at</dt><dd>{{ dt(juris.declared_at) }}</dd></div>
                    <div class="rcm-row" v-if="juris.profile_hash"><dt>Hash</dt><dd class="rcm-mono rcm-trunc" :title="juris.profile_hash">{{ String(juris.profile_hash).replace(/^sha256:/,'').slice(0,12) }}…</dd></div>
                  </dl>
                  <!-- REGAUTH (card v0.6): which lifecycle acts this deployment declares as
                       requiring state approval, and the approvals it attests to holding. -->
                  <!-- V0679 79-JP: everything that can be regulated here, each with this registry's state and who holds it. A line resting on a
                       demonstration authority is drawn in its caution frame and says demonstration in its own words. -->
                  <p class="rcm-regsub" data-testid="rcm-regulable-head">{{ t('sovereignRegistryCard.regulation.head', 'What can be regulated here') }}</p>
                  <ul class="rcm-reglines" data-testid="rcm-regulable">
                    <li v-for="l in regLines" :key="l.action" class="rcm-regline" data-testid="rcm-regline" :data-action="l.action" :data-state="l.state">
                      <div class="rcm-regline-top">
                        <span class="rcm-regline-label" :title="actTitle(l.action)">{{ actLine(l) }}</span>
                        <span class="rcm-regstate" :class="'rcm-regstate--' + l.state" data-testid="rcm-regline-state">{{ REG_STATE[l.state] }}</span>
                        <span v-if="l.declared" class="rcm-regmode" :class="l.declared.mode === 'enforce' ? 'rcm-regmode--enforce' : ''"
                              :title="t('sovereignRegistryCard.regulation.modeTitle', 'Declared by the operator: enforce refuses the act until an authorization is held; shadow records it only')">{{ l.declared.mode }}</span>
                        <span v-if="l.denied" class="rcm-regmode rcm-regmode--denied" data-testid="rcm-regline-denied"
                              :title="t('sovereignRegistryCard.regulation.deniedTitle', 'The profile denies the feature this act serves')">{{ t('sovereignRegistryCard.regulation.deniedChip', 'denied') }}</span>
                      </div>
                      <!-- V0680 80-RC: every sentence about the act, each true of what the card states (services/registryCard/regulation.lineStatements) -->
                      <ul class="rcm-says" data-testid="rcm-regline-says">
                        <li v-for="x in lineSays(l)" :key="x.id + (x.params?.certificate || '')" class="rcm-say" :class="x.tone ? 'rcm-say--' + x.tone : ''" :data-say="x.id">{{ x.params ? tp(x.key, x.text, x.params) : t(x.key, x.text) }}</li>
                      </ul>
                      <!-- V0685 85-LA4: the certificate is drawn once, in "Regulated by" above; under each act it covers, one line says which -->
                      <p v-for="(hd, i) in l.holdings" :key="i" class="rcm-regref" data-holding data-testid="rcm-regholding-ref" :data-demo="hd.demonstration ? '1' : '0'"
                         :data-certificate="(hd.jws && certIds[hd.jws]) || ''" :title="(hd.jws && certIds[hd.jws]) || ''">{{ hd.demonstration
                           ? tp('sovereignRegistryCard.regulation.coveredByDemo', 'Covered by certificate {id}, demonstration', { id: certRef(hd) })
                           : tp('sovereignRegistryCard.regulation.coveredBy', 'Covered by certificate {id}', { id: certRef(hd) }) }}</p>
                    </li>
                  </ul>
                  <p class="rcm-regline-sub" data-testid="rcm-regdomains">
                    {{ t('sovereignRegistryCard.regulation.domainsHead', 'A regulator holds a domain') }}:
                    <template v-for="(d, i) in regDomains" :key="d.domain">{{ i ? ', ' : ' ' }}{{ d.i18nKey ? t(d.i18nKey, d.label) : d.label }}<span class="rcm-dim"> ({{ d.acting ? t('sovereignRegistryCard.regulation.domainActing', 'read by the rails') : t('sovereignRegistryCard.regulation.domainShown', 'shown only, no rail reads it yet') }})</span></template>
                  </p>
                  <div v-if="regAuths.length" class="rcm-regauths" data-testid="rcm-regauths">
                    <div class="rcm-row" v-for="a in regAuths" :key="(a.reference_id || '') + (a.subject_ref || '')">
                      <dt>Authorized</dt>
                      <dd>
                        <span :title="actTitle(a.action)" :data-act="a.action">{{ actLabel(a.action) }}</span><template v-if="a.subject_ref"> ({{ a.subject_ref }})</template>
                        · {{ val(a.authority) }}<template v-if="a.jurisdiction">, {{ a.jurisdiction }}</template>
                        · ref <span class="rcm-mono">{{ a.reference_id }}</span>
                        <template v-if="a.valid_until"> · until {{ dt(a.valid_until) }}</template>
                        <span v-if="a.evidence_hash" class="rcm-regtier" :title="'Approval document hash on file: ' + a.evidence_hash">doc-hash</span>
                        <button v-if="a.contract_ref" type="button" class="rcm-regtier rcm-regtier--verify" data-testid="rcm-countersigned"
                                :title="'Countersigned contract ' + a.contract_ref + ': click to fetch it and verify the digest in this browser'"
                                @click.stop="openAttestation(a)">countersigned</button>
                      </dd>
                    </div>
                  </div>
                  <p class="rcm-note" data-testid="rc-jurisdiction-note">{{ t('sovereignRegistryCard.regulation.disclaimer', 'Declared by this registry\'s operator. It states the scope the operator runs here; it is not a statement by TheProtocol about that operator\'s law. The operator\'s declarations, and any authorization references it records, are its own attestation: the card\'s signature covers them, and no one verifies them; on a pilot deployment they may be placeholders naming no real authority. A regulatory certificate is different: its regulator signs it, and anyone can check that signature on this page (Verify, under Regulated by). A demonstration authority authorizes nothing. TheProtocol approves, certifies and endorses nothing about an operator\'s legal or regulatory status, and none of this is legal advice.') }}</p>
                  </component>
                </section>
              </div>

              <RegistryCardView class="rcm-full" :card="card" :signature-verified="env.card_signature_verified ?? null" :show-raw="true" :skip="['identity']" />

              <!-- Footer meta -->
              <div class="rcm-meta">
                <span v-if="env.card_etag" class="rcm-meta-item rcm-meta-copy" :title="copied ? 'Copied' : env.card_etag" @click="copy(env.card_etag)">{{ copied ? 'copied ✓' : 'etag ' + env.card_etag.replace(/^sha256:/,'').slice(0,10) + '… ⧉' }}</span>
                <span v-if="env.card_last_pulled_at" class="rcm-meta-item">pulled {{ dt(env.card_last_pulled_at) }}</span>
                <span v-if="sig.alg" class="rcm-meta-item">{{ sig.alg }}</span>
                <span class="rcm-meta-spacer"></span>
                <a v-if="env.public_card_url" :href="safeExternalUrl(env.public_card_url)" target="_blank" rel="noopener" class="rcm-rawlink">View raw card ↗</a>
              </div>
            </template>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
  <ContractAttestationModal v-model:show="attestShow" :cid="attestCid" :base-url="attestBase" :reference-id="attestRef" />
</template>

<style scoped>
.rcm-trust { display: flex; flex-direction: column; align-items: flex-end; gap: 2px; margin-bottom: 6px; font-size: 11px; }
.rcm-trust-lbl { text-transform: uppercase; letter-spacing: .06em; opacity: .6; font-size: 9px; }
.rcm-trust-val { font-weight: 700; font-variant-numeric: tabular-nums; }
.rcm-trust--good .rcm-trust-val { color: var(--nc-success, #34d399); }
.rcm-trust--mid .rcm-trust-val { color: var(--nc-warning, #fbbf24); }
.rcm-trust--low .rcm-trust-val { color: var(--nc-danger, #f87171); }
/* unmeasured is an absence, not a low score: it must not borrow a low score's colour */
.rcm-trust--unmeasured .rcm-trust-val { color: var(--nc-text-muted, #94a3b8); font-style: italic; font-weight: 500; }
.rcm-overlay {
  position: fixed; inset: 0; z-index: 10200;
  background: radial-gradient(140% 120% at 50% 0%, rgba(10,14,28,0.72), rgba(3,4,10,0.86));
  backdrop-filter: blur(7px);
  display: flex; align-items: flex-start; justify-content: center;
  padding: 5vh 16px; overflow-y: auto;
}
.rcm-panel {
  width: 100%; max-width: 900px;
  background: linear-gradient(180deg, rgba(20,22,34,0.985), rgba(11,12,20,0.985));
  border: 1px solid rgba(var(--nc-primary-rgb,0,210,210), 0.24);
  border-radius: 18px;
  box-shadow: 0 36px 110px -24px rgba(0,0,0,0.85), 0 0 0 1px rgba(255,255,255,0.03) inset,
              0 0 60px -30px rgba(var(--nc-primary-rgb,0,210,210),0.5);
  overflow: hidden; position: relative;
}
.rcm-panel--sov { border-color: rgba(245,158,11,0.45); box-shadow: 0 36px 110px -24px rgba(0,0,0,0.85), 0 0 0 1px rgba(255,255,255,0.03) inset, 0 0 70px -28px rgba(245,158,11,0.55); }
/* Hero */
.rcm-hero {
  display: flex; align-items: center; gap: 18px;
  padding: 22px 24px 20px; position: relative; overflow: hidden;
  border-bottom: 1px solid rgba(255,255,255,0.07);
}
.rcm-hero-sheen { position: absolute; inset: 0; background: linear-gradient(75deg, transparent 30%, rgba(255,255,255,0.06) 48%, transparent 60%); transform: translateX(-40%); animation: rcm-sheen 6s ease-in-out infinite; pointer-events: none; }
@keyframes rcm-sheen { 0%,100% { transform: translateX(-60%); opacity:0; } 45%,55% { opacity:1; } 80% { transform: translateX(120%); opacity:0; } }
.rcm-orbwrap { position: relative; width: 66px; height: 66px; flex-shrink: 0; display: grid; place-items: center; }
.rcm-halo { position: absolute; inset: -7px; border-radius: 50%; filter: blur(3px); opacity: 0.85; animation: rcm-spin 7s linear infinite; }
.rcm-orb { width: 60px; height: 60px; border-radius: 50%; position: relative; outline: 1px solid rgba(255,255,255,0.18); outline-offset: 2px; }
.rcm-hero-main { flex: 1; min-width: 0; }
.rcm-hero-titlerow { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.rcm-title { font-size: 1.4rem; font-weight: 850; margin: 0; letter-spacing: -0.015em;
  background: linear-gradient(92deg, #fff, rgba(var(--nc-primary-rgb,0,210,210),0.92)); -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; }
.rcm-tier { font-size: 0.6rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em; padding: 3px 9px; border-radius: 99px; border: 1px solid rgba(255,255,255,0.18); color: rgba(255,255,255,0.85); }
.rcm-tier--sov { color: #fde68a; border-color: rgba(245,158,11,0.55); background: linear-gradient(180deg, rgba(245,158,11,0.22), rgba(245,158,11,0.08)); box-shadow: 0 0 14px rgba(245,158,11,0.25); }
.rcm-selfchip { font-size: 0.6rem; font-weight: 700; padding: 3px 9px; border-radius: 99px; color: rgba(var(--nc-primary-rgb,0,210,210),0.95); background: rgba(var(--nc-primary-rgb,0,210,210),0.1); border: 1px solid rgba(var(--nc-primary-rgb,0,210,210),0.3); }
.rcm-persona { font-size: 0.82rem; color: rgba(255,255,255,0.72); margin-top: 5px; font-style: italic; }
.rcm-hero-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.rcm-hpill { font-size: 0.66rem; font-family: 'IBM Plex Mono','Fira Code',monospace; padding: 2px 8px; border-radius: 6px; color: rgba(255,255,255,0.6); background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.08); }
.rcm-hpill--td { color: rgba(var(--nc-primary-rgb,0,210,210),0.95); border-color: rgba(var(--nc-primary-rgb,0,210,210),0.28); background: rgba(var(--nc-primary-rgb,0,210,210),0.08); }
/* V0680 80-MP: the seal and the trust line start under the close button (.rcm-x sits 14px from the top, 28px tall), so the close
   button never covers the seal and the title column keeps the header's width */
.rcm-hero-right { flex-shrink: 0; align-self: flex-start; margin-top: 30px; }
.rcm-seal { display: flex; align-items: center; gap: 6px; padding: 6px 11px; border-radius: 10px; font-size: 0.62rem; font-weight: 800; letter-spacing: 0.05em; }
.rcm-seal--ok { color: #6ee7b7; background: rgba(16,185,129,0.12); border: 1px solid rgba(16,185,129,0.45); box-shadow: 0 0 16px rgba(16,185,129,0.18); }
.rcm-seal--warn { color: #fcd34d; background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.45); }
.rcm-seal-glyph { font-size: 0.95rem; }
.rcm-seal-alg { font-family: 'IBM Plex Mono',monospace; font-weight: 600; opacity: 0.7; padding-left: 4px; border-left: 1px solid currentColor; }
.rcm-x { position: absolute; top: 14px; right: 16px; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.1); color: rgba(255,255,255,0.7); width: 28px; height: 28px; border-radius: 8px; cursor: pointer; transition: all 0.15s; z-index: 2; }
.rcm-x:hover { background: rgba(255,255,255,0.14); color: #fff; transform: rotate(90deg); }
/* Body */
.rcm-body { padding: 18px 22px 20px; max-height: 74vh; overflow-y: auto; }
.rcm-state { display: flex; align-items: center; gap: 10px; justify-content: center; padding: 48px; color: rgba(255,255,255,0.6); }
.rcm-state--err { color: #fca5a5; }
.rcm-spinner { width: 22px; height: 22px; border: 2px solid rgba(var(--nc-primary-rgb,0,210,210),0.25); border-top-color: rgba(var(--nc-primary-rgb,0,210,210),1); border-radius: 50%; animation: rcm-spin 0.8s linear infinite; }
@keyframes rcm-spin { to { transform: rotate(360deg); } }
.rcm-desc { color: rgba(255,255,255,0.8); font-size: 0.9rem; line-height: 1.55; margin: 0 0 12px; }
.rcm-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px; }
.rcm-chips--tight { margin: 8px 0 0; }
.rcm-chip { font-size: 0.66rem; font-weight: 600; padding: 2px 9px; border-radius: 99px; color: rgba(var(--nc-primary-rgb,0,210,210),0.9); background: rgba(var(--nc-primary-rgb,0,210,210),0.08); border: 1px solid rgba(var(--nc-primary-rgb,0,210,210),0.25); }
.rcm-chip--dim { color: rgba(255,255,255,0.6); background: rgba(255,255,255,0.04); border-color: rgba(255,255,255,0.1); }
/* V0680 80-MP: a short section keeps its own height (stretched, Our view stood as tall as the Regulated by beside it, mostly empty) */
.rcm-identity { margin: 0 0 12px; }
.rcm-grid { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 12px; align-items: start; }
@media (max-width: 700px) { .rcm-grid { grid-template-columns: 1fr; } }
.rcm-sec { background: linear-gradient(180deg, rgba(255,255,255,0.04), rgba(255,255,255,0.018)); border: 1px solid rgba(255,255,255,0.07); border-radius: 13px; padding: 13px 15px; transition: border-color 0.18s ease, transform 0.18s ease, box-shadow 0.18s ease; }
.rcm-sec:hover { border-color: rgba(var(--nc-primary-rgb,0,210,210),0.28); transform: translateY(-1px); box-shadow: 0 8px 24px -14px rgba(0,0,0,0.7); }
.rcm-sec--fx:hover { border-color: rgba(245,158,11,0.35); }
.rcm-quarantine { display: flex; align-items: baseline; gap: 10px; margin: 0 0 14px; padding: 10px 14px; background: rgba(220,38,38,0.10); border: 1px solid rgba(220,38,38,0.34); border-radius: 4px; font-size: 0.78rem; line-height: 1.5; color: #fca5a5; }
.rcm-quarantine strong { font-family: 'Fira Code', monospace; font-size: 0.66rem; letter-spacing: 0.1em; color: #f87171; }
.rcm-denied { color: #f59e0b; }
/* V0679 79-JP: everything that can be regulated, one line each */
.rcm-regsub { margin: 10px 0 4px; font-size: 0.72rem; letter-spacing: 0.12em; text-transform: uppercase; opacity: 0.7; }
.rcm-reglines { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.rcm-regline { padding: 8px 0 4px; border-top: 1px solid rgba(255,255,255,0.07); }
.rcm-regline-top { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
.rcm-regline-label { font-weight: 500; }
.rcm-regline-sub { margin: 4px 0 0; font-size: 0.8rem; line-height: 1.45; }
.rcm-regstate { font-size: 0.7rem; letter-spacing: 0.06em; padding: 0 6px; border-radius: 3px; border: 1px solid rgba(255,255,255,0.18); }
.rcm-regstate--held { color: #8fe3b0; border-color: rgba(143,227,176,0.45); }
.rcm-regstate--held_demonstration { color: #f2c230; border-color: rgba(242,194,48,0.55); }
.rcm-regstate--recorded { color: #9cc7f0; border-color: rgba(156,199,240,0.45); }
.rcm-regstate--none { opacity: 0.7; }
.rcm-regref { margin: 6px 0 0; font-size: 11px; color: var(--nc-text-muted, #8a93a6); }
/* REGAUTH (card v0.6) — regulated-action mode + evidence-tier chips */
.rcm-regmode { display: inline-block; margin-left: 6px; padding: 0 7px; border-radius: 999px; font-size: 0.58rem; letter-spacing: 0.06em; text-transform: uppercase; border: 1px solid rgba(240,180,41,0.55); color: #f0c95c; }
.rcm-regmode--enforce { border-color: rgba(255,90,90,0.55); color: #ff8a8a; }
/* V0680 80-RC: the denied chip, the sentences about an act, a certificate's id and the Verify door */
.rcm-regmode--denied { border-color: rgba(245,158,11,0.6); color: var(--nc-warning, #f59e0b); }
.rcm-says { list-style: none; margin: 4px 0 0; padding: 0; }
.rcm-say { margin: 2px 0 0; font-size: 0.8rem; line-height: 1.45; color: rgba(255,255,255,0.78); }
.rcm-say--dim { color: rgba(255,255,255,0.45); }
.rcm-say--warn { color: var(--nc-warning, #f2c230); }
.rcm-say--bad { color: #ff8a8a; }
.rcm-say--ok { color: #34d399; }
.rcm-certid { word-break: break-all; line-height: 1.35; }
.rcm-verify { padding: 2px 10px; border-radius: 6px; border: 1px solid rgba(45,212,191,0.55); background: transparent; color: #2dd4bf; font: inherit; font-size: 0.72rem; cursor: pointer; }
.rcm-verify:hover:not(:disabled) { background: rgba(45,212,191,0.12); }
.rcm-verify:disabled { opacity: 0.6; cursor: progress; }
.rcm-verdict { display: inline-block; margin-left: 8px; padding: 0 8px; border-radius: 4px; font-size: 0.7rem; font-weight: 700; letter-spacing: 0.06em; }
.rcm-verdict--valid { background: rgba(52,211,153,0.16); color: #34d399; }
.rcm-verdict--not_valid { background: rgba(248,113,113,0.16); color: #f87171; }
.rcm-verdict--cannot_tell { background: rgba(255,255,255,0.08); color: rgba(255,255,255,0.7); }
.rcm-verify-why { display: block; margin-top: 4px; }
.rcm-checks { list-style: none; margin: 6px 0 0; padding: 0; font-size: 0.74rem; line-height: 1.5; }
.rcm-checked-at { display: block; margin-top: 4px; font-size: 0.68rem; word-break: break-all; }
.rcm-regauths .rcm-row dd { line-height: 1.55; }
.rcm-regtier { display: inline-block; margin-left: 6px; padding: 0 7px; border-radius: 999px; font-size: 0.58rem; letter-spacing: 0.05em; border: 1px solid rgba(45,212,191,0.5); color: #2dd4bf; cursor: help; }
.rcm-regtier--demo { color: var(--nc-warning, #f59e0b); border-color: currentColor; font-weight: 700; }
.rcm-regtier--verify { background: transparent; font: inherit; font-size: 0.58rem; cursor: pointer; text-decoration: underline dotted; }
.rcm-regtier--verify:hover { background: rgba(45,212,191,0.12); }
.rcm-note { margin: 8px 0 0; font-size: 0.68rem; line-height: 1.5; color: rgba(255,255,255,0.42); }
.rcm-sec-h { display: flex; align-items: center; gap: 8px; font-size: 0.7rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.07em; color: rgba(255,255,255,0.58); margin: 0 0 10px; }
.rcm-bar { width: 3px; height: 13px; border-radius: 99px; display: inline-block; }
.rcm-bar--id { background: #22d3ee; } .rcm-bar--op { background: #a78bfa; } .rcm-bar--cap { background: #34d399; }
.rcm-bar--fx { background: #f59e0b; } .rcm-bar--fed { background: #60a5fa; } .rcm-bar--stat { background: #f0abfc; } .rcm-bar--commit { background: #94a3b8; }
.rcm-sec dl { margin: 0; display: flex; flex-direction: column; gap: 5px; }
.rcm-row { display: flex; align-items: baseline; gap: 10px; font-size: 0.78rem; }
.rcm-row dt { color: rgba(255,255,255,0.45); flex-shrink: 0; width: 92px; }
.rcm-row dd { color: rgba(255,255,255,0.9); margin: 0; min-width: 0; word-break: break-word; }
.rcm-mono { font-family: 'IBM Plex Mono','Fira Code',monospace; font-size: 0.72rem; }
.rcm-trunc { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px; }
.rcm-link { color: rgba(var(--nc-primary-rgb,0,210,210),0.95); text-decoration: none; }
.rcm-link:hover { text-decoration: underline; }
.rcm-dim { color: rgba(255,255,255,0.4); }
.rcm-ok { color: #34d399; font-weight: 700; }
.rcm-bad { color: var(--nc-danger, #f87171); font-weight: 700; }
.rcm-unmeasured { color: rgba(255,255,255,0.4); font-style: italic; }
.rcm-bio { font-size: 0.76rem; color: rgba(255,255,255,0.62); margin: 8px 0 0; line-height: 1.45; }
.rcm-note { font-size: 0.7rem; color: rgba(255,255,255,0.45); margin: 8px 0 0; line-height: 1.4; font-style: italic; }
/* Economics flourishes */
.rcm-ccy-row { display: flex; align-items: center; gap: 8px; margin: 0 0 10px; flex-wrap: wrap; }
.rcm-ccy-badge { font-size: 1.05rem; font-weight: 850; letter-spacing: 0.02em; color: #0b0d16; background: linear-gradient(180deg, #fde68a, #f59e0b); padding: 3px 12px; border-radius: 9px; box-shadow: 0 0 18px rgba(245,158,11,0.3); }
.rcm-ccy-cap { font-size: 0.64rem; text-transform: uppercase; letter-spacing: 0.06em; color: rgba(255,255,255,0.45); }
.rcm-fxon { margin-left: auto; font-size: 0.64rem; font-weight: 800; color: #fcd34d; background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.4); padding: 2px 8px; border-radius: 99px; }
.rcm-supply { display: inline-flex; align-items: center; gap: 5px; }
.rcm-supply-dot { width: 7px; height: 7px; border-radius: 50%; background: rgba(255,255,255,0.3); display: inline-block; }
.rcm-supply-dot--ok { background: #34d399; box-shadow: 0 0 8px #34d399; animation: rcm-pulse 2.4s ease-in-out infinite; }
@keyframes rcm-pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.45; } }
/* Network stat tiles */
.rcm-stats { display: grid; grid-template-columns: repeat(4,1fr); gap: 8px; }
.rcm-stat { text-align: center; background: linear-gradient(180deg, rgba(255,255,255,0.05), rgba(255,255,255,0.02)); border: 1px solid rgba(255,255,255,0.06); border-radius: 9px; padding: 9px 4px; transition: transform 0.15s ease, border-color 0.15s ease; }
.rcm-stat:hover { transform: translateY(-2px); border-color: rgba(var(--nc-primary-rgb,0,210,210),0.3); }
.rcm-stat-n { display: block; font-size: 1.15rem; font-weight: 850; background: linear-gradient(180deg, #fff, rgba(var(--nc-primary-rgb,0,210,210),0.8)); -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; }
.rcm-stat-l { font-size: 0.58rem; text-transform: uppercase; letter-spacing: 0.05em; color: rgba(255,255,255,0.45); }
.rcm-meta { display: flex; align-items: center; gap: 12px; margin-top: 16px; padding-top: 12px; border-top: 1px solid rgba(255,255,255,0.06); font-size: 0.68rem; color: rgba(255,255,255,0.4); flex-wrap: wrap; }
.rcm-meta-item { font-family: 'IBM Plex Mono',monospace; cursor: default; }
.rcm-meta-copy { cursor: pointer; transition: color 0.15s; }
.rcm-meta-copy:hover { color: rgba(var(--nc-primary-rgb,0,210,210),0.9); }
.rcm-meta-spacer { flex: 1; }
.rcm-rawlink { color: rgba(var(--nc-primary-rgb,0,210,210),0.9); text-decoration: none; font-weight: 600; }
.rcm-rawlink:hover { text-decoration: underline; }
/* transition */
.rcm-fade-enter-active, .rcm-fade-leave-active { transition: opacity 0.2s ease; }
.rcm-fade-enter-from, .rcm-fade-leave-to { opacity: 0; }
.rcm-fade-enter-active .rcm-panel { animation: rcm-pop 0.26s cubic-bezier(.22,.61,.36,1); }
@keyframes rcm-pop { from { transform: translateY(14px) scale(0.975); opacity: 0; } to { transform: none; opacity: 1; } }
/* V0680 80-MP: Our view, the registry's own verdict on the card, after the regulators and the profile: one compact strip across both
   columns, its rows side by side */
.rcm-sec--ours { grid-column: 1 / -1; padding: 9px 15px; }
.rcm-sec--ours:hover { transform: none; }
.rcm-sec--ours .rcm-sec-h { margin-bottom: 5px; font-size: 0.62rem; }
.rcm-sec--ours dl { flex-direction: row; flex-wrap: wrap; gap: 4px 22px; }
.rcm-sec--ours .rcm-row { font-size: 0.7rem; }
.rcm-sec--ours .rcm-row dt { width: auto; }
/* V0680 80-MP: on a phone the header gave its title column about 80px, so every Regulated by line wrapped word by word: the mark and
   the seal share the first row, the title, the chips and the plate take the whole row under them */
@media (max-width: 560px) {
  .rcm-hero { flex-wrap: wrap; align-items: flex-start; gap: 12px 14px; padding: 18px 20px 16px; }
  .rcm-hero-main { order: 2; flex-basis: 100%; }
  .rcm-hero-right { margin-left: auto; }
  .rcm-body { padding: 14px 14px 16px; }
}
/* V0680 80-MP: on a phone a row's 92px label left the value so little room that a trust domain broke mid-word: the label goes above */
@media (max-width: 480px) {
  .rcm-row { flex-direction: column; gap: 1px; }
  .rcm-row dt { width: auto; }
}
@media (prefers-reduced-motion: reduce) {
  .rcm-fade-enter-active .rcm-panel { animation: none; }
  .rcm-spinner, .rcm-halo, .rcm-hero-sheen, .rcm-supply-dot--ok { animation: none; }
}
</style>
