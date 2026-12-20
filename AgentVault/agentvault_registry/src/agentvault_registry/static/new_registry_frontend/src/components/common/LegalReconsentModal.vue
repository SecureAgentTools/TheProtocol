<script setup lang="ts">
/**
 * §LEGALKIT (Terms § 10.2): after a material change the platform asks for renewed acceptance at the next login.
 * Shown when /developers/me says `tos_reconsent_required`; "Later" dismisses it for this browser session and
 * nothing is blocked (the Terms let a person continue under the old version until a feature needs the new one).
 * Accepting posts to /api/v1/legal/accept with the version the registry serves; a stale version is refused
 * with the current one, and the modal reloads the profile either way.
 */
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/composables/useI18n'
import { apiClient } from '@/services/api/client'
import { loadLegalConfig, useLegalConfig } from '@/services/legal/config'

const auth = useAuthStore()
const { t, tp } = useI18n()
const { config: legal } = useLegalConfig()

const DISMISS_KEY = 'legal.reconsent.dismissed'
const dismissed = ref(false)
const busy = ref(false)
const error = ref('')
/** B3: said when a version was refused because it moved on: one sentence, in words (never the registry's JSON) */
const notice = ref('')

const version = computed(() => auth.user?.tos_current_version || legal.value?.tos_version || '')
// V0414: the registry names the documents to accept; a profile from an older registry names none, so the Terms alone
// are asked when it says `tos_reconsent_required` (the behaviour every console had before).
const KNOWN: Record<string, { slug: string; label: string; fallback: string }> = {
  terms: { slug: 'terms', label: 'legalReconsent.documents.terms', fallback: 'Terms of Service' },
  operators: { slug: 'operators', label: 'legalReconsent.documents.operators', fallback: 'Federation Operator Terms' },
}
const documents = computed<string[]>(() => {
  const named = (auth.user?.reconsent_documents || []).filter((d) => d in KNOWN)
  if (named.length) return named
  return auth.user?.tos_reconsent_required ? ['terms'] : []
})
// V0687 87-FP (B6): "Later" hides THIS open set (these documents at these versions) for this browser session, and no other: a different
// document, or a newer version of one, asks again. It was keyed by the Terms' version alone, so a "Later" pressed while two documents
// were open also hid the one that stayed open after the other was accepted.
const openSet = computed(() => {
  const u = auth.user
  const ver = u?.reconsent_versions || {}
  return documents.value.map((d) => `${d}@${ver[d] || (d === 'terms' ? u?.tos_current_version || '' : '')}`).join(',')
})
function readDismissed(): boolean {
  try { return !!openSet.value && sessionStorage.getItem(DISMISS_KEY) === openSet.value } catch { return false }
}
function writeDismissed(): void {
  try { sessionStorage.setItem(DISMISS_KEY, openSet.value) } catch { /* private window */ }
}

dismissed.value = readDismissed()   // at once: an opened page that was told "Later" for this set never flashes the notice
watch(openSet, () => { dismissed.value = readDismissed() })

// V0683 83-GR: the day the document asked takes effect (the Terms' when they are asked), never the set's: a set that changes neither of them,
// such as one that changes only the Privacy Policy, keeps their dates. A registry older than this names no document's day and its set's day was theirs.
// V0687 87-FP (B2): the registry names each open document's version and day in the SAME answer that asks for the acceptance; the legal
// config (read when the app started, or later) only fills in for a registry older than that.
function dayOf(doc: string): string {
  const fresh = auth.user?.reconsent_effective_label?.[doc]
  if (typeof fresh === 'string' && fresh) return fresh
  const own = legal.value?.documents_effective_label?.[doc]
  return typeof own === 'string' ? own : ''
}
/** the document the text speaks of: the Terms when they are open, else the first open one */
const primary = computed(() => (documents.value.includes('terms') ? 'terms' : documents.value[0] || ''))
const effective = computed(() => (primary.value && dayOf(primary.value)) || legal.value?.effective_label || legal.value?.effective || '')
function versionOf(doc: string): string {
  const fresh = auth.user?.reconsent_versions?.[doc]
  if (typeof fresh === 'string' && fresh) return fresh
  if (doc === 'terms') return version.value
  const v = (legal.value as any)?.documents?.[doc]
  return typeof v === 'string' && v ? v : version.value
}
const labelOf = (doc: string): string => (doc in KNOWN ? t(KNOWN[doc].label, KNOWN[doc].fallback) : doc)
const show = computed(() => Boolean(auth.isAuthenticated && documents.value.length > 0 && !dismissed.value && documents.value.every((d) => versionOf(d))))
// B4: title, text and button name the documents that are open, each with its own version
const title = computed(() => {
  const ds = documents.value
  if (ds.length > 1) return t('legalReconsent.titleBoth', 'The Terms of Service and the Federation Operator Terms have changed')
  if (ds[0] === 'operators') return t('legalReconsent.titleOperators', 'The Federation Operator Terms have changed')
  return t('legalReconsent.title', 'The Terms of Service have changed')
})
const body = computed(() => {
  const version = versionOf(primary.value)
  const eff = effective.value
  if (primary.value === 'operators') {
    return eff
      ? tp('legalReconsent.bodyOperators', 'A new version of the Federation Operator Terms ({version}) applies from {effective}. Please read what changed and accept the new version; you can also decide later.', { version, effective: eff })
      : tp('legalReconsent.bodyOperatorsNoDate', 'A new version of the Federation Operator Terms ({version}) applies. Please read what changed and accept the new version; you can also decide later.', { version })
  }
  return eff
    ? tp('legalReconsent.body', 'A new version of the Terms ({version}) applies from {effective}. Please read what changed and accept the new version to keep using every feature; you can also decide later.', { version, effective: eff })
    : tp('legalReconsent.bodyNoDate', 'A new version of the Terms ({version}) applies. Please read what changed and accept the new version to keep using every feature; you can also decide later.', { version })
})
const acceptLabel = computed(() => tp('legalReconsent.acceptDocs', 'I accept {documents}',
  { documents: documents.value.map((d) => `${labelOf(d)} ${versionOf(d)}`).join(' + ') }))

async function accept(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  let asked = ''
  try {
    for (const doc of [...documents.value]) {
      asked = doc
      // a 409 is this call's own answer (the version moved on), not a failure the client's toast should print as JSON
      await apiClient.post('/legal/accept', { document: doc, version: versionOf(doc) }, { expectedStatuses: [409] })
    }
    await auth.refreshProfile()
  } catch (e: any) {
    if (e?.response?.status === 409) {
      // B3: the version in force is read again from the registry (the profile that names the open documents with their versions, and
      // the legal config, both asked afresh), never from a copy this page kept; a document accepted before the refusal is no longer
      // open, so only the open one is left
      const said = e?.response?.data?.detail
      const doc = typeof said?.document === 'string' && said.document in KNOWN ? said.document : asked
      await Promise.allSettled([auth.refreshProfile(), loadLegalConfig(true)])
      const now = (doc && versionOf(doc)) || (typeof said?.served === 'string' ? said.served : '')
      notice.value = tp('legalReconsent.refreshed',
        'The version of {document} changed while this window was open. Version {version} is now in force: please read it and accept again.',
        { document: doc ? labelOf(doc) : '', version: now })
      return
    }
    error.value = t('legalReconsent.error', 'Your acceptance could not be recorded. Reload the page and try again.')
  } finally {
    busy.value = false
  }
}
function later(): void {
  notice.value = ''
  writeDismissed()
  dismissed.value = true
}
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="lrc-backdrop" role="dialog" aria-modal="true" aria-labelledby="lrc-title" data-testid="legal-reconsent">
      <div class="lrc-card">
        <h2 id="lrc-title" class="lrc-title">{{ title }}</h2>
        <!-- §FESUITE (2026-10-09): the date comes from the legal config; while that read has not answered, the sentence
             says no date rather than "applies from ." (sweeps/recovery on V0587, 39 admin pages) -->
        <p class="lrc-body" data-testid="legal-reconsent-body">{{ body }}</p>
        <ul class="lrc-docs" data-testid="legal-reconsent-documents">
          <li v-for="doc in documents" :key="doc">
            <a :href="`#/legal/${KNOWN[doc].slug}`" target="_blank" rel="noopener noreferrer">{{ t(KNOWN[doc].label, KNOWN[doc].fallback) }}</a>
            <span class="lrc-doc-version">v{{ versionOf(doc) }}</span>
            <span v-if="dayOf(doc)" class="lrc-doc-day">{{ tp('legalReconsent.docDay', 'applies from {day}', { day: dayOf(doc) }) }}</span>
          </li>
        </ul>
        <p class="lrc-links">
          <a href="#/legal/changes" target="_blank" rel="noopener noreferrer">{{ t('legalReconsent.changes', 'What changed') }}</a>
        </p>
        <p v-if="notice" class="lrc-notice" role="status" data-testid="legal-reconsent-notice">{{ notice }}</p>
        <p v-if="error" class="lrc-error">{{ error }}</p>
        <!-- V0687 87-FP2: the accept button comes first (on a phone it is the top one, both buttons as wide as the card); where the
             window is wide the row keeps its old look, Later on the left and the accept button on the right -->
        <div class="lrc-actions" data-testid="legal-reconsent-actions">
          <button class="nc-btn nc-btn-primary" type="button" :disabled="busy" data-testid="legal-reconsent-accept" @click="accept">{{ acceptLabel }}</button>
          <button class="nc-btn nc-btn-secondary" type="button" data-testid="legal-reconsent-later" @click="later">{{ t('legalReconsent.later', 'Later') }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.lrc-backdrop { position: fixed; inset: 0; z-index: 10080; display: flex; align-items: center; justify-content: center; padding: 16px; background: rgba(4, 8, 14, 0.72); backdrop-filter: none; }
.lrc-card { width: min(560px, 100%); background: var(--nc-surface, #0c1118); color: var(--nc-text, #e6edf3); border: 1px solid var(--nc-border, #22303f); border-radius: 12px; padding: 22px 22px 18px; box-shadow: 0 24px 60px rgba(0,0,0,.5); }
.lrc-title { margin: 0 0 10px; font-size: 1.15rem; }
.lrc-body { margin: 0 0 12px; line-height: 1.5; font-size: 0.95rem; }
.lrc-links { display: flex; gap: 16px; margin: 0 0 12px; font-size: 0.92rem; }
.lrc-links a { text-decoration: underline; }
.lrc-notice { font-size: 0.92rem; margin: 0 0 10px; line-height: 1.45; }
.lrc-doc-day { margin-left: 0.5rem; opacity: 0.7; font-size: 0.85em; }
.lrc-error { color: var(--nc-danger, #ff6b6b); font-size: 0.9rem; margin: 0 0 10px; }
.lrc-actions { display: flex; flex-direction: row-reverse; justify-content: flex-start; gap: 10px; flex-wrap: wrap; }
@media (max-width: 480px) {
  .lrc-actions { flex-direction: column; flex-wrap: nowrap; align-items: stretch; }
  .lrc-actions .nc-btn { width: 100%; justify-content: center; text-align: center; min-height: 44px; }
}
.lrc-docs { list-style: none; margin: 0.6rem 0; padding: 0; display: flex; flex-direction: column; gap: 0.35rem; }
.lrc-docs a { font-weight: 600; }
.lrc-doc-version { margin-left: 0.5rem; opacity: 0.7; font-size: 0.85em; }
</style>
