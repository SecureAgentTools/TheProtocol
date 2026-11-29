<template>
  <div class="crt-page" data-testid="admin-certificates">
    <header class="crt-hero">
      <div class="crt-eyebrow"><Icon name="mdi:certificate" :size="14" /> {{ t('adminCertificates.eyebrow', 'WATCHTOWER · CERTIFICATES') }}</div>
      <h1 class="crt-h1">{{ t('adminCertificates.title', 'Certificates and regulator') }}</h1>
      <p class="crt-sub">
        {{ t('adminCertificates.subtitle', 'A regulator certifies a frame in writing: who regulates it, in which jurisdiction and domain, which lifecycle acts it permits, and for how long. The certificates this frame holds, and the binding that ties this frame to its regulator, are shown here as this registry holds them.') }}
      </p>
    </header>

    <div v-if="msg" class="crt-msg" :class="msg.ok ? 'crt-msg--ok' : 'crt-msg--err'" :data-ok="msg.ok ? '1' : '0'" data-testid="crt-msg">
      <Icon :name="msg.ok ? 'mdi:check-circle' : 'mdi:alert'" :size="14" /> {{ msg.text }}
    </div>

    <!-- ═══ the certificates this frame holds ═══ -->
    <section class="crt-card" data-testid="crt-held">
      <div class="crt-card-head">
        <Icon name="mdi:certificate" :size="15" /> {{ t('adminCertificates.heldHead', 'CERTIFICATES THIS FRAME HOLDS') }}
        <span v-if="heldRead === 'ok' && available" class="crt-pill crt-pill--dim" data-testid="crt-mode">{{ t('adminCertificates.mode', 'mode') }}: {{ mode }}</span>
      </div>
      <ReadFailedNotice v-if="heldRead === 'failed'" dense :retry="loadHeld" />
      <p v-else-if="heldRead === 'loading'" class="crt-empty">{{ t('adminCertificates.loading', 'Reading…') }}</p>
      <p v-else-if="!available" class="crt-empty" data-testid="crt-held-off">
        {{ t('adminCertificates.off', 'Regulatory certificates are not switched on here (REGULATORY_CERTIFICATES_MODE is off), so this frame receives and publishes none.') }}
      </p>
      <p v-else-if="!ordered.length" class="crt-empty" data-testid="crt-held-empty">
        {{ t('adminCertificates.none', 'This frame holds no regulatory certificate.') }}
      </p>
      <table v-else class="crt-table">
        <thead>
          <tr>
            <th>{{ t('adminCertificates.colRegulator', 'Regulator') }}</th>
            <th>{{ t('adminCertificates.colJurisdiction', 'Jurisdiction') }}</th>
            <th>{{ t('adminCertificates.colDomain', 'Domain') }}</th>
            <th>{{ t('adminCertificates.colActions', 'Permitted acts') }}</th>
            <th>{{ t('adminCertificates.colEnds', 'Valid until') }}</th>
            <th>{{ t('adminCertificates.colState', 'State') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in ordered" :key="c.hash" :data-state="stateOf(c)" data-testid="crt-held-row">
            <td>
              {{ c.regulator }}
              <span v-if="c.co_hosted" class="crt-pill crt-pill--warn" data-testid="crt-cohosted"
                    :title="t('adminCertificates.coHostedTip', 'The regulator runs on the same host as this frame.')">{{ t('adminCertificates.coHosted', 'same host') }}</span>
              <div v-if="c.warning" class="crt-warn">{{ c.warning }}</div>
            </td>
            <td>{{ c.jurisdiction }}</td>
            <td>{{ c.domain || '—' }}</td>
            <td class="crt-acts" data-testid="crt-acts"><template v-if="(c.permitted_actions || []).length"><span v-for="(a, i) in c.permitted_actions" :key="a" :title="actTitle(a)" :data-act="a">{{ actLabel(a) }}{{ i < c.permitted_actions.length - 1 ? ', ' : '' }}</span></template><template v-else>—</template></td>
            <td>{{ when(c.expires_at) }}<span v-if="c.withdrawn_at" class="crt-dim"> · {{ t('adminCertificates.withdrawnOn', 'withdrawn') }} {{ when(c.withdrawn_at) }}</span></td>
            <td><span class="crt-pill" :class="`crt-pill--${stateOf(c)}`" data-testid="crt-state">{{ stateLabel(stateOf(c)) }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="crt-hint">{{ t('adminCertificates.heldHint', 'A certificate shows as live while it is in force and not withdrawn. The regulator withdraws one by pushing its withdrawal list to this frame; the registry marks it here.') }}</p>
    </section>

    <!-- ═══ the regulator binding ═══ -->
    <section class="crt-card" data-testid="crt-binding-box">
      <div class="crt-card-head"><Icon name="mdi:link-variant" :size="15" /> {{ t('adminCertificates.bindingHead', 'REGULATOR BINDING') }}</div>
      <ReadFailedNotice v-if="bindingRead === 'failed'" dense :retry="loadBinding" />
      <p v-else-if="bindingRead === 'loading'" class="crt-empty">{{ t('adminCertificates.loading', 'Reading…') }}</p>
      <template v-else>
        <div v-if="bs.kind === 'none'" class="crt-empty" data-testid="crt-binding-none">
          {{ t('adminCertificates.bindingNone', 'No regulator binding is stored on this registry.') }}
        </div>
        <div v-else-if="bs.kind === 'verifies'" class="crt-rows" data-testid="crt-binding-ok">
          <div class="crt-row"><label>{{ t('adminCertificates.bState', 'State') }}</label><span class="crt-pill crt-pill--live">{{ t('adminCertificates.bVerifies', 'verifies for this frame') }}</span></div>
          <div class="crt-row"><label>{{ t('adminCertificates.bTrustDomain', 'Trust domain') }}</label><code>{{ binding?.trust_domain || '—' }}</code></div>
          <div class="crt-row"><label>{{ t('adminCertificates.bValidUntil', 'Valid until') }}</label><code>{{ binding?.valid_until ? when(binding.valid_until) : '—' }}</code></div>
          <div class="crt-row"><label>{{ t('adminCertificates.bSha', 'Document hash') }}</label><code class="crt-hash">{{ binding?.sha256 || '—' }}</code></div>
          <div v-if="binding?.updated_at" class="crt-row"><label>{{ t('adminCertificates.bStored', 'Stored') }}</label><code>{{ when(binding.updated_at) }}</code></div>
        </div>
        <div v-else class="crt-rows" data-testid="crt-binding-broken">
          <div class="crt-row"><label>{{ t('adminCertificates.bState', 'State') }}</label><span class="crt-pill crt-pill--withdrawn">{{ t('adminCertificates.bBroken', 'stored, does not verify now') }}</span></div>
          <div class="crt-row"><label>{{ t('adminCertificates.bWhy', 'Why') }}</label><span>{{ bs.why || t('adminCertificates.bWhyNone', 'The registry did not say.') }}</span></div>
          <div v-if="binding?.sha256" class="crt-row"><label>{{ t('adminCertificates.bSha', 'Document hash') }}</label><code class="crt-hash">{{ binding.sha256 }}</code></div>
        </div>

        <template v-if="canChange">
          <div v-if="bs.kind !== 'none'" class="crt-actions">
            <button class="crt-btn crt-btn--danger" :disabled="busy" data-testid="crt-binding-remove" @click="confirmRemove = true">
              {{ t('adminCertificates.remove', 'Remove the binding') }}
            </button>
          </div>
          <div class="crt-form">
            <label for="crt-binding-doc" class="crt-label">{{ bs.kind === 'none' ? t('adminCertificates.setLabel', 'Store the binding the regulator issued for this frame') : t('adminCertificates.replaceLabel', 'Replace it with a new binding') }}</label>
            <textarea id="crt-binding-doc" v-model="doc" class="crt-input crt-textarea" rows="8" spellcheck="false" data-testid="crt-binding-input"
                      :placeholder="t('adminCertificates.docPh', 'Paste the binding document (JSON, at most 16 KB). It is kept and served exactly as pasted.')" />
            <div v-if="problem" class="crt-problem" data-testid="crt-binding-problem">{{ problem }}</div>
            <button class="crt-btn" :disabled="busy || !doc.trim()" data-testid="crt-binding-set" @click="setBinding">
              {{ busy ? t('adminCertificates.saving', 'Storing…') : t('adminCertificates.set', 'Store the binding') }}
            </button>
            <p class="crt-hint">{{ t('adminCertificates.setHint', 'The registry refuses a binding that is not for this frame (its trust domain and the thumbprint of its licence key), is not signed by the key it carries, or has run out. Its refusal is shown as it words it.') }}</p>
          </div>
        </template>
        <p v-else class="crt-hint" data-testid="crt-binding-flag">
          {{ t('adminCertificates.needFlag', 'Storing or removing the binding needs the federation administration flag (admin_federation); this view only shows it to you.') }}
        </p>
      </template>
    </section>

    <ConfirmActionModal
      :show="confirmRemove"
      :title="t('adminCertificates.removeTitle', 'Remove the regulator binding?')"
      :message="t('adminCertificates.removeMessage', 'The registry stops serving its binding. The certificates this frame holds stay; the regulator can issue a new binding, which you store again.')"
      tone="danger"
      :confirm-text="t('adminCertificates.removeConfirm', 'Remove')"
      :busy="busy"
      @close="confirmRemove = false"
      @confirm="removeBinding"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { hasAdminFlag } from '@/composables/usePermissions'
import { appLocale } from '@/services/appLocale'
import { refusalWords, regulatoryAdminApi } from '@/services/api/regulatoryAdmin'
import { bindingState, heldInOrder, heldState, type BindingStatus, type HeldCertificate, type HeldState } from '@/services/regulatory'
import { useAuthStore } from '@/stores/auth'

/**
 * V0674 74-RF2: a certified frame's side of the Regulator in the console. The certificates this frame holds (GET /admin/regulatory-certificates/held) and its
 * regulator binding (GET, PUT and DELETE /admin/federation/regulator-binding, the last two on a mainframe), every refusal shown as the API words it. A read that
 * failed says so and is never drawn as "none"; a rail that is off says it is off. The rules are the registry's; this view carries them.
 */
const MAX_BINDING_BYTES = 16 * 1024
const { t } = useI18n()
const { actLabel, actTitle } = useRegulatedAct()
const auth = useAuthStore()
const canChange = computed(() => hasAdminFlag(auth.user, 'federation'))

const heldRead = ref<'loading' | 'ok' | 'failed'>('loading')
const available = ref(true)
const mode = ref('')
const held = ref<HeldCertificate[]>([])
const bindingRead = ref<'loading' | 'ok' | 'failed'>('loading')
const binding = ref<BindingStatus | null>(null)
const busy = ref(false)
const doc = ref('')
const problem = ref('')
const confirmRemove = ref(false)
const msg = ref<{ ok: boolean; text: string } | null>(null)

const nowMs = () => Date.now()
const ordered = computed(() => heldInOrder(held.value, nowMs()))
const bs = computed(() => bindingState(binding.value))
const stateOf = (c: HeldCertificate): HeldState => heldState(c, nowMs())
const stateLabel = (s: HeldState) => s === 'live' ? t('adminCertificates.live', 'live') : s === 'withdrawn' ? t('adminCertificates.withdrawn', 'withdrawn') : t('adminCertificates.expired', 'expired')

function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return new Date(iso).toLocaleString(appLocale()) } catch { return String(iso) }
}

async function loadHeld() {
  heldRead.value = 'loading'
  try {
    const r = await regulatoryAdminApi.held()
    available.value = r.available
    mode.value = r.mode
    held.value = r.certificates
    heldRead.value = 'ok'
  } catch {
    heldRead.value = 'failed'
  }
}

async function loadBinding() {
  bindingRead.value = 'loading'
  try {
    binding.value = await regulatoryAdminApi.binding()
    bindingRead.value = 'ok'
  } catch {
    bindingRead.value = 'failed'
  }
}

/** what can be said about the document before the registry is asked: it is JSON, and it fits the 16 KB the registry keeps (the registry decides everything else) */
function problemWith(raw: string): string {
  if (new TextEncoder().encode(raw).length > MAX_BINDING_BYTES) return t('adminCertificates.tooBig', 'The document is over 16 KB: the registry keeps at most 16 KB.')
  try { JSON.parse(raw) } catch { return t('adminCertificates.notJson', 'This is not JSON: paste the binding document exactly as the regulator issued it.') }
  return ''
}

async function setBinding() {
  msg.value = null
  problem.value = problemWith(doc.value)
  if (problem.value) return
  busy.value = true
  try {
    const out = await regulatoryAdminApi.putBinding(doc.value)
    msg.value = { ok: true, text: t('adminCertificates.stored', 'The binding is stored.') + (out?.sha256 ? ` (${out.sha256.slice(0, 12)}…)` : '') }
    doc.value = ''
  } catch (e: any) {
    msg.value = { ok: false, text: refusalWords(e, t('adminCertificates.failed', 'That did not work.')) }
  } finally {
    busy.value = false
    await loadBinding()
  }
}

async function removeBinding() {
  confirmRemove.value = false
  msg.value = null
  busy.value = true
  try {
    const out = await regulatoryAdminApi.deleteBinding()
    msg.value = { ok: true, text: out?.removed ? t('adminCertificates.removed', 'The binding is removed.') : t('adminCertificates.nothingToRemove', 'There was no binding to remove.') }
  } catch (e: any) {
    msg.value = { ok: false, text: refusalWords(e, t('adminCertificates.failed', 'That did not work.')) }
  } finally {
    busy.value = false
    await loadBinding()
  }
}

onMounted(() => { void loadHeld(); void loadBinding() })
</script>

<style scoped>
.crt-page { max-width: 1120px; margin: 0 auto; padding: 24px 20px 80px; }
.crt-hero { margin-bottom: 18px; }
.crt-eyebrow { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; letter-spacing: 2px; color: var(--brand-primary, #00e5ff); opacity: .85; }
.crt-h1 { margin: 6px 0 4px; font-size: 26px; font-weight: 300; }
.crt-sub { margin: 0; max-width: 780px; color: var(--text-secondary, #9ab); font-size: 13.5px; line-height: 1.55; }
.crt-msg { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 14px; border: 1px solid; }
.crt-msg--ok { border-color: rgba(0, 220, 130, .4); background: rgba(0, 220, 130, .08); color: #7ce8b8; }
.crt-msg--err { border-color: rgba(255, 90, 90, .45); background: rgba(255, 90, 90, .08); color: #ff9c9c; }
.crt-card { border: 1px solid var(--border-color, rgba(120, 160, 200, .18)); border-radius: 12px; background: var(--bg-elevated, rgba(10, 18, 30, .55)); padding: 16px 18px; margin-bottom: 18px; }
.crt-card-head { display: flex; align-items: center; gap: 8px; font-size: 12px; letter-spacing: 1.6px; color: var(--text-secondary, #9ab); margin-bottom: 12px; }
.crt-empty { font-size: 13px; color: var(--text-secondary, #9ab); margin: 4px 0; }
.crt-hint { font-size: 12.5px; color: var(--text-secondary, #9ab); line-height: 1.5; margin: 10px 0 0; }
.crt-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.crt-table th { text-align: left; padding: 6px 8px; color: var(--text-secondary, #9ab); font-size: 11px; letter-spacing: 1px; text-transform: uppercase; border-bottom: 1px solid var(--border-color, rgba(120, 160, 200, .25)); }
.crt-table td { padding: 8px; border-bottom: 1px solid rgba(120, 160, 200, .08); vertical-align: top; }
.crt-acts { font-size: 11.5px; word-break: break-word; }
.crt-warn { margin-top: 4px; font-size: 11.5px; color: #f0c95c; }
.crt-dim { color: var(--text-secondary, #9ab); font-size: 11.5px; }
.crt-pill { padding: 2px 9px; border-radius: 999px; font-size: 10.5px; letter-spacing: .8px; text-transform: uppercase; border: 1px solid; margin-left: 8px; white-space: nowrap; }
.crt-pill--live { border-color: rgba(0, 220, 130, .5); color: #7ce8b8; margin-left: 0; }
.crt-pill--withdrawn, .crt-pill--expired { border-color: rgba(255, 90, 90, .55); color: #ff8a8a; margin-left: 0; }
.crt-pill--warn { border-color: rgba(240, 180, 41, .55); color: #f0c95c; }
.crt-pill--dim { border-color: var(--border-color, rgba(120, 160, 200, .35)); color: var(--text-secondary, #9ab); }
.crt-rows { display: grid; gap: 6px; }
.crt-row { display: flex; gap: 12px; align-items: baseline; font-size: 13px; }
.crt-row label { flex: 0 0 140px; color: var(--text-secondary, #9ab); font-size: 12px; }
.crt-hash { font-size: 11px; word-break: break-all; opacity: .85; }
.crt-actions { margin-top: 12px; }
.crt-form { margin-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.crt-label { font-size: 12px; color: var(--text-secondary, #9ab); }
.crt-input { background: rgba(0, 0, 0, .25); border: 1px solid var(--border-color, rgba(120, 160, 200, .25)); border-radius: 8px; color: var(--text-primary, #e8f1fa); padding: 8px 10px; font-size: 12.5px; width: 100%; box-sizing: border-box; }
.crt-textarea { resize: vertical; font-family: var(--font-mono, monospace); line-height: 1.45; }
.crt-problem { font-size: 12px; color: #f0c95c; }
.crt-btn { align-self: flex-start; border: 1px solid var(--brand-primary, #00e5ff); background: transparent; color: var(--brand-primary, #00e5ff); border-radius: 8px; padding: 7px 14px; font-size: 12.5px; cursor: pointer; }
.crt-btn:disabled { opacity: .4; cursor: default; }
.crt-btn--danger { border-color: #ff5a5a; color: #ff7a7a; }
@media (max-width: 720px) {
  .crt-table { display: block; overflow-x: auto; }
  .crt-row { flex-direction: column; gap: 2px; }
  .crt-row label { flex: none; }
}
</style>
