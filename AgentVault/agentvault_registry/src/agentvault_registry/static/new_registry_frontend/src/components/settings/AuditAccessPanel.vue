<script setup lang="ts">
/**
 * V0671 71-A1: Audit access, the audited party's view of its audit grants, and the auditor's.
 *
 * An audit grant gives an auditor (a developer of this registry) read access to your account, or to an organization you own, for at most 30
 * days. Every read it serves is written to the grant's read log BEFORE it is served, and shown here with when it was read and how many rows it
 * carried; you revoke a grant in one press. A grant you hold shows the reads its scope serves; an answer never carries the account's e-mail address, a password, a key, a secret,
 * two-factor material, a sign-in credential or a direct message (the registry removes them by field name and by the shape of the value), and text a person wrote is shown as written (V0674 74-W29:
 * free text is not scrubbed, so the line says so). The rules are the server's (services/audit_grants.py); this panel only carries them.
 *
 * V0683 83-GR: a ledger read (search, one transaction's legs, the ledger checks) takes a question: the read's button opens its form, the form names
 * what is missing or too wide, and the read log shows each read's question beside it, to the auditor and to the audited party alike.
 */
import { computed, onMounted, ref } from 'vue'
import { appLocale } from '@/services/appLocale'
import { apiClient } from '@/services/api/client'
import { auditGrantsApi, FRAME_SCOPES, grantsInOrder, issueProblems, LEDGER_LIMIT_MAX, LEDGER_READS, LEDGER_WINDOW_DAYS, ledgerQuestion, MAX_DAYS, partnerHomeOf,
  questionProblems, questionWords, type AuditGrant, type AuditOpening, type AuditRead, type LedgerForm, type PartnerHome, type ScopeKind } from '@/services/api/auditGrants'
import { refusalWords } from '@/services/api/regulatoryAdmin'
import { openingProblems } from '@/services/regulatory'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/composables/useI18n'
import { grantStateLabel } from '@/services/organizations/packWords'
import Icon from '@/components/Icon.vue'
import JsonViewer from '@/components/common/JsonViewer.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'

const { t, tp } = useI18n()
/** V0674 74-W29: a grant's state as a word in the person's language (the server's code stays in the data attribute and the class). */
const stateWord = (s: unknown): string => grantStateLabel(s, t)
const auth = useAuthStore()
// V0671 71-A2: a frame-wide grant is an administrator's (admin_platform), with a two-factor code; the server checks both again
const isPlatform = computed(() => !!((auth.user as any)?.is_admin || (auth.user as any)?.admin_platform))
const totp = ref('')
const isFrame = computed(() => FRAME_SCOPES.includes(scope.value))

const listRead = ref<'loading' | 'ok' | 'failed'>('loading')
const aboutMe = ref<AuditGrant[]>([])
const held = ref<AuditGrant[]>([])
// V0686 86-AG: the registries this one holds as frames of a partner root, by name: a typed registry that is one of them is another network's home
const partnerHomes = ref<PartnerHome[]>([])
const busy = ref('')
const msg = ref('')
const msgOk = ref(false)

const ownedOrgs = ref<{ id: string; name: string }[]>([])
const scope = ref<ScopeKind>('developer')
const orgId = ref('')
const grantee = ref('')
// V0671 71-A3: an auditor on another registry (their reads arrive through their home, on the passport lane)
const remoteAuditor = ref(false)
const remoteRegistry = ref('')
const remoteIdentity = ref('')
const purpose = ref('')
const reference = ref('')
const days = ref(7)
const formTouched = ref(false)

const readsOf = ref<Record<string, AuditRead[] | 'loading' | 'failed'>>({})
const answer = ref<{ grant: string; read: string; data: unknown } | null>(null)

const problems = computed(() => issueProblems({
  scope_kind: scope.value, scope_ref: orgId.value, grantee_handle: remoteAuditor.value ? '' : grantee.value, purpose: purpose.value,
  expires_in_days: days.value, totp_code: totp.value,
  grantee_remote_registry: remoteAuditor.value ? remoteRegistry.value : null, grantee_remote_identity: remoteAuditor.value ? remoteIdentity.value : null,
}))
const remotePartner = computed(() => (remoteAuditor.value ? partnerHomeOf(remoteRegistry.value, partnerHomes.value) : null))
const aboutSorted = computed(() => grantsInOrder(aboutMe.value))
const heldSorted = computed(() => grantsInOrder(held.value))

function fail(e: any): string {
  return e?.response?.data?.detail || e?.message || t('auditAccess.failed', 'That did not work.')
}

async function load() {
  try {
    const r = await auditGrantsApi.list()
    aboutMe.value = r.about_me || []
    held.value = r.held || []
    partnerHomes.value = r.partner_homes || []
    listRead.value = 'ok'
  } catch {
    if (listRead.value !== 'ok') listRead.value = 'failed'
  }
}

async function loadOrgs() {
  try {
    const rows = (await apiClient.get('/organizations')).data
    ownedOrgs.value = (Array.isArray(rows) ? rows : []).filter((o: any) => o?.my_role === 'owner').map((o: any) => ({ id: o.id, name: o.name }))
  } catch {
    ownedOrgs.value = []
  }
}

async function issue() {
  formTouched.value = true
  if (problems.value.length) return
  busy.value = 'issue'
  msg.value = ''
  try {
    const h = grantee.value.trim()
    await auditGrantsApi.issue({
      scope_kind: scope.value, scope_ref: scope.value === 'organization' ? orgId.value : null,
      grantee_developer_id: remoteAuditor.value ? null : (/^\d+$/.test(h) ? Number(h) : null),
      grantee_handle: remoteAuditor.value ? null : (/^\d+$/.test(h) ? null : h),
      grantee_remote_registry: remoteAuditor.value ? remoteRegistry.value.trim() : null,
      grantee_remote_identity: remoteAuditor.value ? remoteIdentity.value.trim() : null,
      purpose: purpose.value.trim(), reference: reference.value.trim() || null, expires_in_days: Number(days.value),
      totp_code: isFrame.value ? totp.value.trim() : null,
    })
    msgOk.value = true
    msg.value = t('auditAccess.issued', 'The grant is issued. Every read under it appears below.')
    grantee.value = ''; remoteRegistry.value = ''; remoteIdentity.value = ''; purpose.value = ''; reference.value = ''; totp.value = ''
    formTouched.value = false
  } catch (e: any) {
    msgOk.value = false
    msg.value = fail(e)
  } finally {
    busy.value = ''
    await load()
  }
}

async function revoke(g: AuditGrant) {
  busy.value = g.id
  msg.value = ''
  try {
    await auditGrantsApi.revoke(g.id)
    msgOk.value = true
    msg.value = t('auditAccess.revoked', 'Revoked: the grant reads nothing from now on.')
  } catch (e: any) {
    msgOk.value = false
    msg.value = fail(e)
  } finally {
    busy.value = ''
    await load()
  }
}

async function toggleReads(g: AuditGrant) {
  if (readsOf.value[g.id] && readsOf.value[g.id] !== 'failed') {
    const next = { ...readsOf.value }
    delete next[g.id]
    readsOf.value = next
    return
  }
  readsOf.value = { ...readsOf.value, [g.id]: 'loading' }
  try {
    readsOf.value = { ...readsOf.value, [g.id]: (await auditGrantsApi.detail(g.id)).reads || [] }
  } catch {
    readsOf.value = { ...readsOf.value, [g.id]: 'failed' }
  }
}

// V0683 83-GR: a read that takes a question opens its form; any other read is read at once
const askRead = ref<Record<string, string>>({})
const askForm = ref<Record<string, LedgerForm>>({})
const askProblem = ref<Record<string, string[]>>({})

function pick(g: AuditGrant, name: string) {
  if (!LEDGER_READS[name]) { void read(g, name); return }
  askForm.value = { ...askForm.value, [g.id]: askForm.value[g.id] || { order: 'desc' } }
  askProblem.value = { ...askProblem.value, [g.id]: [] }
  askRead.value = { ...askRead.value, [g.id]: askRead.value[g.id] === name ? '' : name }
}

async function ask(g: AuditGrant) {
  const name = askRead.value[g.id]
  if (!name) return
  const form = askForm.value[g.id] || {}
  const bad = questionProblems(name, form)
  askProblem.value = { ...askProblem.value, [g.id]: bad }
  if (bad.length) return
  await read(g, name, ledgerQuestion(name, form))
}

function problemWords(codes: string[], read: string): string[] {
  return codes.map((c) => c === 'transaction' ? t('auditAccess.qTx', 'a transaction id')
    : c === 'window' ? tp('auditAccess.qWindow', 'a window of at most {days} days, its start before its end', { days: LEDGER_WINDOW_DAYS[read] ?? '' })
      : c === 'limit' ? tp('auditAccess.qLimit', '1 to {max} a page', { max: LEDGER_LIMIT_MAX }) : c)
}

async function read(g: AuditGrant, name: string, params?: Record<string, string>) {
  busy.value = `${g.id}:${name}`
  msg.value = ''
  answer.value = null
  try {
    const r = params ? await auditGrantsApi.read(g.id, name, params) : await auditGrantsApi.read(g.id, name)
    answer.value = { grant: g.id, read: name, data: r.data }
  } catch (e: any) {
    msgOk.value = false
    msg.value = fail(e)
  } finally {
    busy.value = ''
    await load()
  }
}

// ── V0674 74-RF2: audit openings, the grantee's side ──────────────────────────────────────────────────────────────────
// An opening shows what an attested commitment holds, to an auditor, sealed to a key the auditor names. It is asked under a live grant over an account or an
// organization; the audited agent delivers it (its own act, through the API: nothing on this page can). What is listed below is what you asked in this visit: the
// registry keeps no list of the openings a grantee asked.
const OPENING_SCOPES: ScopeKind[] = ['developer', 'organization']
const canOpen = (g: AuditGrant) => g.state === 'live' && OPENING_SCOPES.includes(g.scope_kind)
const openKeyIn = ref<Record<string, string>>({})
const openKeyNamed = ref<Record<string, string>>({})
const openAttIn = ref<Record<string, string>>({})
const openRows = ref<Record<string, AuditOpening[]>>({})
const openMsg = ref<Record<string, string>>({})
const openProblem = ref<Record<string, string>>({})

async function nameKey(g: AuditGrant) {
  openMsg.value = { ...openMsg.value, [g.id]: '' }
  const bad = openingProblems({ key: openKeyIn.value[g.id] || '' }).key
  openProblem.value = { ...openProblem.value, [g.id]: bad || '' }
  if (bad) return
  busy.value = `${g.id}:key`
  try {
    const r = await auditGrantsApi.setOpeningKey(g.id, (openKeyIn.value[g.id] || '').trim())
    openKeyNamed.value = { ...openKeyNamed.value, [g.id]: r.opening_key }
  } catch (e: any) {
    openMsg.value = { ...openMsg.value, [g.id]: refusalWords(e, t('auditAccess.failed', 'That did not work.')) }
  } finally {
    busy.value = ''
  }
}

async function askOpening(g: AuditGrant) {
  openMsg.value = { ...openMsg.value, [g.id]: '' }
  const bad = openingProblems({ attestation: openAttIn.value[g.id] || '' }).attestation
  openProblem.value = { ...openProblem.value, [g.id]: bad || '' }
  if (bad) return
  busy.value = `${g.id}:ask`
  try {
    const o = await auditGrantsApi.askOpening(g.id, (openAttIn.value[g.id] || '').trim())
    const rest = (openRows.value[g.id] || []).filter(x => x.id !== o.id)
    openRows.value = { ...openRows.value, [g.id]: [o, ...rest] }
  } catch (e: any) {
    openMsg.value = { ...openMsg.value, [g.id]: refusalWords(e, t('auditAccess.failed', 'That did not work.')) }
  } finally {
    busy.value = ''
  }
}

function when(iso: string | null): string {
  if (!iso) return '—'
  try { return new Date(iso).toLocaleString(appLocale()) } catch { return iso }
}

function scopeLabel(g: AuditGrant): string {
  if (g.scope_kind === 'frame_money') return t('auditAccess.scopeFrameMoney', 'this frame: its money')
  if (g.scope_kind === 'frame_compliance') return t('auditAccess.scopeFrameCompliance', 'this frame: its money and its compliance record')
  // V0681 80-F2: the list names what a grant covers (scope_name), so a grant someone else's organization gave you reads by its name too
  if (g.scope_kind === 'developer') return g.scope_name || t('auditAccess.scopeAccount', 'an account')
  const o = ownedOrgs.value.find(x => x.id === g.scope_ref)
  return o ? o.name : g.scope_name || t('auditAccess.scopeOrganization', 'an organization')
}

/** V0681 80-F2: who granted it, by the name the registry gives the account; never a developer number (it read "from developer #5003"). */
function grantorWords(g: AuditGrant): string {
  return g.granted_by_name
    ? tp('auditAccess.fromNamed', 'from {name}', { name: g.granted_by_name })
    : t('auditAccess.fromUnnamed', 'from an account with no public name')
}

onMounted(() => { void load(); void loadOrgs() })
</script>

<template>
  <div class="aap-root" data-testid="audit-access-panel">
    <div>
      <div class="aap-title">{{ t('auditAccess.title', 'Audit access') }}</div>
      <p class="aap-sub">
        {{ t('auditAccess.sub', 'Give an auditor read access to your account, or to an organization you own, for up to 30 days. Every read is written to the grant\'s log before it is served and shows here. You revoke in one press. A read never carries the account\'s e-mail address, a password, a key, a secret, two-factor material, a sign-in credential or a direct message; text a person wrote, such as a description or a note, is shown as written.') }}
      </p>
    </div>

    <div v-if="msg" :class="['aap-msg', msgOk ? 'aap-msg--ok' : 'aap-msg--err']" data-testid="audit-access-msg">{{ msg }}</div>

    <form class="aap-form" @submit.prevent="issue" data-testid="audit-access-form">
      <div class="aap-h">{{ t('auditAccess.giveTitle', 'Give an auditor read access') }}</div>
      <div class="aap-scope">
        <label><input v-model="scope" type="radio" value="developer" /> {{ t('auditAccess.myAccount', 'My account') }}</label>
        <label :class="{ 'aap-off': !ownedOrgs.length }">
          <input v-model="scope" type="radio" value="organization" :disabled="!ownedOrgs.length" />
          {{ t('auditAccess.anOrganization', 'An organization I own') }}
        </label>
        <template v-if="isPlatform">
          <label><input v-model="scope" type="radio" value="frame_money" /> {{ t('auditAccess.frameMoney', 'This frame: its money') }}</label>
          <label><input v-model="scope" type="radio" value="frame_compliance" /> {{ t('auditAccess.frameCompliance', 'This frame: money and compliance') }}</label>
        </template>
        <select v-if="scope === 'organization'" v-model="orgId" class="aap-input" data-testid="audit-access-org">
          <option value="">{{ t('auditAccess.chooseOrg', 'Choose the organization') }}</option>
          <option v-for="o in ownedOrgs" :key="o.id" :value="o.id">{{ o.name }}</option>
        </select>
      </div>
      <label class="aap-days"><input v-model="remoteAuditor" type="checkbox" data-testid="audit-access-remote" /> {{ t('auditAccess.remoteAuditor', 'The auditor is on another registry') }}</label>
      <input v-if="!remoteAuditor" v-model="grantee" class="aap-input" :placeholder="t('auditAccess.granteePh', 'The auditor: a handle or a developer id on this registry')" data-testid="audit-access-grantee" />
      <div v-else class="aap-row2">
        <input v-model="remoteRegistry" class="aap-input" :placeholder="t('auditAccess.remoteRegistryPh', 'Their registry (a peer of this one)')" data-testid="audit-access-remote-registry" />
        <input v-model="remoteIdentity" class="aap-input" :placeholder="t('auditAccess.remoteIdentityPh', 'Their developer id there')" data-testid="audit-access-remote-id" />
      </div>
      <!-- V0686 86-AG: said before the grant is given, and naming the network -->
      <p v-if="remotePartner" class="aap-network" data-testid="audit-access-other-network">
        <Icon name="mdi:earth" />
        {{ tp('auditAccess.otherNetworkForm', '{registry} belongs to another network ({network}). Reads under this grant go through the treaty between that network and this one: they stop if the treaty is severed, and if this registry switches that access off, the grant waits and nothing is revoked.', { registry: remotePartner.name, network: remotePartner.other_network }) }}
        <span v-if="!remotePartner.open" class="aap-problems" data-testid="audit-access-other-network-closed">
          {{ t('auditAccess.otherNetworkClosed', 'This registry opens no new grant for an auditor of another network now.') }}
        </span>
      </p>
      <textarea v-model="purpose" class="aap-input" rows="2" maxlength="500" :placeholder="t('auditAccess.purposePh', 'The purpose (the auditor and you both read it)')" data-testid="audit-access-purpose" />
      <div class="aap-row2">
        <input v-model="reference" class="aap-input" maxlength="200" :placeholder="t('auditAccess.referencePh', 'A reference, if any (an engagement number)')" />
        <label class="aap-days">{{ t('auditAccess.days', 'Days') }}
          <input v-model.number="days" class="aap-input aap-input--num" type="number" min="1" :max="MAX_DAYS" data-testid="audit-access-days" />
        </label>
      </div>
      <label v-if="isFrame" class="aap-days" data-testid="audit-access-totp">
        {{ t('auditAccess.totp', 'Your two-factor code (a frame-wide grant needs your presence)') }}
        <input v-model="totp" class="aap-input aap-input--num" inputmode="numeric" autocomplete="one-time-code" maxlength="8" />
      </label>
      <div v-if="formTouched && problems.length" class="aap-problems" data-testid="audit-access-problems">
        {{ t('auditAccess.fix', 'Complete:') }} {{ problems.join(', ') }}
      </div>
      <button class="aap-btn" type="submit" :disabled="busy === 'issue'" data-testid="audit-access-issue">
        <Icon name="mdi:plus" /> {{ t('auditAccess.issue', 'Issue the grant') }}
      </button>
    </form>

    <ReadFailedNotice v-if="listRead === 'failed'" :retry="load" />
    <template v-else>
      <div class="aap-h" data-tour="aud-about">{{ t('auditAccess.aboutTitle', 'Access to your data') }}</div>
      <div v-if="listRead === 'loading'" class="aap-empty">{{ t('auditAccess.loading', 'Reading your grants…') }}</div>
      <div v-else-if="!aboutSorted.length" class="aap-empty">
        <Icon name="mdi:shield-account" /> {{ t('auditAccess.aboutEmpty', 'Nobody holds read access to your account or your organizations.') }}
      </div>
      <div v-for="g in aboutSorted" :key="g.id" class="aap-grant" :data-state="g.state" data-testid="audit-access-about">
        <div class="aap-grant-main">
          <span :class="['aap-state', `aap-state--${g.state}`]">{{ stateWord(g.state) }}</span>
          <span class="aap-scope-name">{{ scopeLabel(g) }}</span>
          <span v-if="g.grantee_developer_id" class="aap-muted">{{ t('auditAccess.to', 'to developer') }} #{{ g.grantee_developer_id }}</span>
          <span v-else class="aap-muted">{{ t('auditAccess.toRemote', 'to a developer of') }} {{ g.grantee_remote_registry }} (#{{ g.grantee_remote_identity }})</span>
        </div>
        <div v-if="g.other_network" class="aap-network" data-testid="audit-access-grant-network">
          <Icon name="mdi:earth" /> {{ tp('auditAccess.otherNetworkCard', 'The auditor\'s home belongs to another network: {network}.', { network: g.other_network }) }}
          <span v-if="g.paused" class="aap-problems" data-testid="audit-access-grant-paused">
            {{ t('auditAccess.grantPaused', 'Paused: this registry\'s access for auditors of another network is switched off. Nothing was revoked; the grant reads again when it is switched back on.') }}
          </span>
        </div>
        <div class="aap-purpose">{{ g.purpose }}<span v-if="g.reference" class="aap-muted"> · {{ g.reference }}</span></div>
        <div class="aap-meta">
          {{ t('auditAccess.issuedAt', 'issued') }} {{ when(g.created_at) }} · {{ t('auditAccess.ends', 'ends') }} {{ when(g.expires_at) }}
          · {{ g.read_count }} {{ t('auditAccess.readsWord', 'reads') }}<span v-if="g.last_read_at">, {{ t('auditAccess.last', 'last') }} {{ when(g.last_read_at) }}</span>
        </div>
        <div class="aap-actions">
          <button class="aap-btn aap-btn--quiet" @click="toggleReads(g)"><Icon name="mdi:eye-outline" /> {{ t('auditAccess.showReads', 'The read log') }}</button>
          <button v-if="g.state === 'live'" class="aap-btn aap-btn--no" :disabled="busy === g.id" @click="revoke(g)" data-testid="audit-access-revoke">
            <Icon name="mdi:close" /> {{ t('auditAccess.revoke', 'Revoke') }}
          </button>
        </div>
        <div v-if="readsOf[g.id] === 'loading'" class="aap-muted">{{ t('auditAccess.loadingReads', 'Reading the log…') }}</div>
        <div v-else-if="readsOf[g.id] === 'failed'" class="aap-muted">{{ t('auditAccess.readsFailed', 'The log could not be read now.') }}</div>
        <ul v-else-if="Array.isArray(readsOf[g.id])" class="aap-reads" data-testid="audit-access-reads">
          <li v-if="!(readsOf[g.id] as AuditRead[]).length" class="aap-muted">{{ t('auditAccess.noReads', 'Nothing has been read under this grant.') }}</li>
          <li v-for="(r, i) in (readsOf[g.id] as AuditRead[])" :key="i">
            <span class="aap-mono">{{ r.read_name }}</span> · {{ when(r.read_at) }} · {{ r.rows_returned }} {{ t('auditAccess.rows', 'rows') }}
            <span v-if="r.question" class="aap-muted" data-testid="aap-read-question"> · {{ t('auditAccess.question', 'asked:') }} {{ questionWords(r.question) }}</span>
            <span v-if="r.other_network" class="aap-muted" data-testid="aap-read-network"> · {{ tp('auditAccess.readUnderTreaty', 'under the treaty with {network}', { network: r.other_network }) }}</span>
          </li>
        </ul>
      </div>

      <div class="aap-h" data-tour="aud-held">{{ t('auditAccess.heldTitle', 'Access you hold') }}</div>
      <div v-if="listRead === 'ok' && !heldSorted.length" class="aap-empty">{{ t('auditAccess.heldEmpty', 'You hold no audit grant.') }}</div>
      <div v-for="g in heldSorted" :key="g.id" class="aap-grant" :data-state="g.state" data-testid="audit-access-held" data-tour="aud-held-grant">
        <div class="aap-grant-main">
          <span :class="['aap-state', `aap-state--${g.state}`]">{{ stateWord(g.state) }}</span>
          <span class="aap-scope-name">{{ scopeLabel(g) }}</span>
          <span class="aap-muted" data-testid="audit-access-grantor">{{ grantorWords(g) }}</span>
        </div>
        <div class="aap-purpose">{{ g.purpose }}</div>
        <div class="aap-meta">{{ t('auditAccess.ends', 'ends') }} {{ when(g.expires_at) }} · {{ g.read_count }} {{ t('auditAccess.readsWord', 'reads') }}</div>
        <div v-if="g.state === 'live'" class="aap-actions" data-tour="aud-reads">
          <button v-for="r in g.reads_available" :key="r.name" class="aap-btn aap-btn--quiet" :title="r.reads"
                  :disabled="busy === `${g.id}:${r.name}`" :data-testid="`aap-read-${r.name}`" @click="pick(g, r.name)">
            <Icon name="mdi:magnify" /> {{ r.name }}
          </button>
          <button class="aap-btn aap-btn--no" :disabled="busy === g.id" @click="revoke(g)" data-tour="aud-return">{{ t('auditAccess.return', 'Return it') }}</button>
        </div>
        <!-- V0683 83-GR: a ledger read's question -->
        <form v-if="g.state === 'live' && askRead[g.id] && askForm[g.id]" class="aap-ask" data-testid="aap-ask-form" @submit.prevent="ask(g)">
          <div class="aap-h2">{{ t('auditAccess.askTitle', 'The question') }} · <span class="aap-mono">{{ askRead[g.id] }}</span></div>
          <div v-if="askRead[g.id] !== 'ledger_trace'" class="aap-row2">
            <label class="aap-days">{{ t('auditAccess.qFrom', 'From') }}
              <input v-model="askForm[g.id].start" class="aap-input" type="datetime-local" data-testid="aap-q-start" /></label>
            <label class="aap-days">{{ t('auditAccess.qUntil', 'Until') }}
              <input v-model="askForm[g.id].end" class="aap-input" type="datetime-local" data-testid="aap-q-end" /></label>
          </div>
          <template v-if="askRead[g.id] === 'ledger_search'">
            <input v-model="askForm[g.id].event_type" class="aap-input" spellcheck="false" data-testid="aap-q-types"
                   :placeholder="t('auditAccess.eventTypesPh', 'Event types, separated by commas (empty: every type)')"
                   :aria-label="t('auditAccess.eventTypesPh', 'Event types, separated by commas (empty: every type)')" />
            <input v-model="askForm[g.id].party" class="aap-input" spellcheck="false" data-testid="aap-q-party"
                   :placeholder="t('auditAccess.partyPh', 'One of the grant\'s accounts (its DID), if any')"
                   :aria-label="t('auditAccess.partyPh', 'One of the grant\'s accounts (its DID), if any')" />
          </template>
          <input v-if="askRead[g.id] !== 'ledger_findings'" v-model="askForm[g.id].transaction_id" class="aap-input" spellcheck="false"
                 data-testid="aap-q-tx" :placeholder="t('auditAccess.txPh', 'A transaction id')" :aria-label="t('auditAccess.txPh', 'A transaction id')" />
          <div v-if="askRead[g.id] === 'ledger_search'" class="aap-row2">
            <label class="aap-days">{{ t('auditAccess.perPage', 'Per page') }}
              <input v-model="askForm[g.id].limit" class="aap-input aap-input--num" type="number" min="1" :max="LEDGER_LIMIT_MAX" data-testid="aap-q-limit" /></label>
            <select v-model="askForm[g.id].order" class="aap-input" data-testid="aap-q-order" :aria-label="t('auditAccess.qOrder', 'Order')">
              <option value="desc">{{ t('auditAccess.newestFirst', 'Newest first') }}</option>
              <option value="asc">{{ t('auditAccess.oldestFirst', 'Oldest first') }}</option>
            </select>
          </div>
          <div v-if="(askProblem[g.id] || []).length" class="aap-problems" data-testid="aap-q-problems">
            {{ t('auditAccess.fix', 'Complete:') }} {{ problemWords(askProblem[g.id], askRead[g.id]).join(', ') }}
          </div>
          <p class="aap-muted">{{ t('auditAccess.outsideNote', 'Parties outside the grant read as "outside party 1, 2 …", the same number within one answer. The question is written to the read log beside the read.') }}</p>
          <button class="aap-btn" type="submit" :disabled="busy === `${g.id}:${askRead[g.id]}`" data-testid="aap-q-ask">
            <Icon name="mdi:magnify" /> {{ t('auditAccess.ask', 'Read') }}
          </button>
        </form>
        <div v-if="answer && answer.grant === g.id" class="aap-answer">
          <JsonViewer :data="answer.data" :label="answer.read" />
        </div>

        <!-- V0674 74-RF2: openings, asked under a live grant over an account or an organization -->
        <div v-if="canOpen(g)" class="aap-openings" :data-testid="`aap-openings-${g.id}`" data-tour="aud-openings">
          <div class="aap-h2">{{ t('auditAccess.openingsTitle', 'Openings') }}</div>
          <p class="aap-muted">
            {{ t('auditAccess.openingsSub', 'An opening shows what one attested commitment holds, sealed to a key you name. You name the key, then ask by the attestation\'s id; the audited agent delivers it.') }}
          </p>
          <div class="aap-row2">
            <input v-model="openKeyIn[g.id]" class="aap-input" spellcheck="false" data-testid="aap-key-input"
                   :placeholder="t('auditAccess.keyPh', 'Your X25519 public key (32 bytes, base64)')" />
            <button class="aap-btn" :disabled="busy === `${g.id}:key`" data-testid="aap-key-set" @click="nameKey(g)">
              <Icon name="mdi:key-variant" /> {{ t('auditAccess.nameKey', 'Name the key') }}
            </button>
          </div>
          <div v-if="openKeyNamed[g.id]" class="aap-muted" data-testid="aap-key-named">
            {{ t('auditAccess.keyNamed', 'Openings under this grant are sealed to') }} <span class="aap-mono">{{ openKeyNamed[g.id] }}</span>
          </div>
          <div class="aap-row2">
            <input v-model="openAttIn[g.id]" class="aap-input" spellcheck="false" data-testid="aap-ask-input"
                   :placeholder="t('auditAccess.attPh', 'The attestation\'s id')" />
            <button class="aap-btn" :disabled="busy === `${g.id}:ask`" data-testid="aap-ask" @click="askOpening(g)">
              <Icon name="mdi:magnify" /> {{ t('auditAccess.askOpening', 'Ask the opening') }}
            </button>
          </div>
          <div v-if="openProblem[g.id]" class="aap-problems" data-testid="aap-opening-problem">{{ openProblem[g.id] }}</div>
          <div v-if="openMsg[g.id]" class="aap-msg aap-msg--err" data-testid="aap-opening-msg">{{ openMsg[g.id] }}</div>
          <ul v-if="(openRows[g.id] || []).length" class="aap-reads">
            <li v-for="o in openRows[g.id]" :key="o.id" data-testid="aap-opening-row">
              <span class="aap-mono">{{ o.id }}</span> · {{ o.state }} · {{ t('auditAccess.openingOf', 'of') }} <span class="aap-mono">{{ o.agent_did }}</span>
              · {{ t('auditAccess.askedAt', 'asked') }} {{ when(o.requested_at) }}<span v-if="o.delivered_at"> · {{ t('auditAccess.deliveredAt', 'delivered') }} {{ when(o.delivered_at) }}</span>
            </li>
          </ul>
          <p class="aap-muted" data-testid="aap-deliver-note">
            {{ t('auditAccess.deliverNote', 'The agent delivers an opening through the API (the SDK seals it to your key); nothing on this page delivers one. This list is what you asked in this visit.') }}
          </p>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.aap-root { display: flex; flex-direction: column; gap: 14px; }
.aap-title { font-size: 14px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--cmd-text, #d7e3ef); }
.aap-sub { margin: 6px 0 0; font-size: 11.5px; line-height: 1.55; max-width: 680px; color: var(--cmd-text-muted, #758296); }
.aap-h { font-size: 11px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: var(--cmd-text-muted, #758296); margin-top: 6px; }
.aap-msg { font-size: 11.5px; padding: 8px 12px; border-radius: 6px; }
.aap-msg--ok { color: #7ce38b; background: rgba(80 220 130 / 0.08); border: 1px solid rgba(80 220 130 / 0.25); }
.aap-msg--err { color: #ff8a80; background: rgba(255 90 80 / 0.08); border: 1px solid rgba(255 90 80 / 0.25); }
.aap-form { display: flex; flex-direction: column; gap: 8px; padding: 12px 13px; border: 1px solid rgba(120 140 160 / 0.18); border-radius: 8px; }
.aap-scope { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--cmd-text, #d7e3ef); }
.aap-off { opacity: 0.5; }
.aap-input { width: 100%; box-sizing: border-box; padding: 7px 10px; font-size: 12px; border-radius: 6px; background: rgba(10 16 22 / 0.35);
  border: 1px solid rgba(120 140 160 / 0.25); color: var(--cmd-text, #d7e3ef); }
.aap-input--num { width: 72px; }
.aap-row2 { display: flex; gap: 10px; align-items: center; }
.aap-days { display: flex; gap: 6px; align-items: center; font-size: 11px; color: var(--cmd-text-muted, #758296); }
.aap-problems { font-size: 11px; color: #ffd479; }
.aap-network { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; margin: 0; font-size: 11.5px; line-height: 1.5; color: var(--cmd-text, #d7e3ef); }
.aap-btn { align-self: flex-start; display: inline-flex; align-items: center; gap: 5px; padding: 6px 14px; font-size: 11px; font-weight: 600;
  border-radius: 6px; cursor: pointer; background: transparent; color: var(--nc-primary, #58a6ff); border: 1px solid rgba(var(--nc-primary-rgb, 64 156 255) / 0.45); }
.aap-btn:disabled { opacity: 0.5; cursor: default; }
.aap-btn--quiet { color: var(--cmd-text-muted, #758296); border-color: rgba(120 140 160 / 0.3); }
.aap-btn--no { color: #ff8a80; border-color: rgba(255 90 80 / 0.45); }
.aap-empty { display: flex; align-items: center; gap: 8px; padding: 16px 14px; font-size: 12px; color: var(--cmd-text-muted, #758296);
  border: 1px dashed rgba(120 140 160 / 0.25); border-radius: 8px; }
.aap-grant { padding: 11px 13px; border: 1px solid rgba(120 140 160 / 0.18); border-radius: 8px; background: rgba(10 16 22 / 0.35);
  display: flex; flex-direction: column; gap: 6px; }
.aap-grant-main { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.aap-state { font-size: 9.5px; letter-spacing: 0.1em; text-transform: uppercase; padding: 2px 8px; border-radius: 999px; border: 1px solid currentColor; }
.aap-state--live { color: #7ce38b; }
.aap-state--revoked, .aap-state--expired { color: #ff8a80; }
.aap-scope-name { font-size: 13px; font-weight: 600; color: var(--cmd-text, #d7e3ef); }
.aap-purpose { font-size: 12px; color: var(--cmd-text, #d7e3ef); }
.aap-meta, .aap-muted { font-size: 10.5px; color: var(--cmd-text-muted, #758296); }
.aap-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.aap-reads { margin: 0; padding-left: 16px; font-size: 11px; color: var(--cmd-text, #d7e3ef); }
.aap-mono { font-family: var(--font-mono, monospace); }
.aap-answer { margin-top: 4px; }
.aap-ask { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border: 1px dashed rgba(120 140 160 / 0.3); border-radius: 8px; }
.aap-openings { display: flex; flex-direction: column; gap: 8px; margin-top: 6px; padding-top: 10px; border-top: 1px solid rgba(120 140 160 / 0.18); }
.aap-h2 { font-size: 10.5px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: var(--cmd-text-muted, #758296); }
</style>
