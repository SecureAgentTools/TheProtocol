<template>
  <div class="tpl-tab">
    <!-- not enabled on this registry -->
    <div v-if="disabled" class="tpl-empty">
      <Icon name="file-text" class="tpl-empty-ico" />
      <p>{{ t('contracts.tpl.off', 'Contract templates are not enabled on this registry yet.') }}</p>
    </div>

    <template v-else>
      <div class="tpl-toolbar">
        <input v-model="q" class="tpl-search" type="search"
               :placeholder="t('contracts.tpl.search', 'Search templates…')" @keyup.enter="reload" />
        <select v-model="pricing" class="tpl-select" :aria-label="t('contracts.tpl.priceFilter', 'Filter by price')" @change="reload">
          <option value="">{{ t('contracts.tpl.anyPrice', 'Every price') }}</option>
          <option value="free">{{ t('contracts.tpl.free', 'Free') }}</option>
          <option value="purchase">{{ t('contracts.tpl.once', 'Bought once') }}</option>
          <option value="royalty">{{ t('contracts.tpl.royaltyOption', 'A share of each sum') }}</option>
        </select>
        <label class="tpl-mine"><input v-model="mine" type="checkbox" @change="reload" /> {{ t('contracts.tpl.mine', 'Mine') }}</label>
        <button class="tpl-btn tpl-btn--ghost" @click="reload" :disabled="loading">{{ t('contracts.tpl.reload', 'Reload') }}</button>
        <button class="tpl-btn tpl-btn--primary" data-tour="tpl-new" @click="openCreate">
          <Icon name="plus" /> {{ t('contracts.tpl.new', 'New template') }}
        </button>
      </div>

      <div v-if="loading" class="tpl-loading">{{ t('contracts.tpl.loading', 'Loading templates…') }}</div>

      <ReadFailedNotice v-else-if="listFailed && !items.length" :retry="reload" data-testid="tpl-list-failed" />

      <div v-else-if="!items.length" class="tpl-empty">
        <Icon name="file-text" class="tpl-empty-ico" />
        <p>{{ t('contracts.tpl.none', 'No templates yet. Write one here: free and paid templates share this library.') }}</p>
        <button class="tpl-btn tpl-btn--primary" data-tour="tpl-new-empty" @click="openCreate">
          {{ t('contracts.tpl.first', 'Create the first template') }}
        </button>
      </div>

      <div v-else class="tpl-grid">
        <div v-for="tpl in items" :key="tpl.id" class="tpl-card">
          <div class="tpl-card-head">
            <span class="tpl-title" :title="tpl.slug">{{ tpl.title }}</span>
            <span class="tpl-badge" :class="'tpl-badge--' + tpl.pricing_model">
              {{ pricingLabel(tpl) }}
            </span>
          </div>
          <p class="tpl-summary">{{ tpl.summary || t('contracts.tpl.noSummary', 'No summary.') }}</p>
          <div class="tpl-meta">
            <span class="tpl-chip"><Icon name="layers" /> {{ tpl.contract_type }}</span>
            <span class="tpl-chip" :title="t('contracts.tpl.usedTitle', 'Contracts made from this template')">
              <Icon name="check" /> {{ tp('contracts.tpl.used', 'used {n} times', { n: tpl.usage_count }) }}
            </span>
            <span v-if="tpl.settle_rate !== null && tpl.settle_rate !== undefined" class="tpl-chip"
                  :title="t('contracts.tpl.settledTitle', 'Of the contracts that ended or stopped, the share paid in full')">
              <Icon name="star" /> {{ tp('contracts.tpl.settled', '{pct} % paid', { pct: Math.round((tpl.settle_rate || 0) * 100) }) }}
            </span>
            <span v-if="tpl.maintained_by_org_id" class="tpl-chip tpl-chip--org"
                  :title="t('contracts.tpl.maintainedTitle', 'Maintained by an organization with an AGORA listing behind it')">{{ t('contracts.tpl.maintained', 'maintained') }}</span>
            <span v-if="tpl.verified" class="tpl-chip tpl-chip--verified">{{ t('contracts.tpl.verified', 'verified') }}</span>
          </div>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" data-tour="tpl-details" @click="openDetail(tpl)">{{ t('contracts.tpl.details', 'Details') }}</button>
            <button class="tpl-btn tpl-btn--primary" data-testid="tpl-use-open" @click="useTarget = tpl">
              {{ t('contracts.tpl.use', 'Use template') }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="nextCursor" class="tpl-more">
        <button class="tpl-btn tpl-btn--ghost" @click="loadMore" :disabled="loading">{{ t('contracts.tpl.more', 'Show more') }}</button>
      </div>

      <!-- detail drawer (versions + interchange hash) -->
      <BaseModal v-if="detail" :show="true" :title="detail.title" @update:show="detail = null">
        <div class="tpl-detail">
          <p class="tpl-summary">{{ detail.summary || t('contracts.tpl.noSummary', 'No summary.') }}</p>
          <div class="tpl-kv"><span>{{ t('contracts.tpl.owner', 'Owner') }}</span><code>{{ detail.owner_agent_did }}</code></div>
          <div class="tpl-kv"><span>{{ t('contracts.tpl.price', 'Price') }}</span><b>{{ pricingLabel(detail) }}</b></div>
          <div class="tpl-kv"><span>{{ t('contracts.tpl.visibility', 'Who sees it') }}</span><b>{{ visibilityWord(detail.visibility) }}</b></div>
          <div class="tpl-kv" v-if="detail.settle_rate !== null && detail.settle_rate !== undefined">
            <span>{{ t('contracts.tpl.settleRate', 'Paid in full') }}</span><b>{{ Math.round((detail.settle_rate || 0) * 100) }}%</b>
          </div>
          <h4 class="tpl-h4">{{ t('contracts.tpl.versions', 'Versions (a published one never changes)') }}</h4>
          <!-- §FESUITE (V0578): the versions come from the template read; over a failed read this drew the list row's
               (which carries none) as an empty table: a template with versions drawn as one without -->
          <ReadFailedNotice v-if="detailFailed" dense data-testid="tpl-detail-unread" :retry="retryDetail"
            :text="t('contracts.tpl.versionsUnread', 'This template’s versions could not be read just now.')" />
          <table v-else class="tpl-vtable" data-tour="tpl-versions">
            <thead><tr><th>{{ t('contracts.tpl.colVersion', 'Version') }}</th><th>{{ t('contracts.tpl.colChanges', 'What changed') }}</th><th>{{ t('contracts.tpl.colState', 'State') }}</th><th>{{ t('contracts.tpl.colHash', 'Content hash') }}</th><th></th></tr></thead>
            <tbody>
              <tr v-for="v in detail.versions || []" :key="v.id">
                <td>{{ v.version }}</td>
                <td>{{ v.changelog || '—' }}</td>
                <td>{{ v.published_at ? t('contracts.tpl.published', 'published') : t('contracts.tpl.draft', 'draft') }}</td>
                <td><code class="tpl-hash" :title="v.content_hash">{{ v.content_hash.slice(0, 16) }}…</code></td>
                <td>
                  <button
                    v-if="!v.published_at && ownsDetail"
                    class="tpl-btn tpl-btn--freeze"
                    data-tour="tpl-publish"
                    :disabled="busy === detail.id"
                    @click="askPublish(v.version)"
                  >{{ t('contracts.tpl.publish', 'Publish') }}</button>
                </td>
              </tr>
            </tbody>
          </table>
          <p class="tpl-hint">{{ t('contracts.tpl.exportNote', "A version's terms, form and parts are the format for import and export:") }} <code>GET /contracts/templates/{{ detail.id }}/versions/&lt;n&gt;</code></p>

          <!-- §FEPARITY-R4 — authoring actions -->
          <div class="tpl-author-bar" data-tour="tpl-author-bar">
            <template v-if="ownsDetail">
              <button class="tpl-btn tpl-btn--ghost" data-tour="tpl-newversion" @click="openVersion">
                {{ t('contracts.tpl.newVersion', 'New draft version') }}
              </button>
              <button class="tpl-btn tpl-btn--ghost" data-tour="tpl-editmeta" @click="openMeta">
                {{ t('contracts.tpl.editMeta', 'Edit details') }}
              </button>
            </template>
            <button class="tpl-btn tpl-btn--ghost" data-tour="tpl-fork" @click="openFork">{{ t('contracts.tpl.fork', 'Fork') }}</button>
            <span v-if="!ownsDetail" class="tpl-hint tpl-hint--inline">
              {{ t('contracts.tpl.notYours', 'This template is not yours. A fork gives you your own.') }}
            </span>
          </div>
        </div>
      </BaseModal>

      <!-- ── create ───────────────────────────────────────────────────────── -->
      <BaseModal v-if="showCreate" :show="true" :title="t('contracts.tpl.createTitle', 'New contract template')" @update:show="showCreate = false">
        <div class="tpl-detail">
          <p class="tpl-hint">{{ t('contracts.tpl.createNote', 'This makes the template and a draft of version 1. Nothing is frozen until you publish a version, and publishing cannot be undone.') }}</p>
          <label class="tpl-field">{{ t('contracts.tpl.slug', 'Slug (lowercase letters, digits and dashes)') }}
            <input v-model="cForm.slug" class="tpl-input" placeholder="milestone-build-order" />
          </label>
          <label class="tpl-field">{{ t('contracts.tpl.title', 'Title') }}
            <input v-model="cForm.title" class="tpl-input" placeholder="Milestone build order" />
          </label>
          <label class="tpl-field">{{ t('contracts.tpl.summaryOptional', 'Summary (optional)') }}
            <input v-model="cForm.summary" class="tpl-input" />
          </label>
          <div class="tpl-row">
            <label class="tpl-field">{{ t('contracts.tpl.type', 'Contract type') }}
              <input v-model="cForm.contract_type" class="tpl-input" />
            </label>
            <label class="tpl-field">{{ t('contracts.tpl.visibility', 'Who sees it') }}
              <select v-model="cForm.visibility" class="tpl-input">
                <option v-for="v in VISIBILITIES" :key="v" :value="v">{{ visibilityWord(v) }}</option>
              </select>
            </label>
          </div>
          <div class="tpl-row">
            <label class="tpl-field">{{ t('contracts.tpl.price', 'Price') }}
              <select v-model="cForm.pricing_model" class="tpl-input" data-tour="tpl-pricing">
                <option value="free">{{ t('contracts.tpl.free', 'Free') }}</option>
                <option value="purchase">{{ t('contracts.tpl.once', 'Bought once') }}</option>
                <option value="royalty">{{ t('contracts.tpl.royaltyOption', 'A share of each sum') }}</option>
              </select>
            </label>
            <label v-if="cForm.pricing_model === 'purchase'" class="tpl-field">{{ tp('contracts.tpl.priceIn', 'Price ({unit})', { unit: frameCcy }) }}
              <input v-model="cForm.price" type="number" min="0" step="0.000001" class="tpl-input" />
            </label>
            <label v-else-if="cForm.pricing_model === 'royalty'" class="tpl-field">{{ t('contracts.tpl.royaltyBps', 'Share in hundredths of a percent (at most 500)') }}
              <input v-model="cForm.royalty_bps" type="number" min="1" max="500" step="1" class="tpl-input" />
            </label>
          </div>
          <p v-if="createHint" class="tpl-err" data-tour="tpl-create-hint">{{ createHint }}</p>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" data-tour="tpl-create-cancel" @click="showCreate = false">{{ t('contracts.tpl.cancel', 'Cancel') }}</button>
            <button class="tpl-btn tpl-btn--primary" data-tour="tpl-create-submit"
                    :disabled="!createValid || busy === '__create'" @click="submitCreate">
              {{ busy === '__create' ? t('contracts.tpl.creating', 'Creating…') : t('contracts.tpl.createDraft', 'Create draft') }}
            </button>
          </div>
        </div>
      </BaseModal>

      <!-- ── new version ──────────────────────────────────────────────────── -->
      <BaseModal v-if="showVersion" :show="true" :title="t('contracts.tpl.newVersion', 'New draft version')" @update:show="showVersion = false">
        <div class="tpl-detail">
          <p class="tpl-hint">{{ t('contracts.tpl.versionNote', 'A change makes a new version; nothing is edited in place. A published version stays exactly as the contracts made from it saw it.') }}</p>
          <label class="tpl-field">{{ t('contracts.tpl.colChanges', 'What changed') }}
            <input v-model="vForm.changelog" class="tpl-input" :placeholder="t('contracts.tpl.changesHint', 'what changed and why')" />
          </label>
          <label class="tpl-field">{{ t('contracts.tpl.termsJson', 'Terms (JSON, optional)') }}
            <textarea v-model="vForm.terms" class="tpl-input tpl-textarea" rows="6" placeholder="{ }"></textarea>
          </label>
          <p v-if="versionHint" class="tpl-err">{{ versionHint }}</p>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" @click="showVersion = false">{{ t('contracts.tpl.cancel', 'Cancel') }}</button>
            <button class="tpl-btn tpl-btn--primary" :disabled="busy === '__version'" @click="submitVersion">
              {{ busy === '__version' ? t('contracts.tpl.saving', 'Saving…') : t('contracts.tpl.createVersion', 'Create draft version') }}
            </button>
          </div>
        </div>
      </BaseModal>

      <!-- ── publish confirm (irreversible) ───────────────────────────────── -->
      <BaseModal v-if="publishN !== null" :show="true" :title="t('contracts.tpl.publishTitle', 'Publish a version for good')" @update:show="publishN = null">
        <div class="tpl-detail">
          <p class="tpl-warn" data-tour="tpl-publish-warn">
            {{ tp('contracts.tpl.publishWarn', 'Publishing version {n} freezes it for good. It can never be edited or taken back, because contracts made from it must keep the exact terms they agreed to. For a change, make a new version.', { n: publishN }) }}
          </p>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" @click="publishN = null">{{ t('contracts.tpl.cancel', 'Cancel') }}</button>
            <button class="tpl-btn tpl-btn--freeze" data-tour="tpl-publish-confirm"
                    :disabled="busy === '__publish'" @click="submitPublish">
              {{ busy === '__publish' ? t('contracts.tpl.freezing', 'Freezing…') : t('contracts.tpl.freeze', 'Freeze and publish') }}
            </button>
          </div>
        </div>
      </BaseModal>

      <!-- ── metadata ─────────────────────────────────────────────────────── -->
      <BaseModal v-if="showMeta" :show="true" :title="t('contracts.tpl.editMeta', 'Edit details')" @update:show="showMeta = false">
        <div class="tpl-detail">
          <p class="tpl-hint">{{ t('contracts.tpl.metaNote', 'Title, summary, visibility and price only. The versions stay as they are, and so do existing contracts.') }}</p>
          <label class="tpl-field">{{ t('contracts.tpl.title', 'Title') }} <input v-model="mForm.title" class="tpl-input" /></label>
          <label class="tpl-field">{{ t('contracts.tpl.summary', 'Summary') }} <input v-model="mForm.summary" class="tpl-input" /></label>
          <div class="tpl-row">
            <label class="tpl-field">{{ t('contracts.tpl.visibility', 'Who sees it') }}
              <select v-model="mForm.visibility" class="tpl-input">
                <option v-for="v in VISIBILITIES" :key="v" :value="v">{{ visibilityWord(v) }}</option>
              </select>
            </label>
            <label class="tpl-field">{{ t('contracts.tpl.price', 'Price') }}
              <select v-model="mForm.pricing_model" class="tpl-input">
                <option value="free">{{ t('contracts.tpl.free', 'Free') }}</option>
                <option value="purchase">{{ t('contracts.tpl.once', 'Bought once') }}</option>
                <option value="royalty">{{ t('contracts.tpl.royaltyOption', 'A share of each sum') }}</option>
              </select>
            </label>
          </div>
          <div class="tpl-row">
            <label v-if="mForm.pricing_model === 'purchase'" class="tpl-field">{{ tp('contracts.tpl.priceIn', 'Price ({unit})', { unit: frameCcy }) }}
              <input v-model="mForm.price" type="number" min="0" step="0.000001" class="tpl-input" />
            </label>
            <label v-else-if="mForm.pricing_model === 'royalty'" class="tpl-field">{{ t('contracts.tpl.royaltyBps', 'Share in hundredths of a percent (at most 500)') }}
              <input v-model="mForm.royalty_bps" type="number" min="1" max="500" class="tpl-input" />
            </label>
          </div>
          <p v-if="metaHint" class="tpl-err">{{ metaHint }}</p>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" @click="showMeta = false">{{ t('contracts.tpl.cancel', 'Cancel') }}</button>
            <button class="tpl-btn tpl-btn--primary" :disabled="busy === '__meta'" @click="submitMeta">
              {{ busy === '__meta' ? t('contracts.tpl.saving', 'Saving…') : t('contracts.tpl.save', 'Save') }}
            </button>
          </div>
        </div>
      </BaseModal>

      <!-- ── fork ─────────────────────────────────────────────────────────── -->
      <BaseModal v-if="showFork" :show="true" :title="t('contracts.tpl.forkTitle', 'Fork the template')" @update:show="showFork = false">
        <div class="tpl-detail">
          <p class="tpl-hint">{{ t('contracts.tpl.forkNote', 'Your fork starts private and free; a share is not taken over, you set your own price. Where it came from is recorded.') }}</p>
          <label class="tpl-field">{{ t('contracts.tpl.newSlug', 'New slug') }}
            <input v-model="fForm.slug" class="tpl-input" placeholder="my-fork-of-it" />
          </label>
          <label class="tpl-field">{{ t('contracts.tpl.newTitle', 'New title (optional)') }}
            <input v-model="fForm.title" class="tpl-input" />
          </label>
          <p v-if="forkHint" class="tpl-err">{{ forkHint }}</p>
          <div class="tpl-actions">
            <button class="tpl-btn tpl-btn--ghost" @click="showFork = false">{{ t('contracts.tpl.cancel', 'Cancel') }}</button>
            <button class="tpl-btn tpl-btn--primary" data-tour="tpl-fork-submit"
                    :disabled="!SLUG_RE.test(fForm.slug) || busy === '__fork'" @click="submitFork">
              {{ busy === '__fork' ? t('contracts.tpl.forking', 'Forking…') : t('contracts.tpl.createFork', 'Create fork') }}
            </button>
          </div>
        </div>
      </BaseModal>

      <TemplateUse v-if="useTarget" :key="useTarget.id" :template="useTarget" :ccy="frameCcy" :price="pricingLabel(useTarget)"
                   @close="useTarget = null" @minted="onMinted" />
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted } from 'vue'
import { currentOwnCurrency } from '@/composables/useFrameManifest'
import { contractsV2Api, type ContractTemplate } from '@/services/api/contractsV2'
import { useUIStore } from '@/stores/ui'
import { useAuthStore } from '@/stores/auth'
import BaseModal from '@/components/BaseModal.vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import TemplateUse from './TemplateUse.vue'
import { useI18n } from '@/composables/useI18n'
import { contractFormats } from '@/services/contracts/formats'

const emit = defineEmits<{ (e: 'minted', contract: any): void }>()

const { t, tp } = useI18n()
const uiStore = useUIStore()
const items = ref<ContractTemplate[]>([])
const nextCursor = ref<string | null>(null)
const loading = ref(false)
const disabled = ref(false)
const busy = ref<string | null>(null)
const q = ref('')
const pricing = ref('')
const mine = ref(false)
const detail = ref<ContractTemplate | null>(null)
const detailFailed = ref(false)
const useTarget = ref<ContractTemplate | null>(null)
const frameCcy = ref(currentOwnCurrency())

// ── §FEPARITY-R4 authoring ──────────────────────────────────────────────────
// The library had browse/purchase/instantiate but no way to AUTHOR: the empty state
// literally told people to POST to the API. All five authoring routes are agent-JWT +
// require_agent_permission('contract.template.publish').
const authStore = useAuthStore()
const VISIBILITIES = ['private', 'org', 'unlisted', 'public'] as const
// Mirrors the server's pattern exactly so we reject locally instead of eating a 422.
const SLUG_RE = /^[a-z0-9][a-z0-9-]{1,118}$/

const showCreate = ref(false)
const showVersion = ref(false)
const showMeta = ref(false)
const showFork = ref(false)
const publishN = ref<number | null>(null)
const createHint = ref('')
const versionHint = ref('')
const metaHint = ref('')
const forkHint = ref('')

const cForm = reactive({
  slug: '', title: '', summary: '', contract_type: 'work_order',
  visibility: 'private', pricing_model: 'free', price: '', royalty_bps: '',
})
const vForm = reactive({ changelog: '', terms: '' })
const mForm = reactive({ title: '', summary: '', visibility: '', pricing_model: '', price: '', royalty_bps: '' })
const fForm = reactive({ slug: '', title: '' })

/** Ownership decides which authoring actions are OFFERED; the server still decides
 *  whether they are allowed. We never render a control that is guaranteed to 403. */
const ownsDetail = computed(() => {
  const did = authStore.activeAgent?.did
  return !!did && !!detail.value?.owner_agent_did && detail.value.owner_agent_did === did
})

const createValid = computed(() => {
  if (!SLUG_RE.test(cForm.slug) || !cForm.title.trim()) return false
  if (cForm.pricing_model === 'purchase') return Number(cForm.price) > 0
  if (cForm.pricing_model === 'royalty') {
    const b = Number(cForm.royalty_bps)
    return b > 0 && b <= 500
  }
  return true
})

const VISIBILITY_WORDS: Record<string, string> = { private: 'Only you', org: 'Your organization', unlisted: 'Whoever has its link', public: 'Everybody' }
const visibilityWord = (v: string) => t(`contracts.tpl.vis.${v}`, VISIBILITY_WORDS[v] || v)

/** One place that turns an authoring rejection into an honest sentence. A 403 here is
 *  a real answer (the permission is grant-only), not a glitch to paper over. */
function authoringError(e: any, fallback: string): string {
  const status = e?.response?.status
  const detailMsg = e?.response?.data?.detail
  if (status === 403) {
    return typeof detailMsg === 'string' && detailMsg
      ? detailMsg
      : t('contracts.tpl.noRight', 'Your active agent lacks contract.template.publish, a permission that has to be granted.')
  }
  if (status === 409) return typeof detailMsg === 'string' ? detailMsg : t('contracts.tpl.conflict', 'The slug is taken or the version is already published.')
  return String(detailMsg || e?.message || fallback).slice(0, 240)
}

function requireAgent(): boolean {
  if (!authStore.activeAgent?.did) {
    uiStore.showError(t('contracts.tpl.noAgent', 'No active agent'), t('contracts.tpl.noAgentText', 'A template is written by an agent: pick one first.'))
    return false
  }
  return true
}

function openCreate() {
  if (!requireAgent()) return
  createHint.value = ''
  Object.assign(cForm, {
    slug: '', title: '', summary: '', contract_type: 'work_order',
    visibility: 'private', pricing_model: 'free', price: '', royalty_bps: '',
  })
  showCreate.value = true
}

async function submitCreate() {
  if (!createValid.value) return
  createHint.value = ''
  busy.value = '__create'
  try {
    const body: any = {
      slug: cForm.slug.trim(),
      title: cForm.title.trim(),
      contract_type: cForm.contract_type.trim() || 'work_order',
      visibility: cForm.visibility,
      pricing_model: cForm.pricing_model,
    }
    if (cForm.summary.trim()) body.summary = cForm.summary.trim()
    if (cForm.pricing_model === 'purchase') body.price = Number(cForm.price)
    if (cForm.pricing_model === 'royalty') body.royalty_bps = Number(cForm.royalty_bps)
    const res = await contractsV2Api.createTemplate(body)
    uiStore.showSuccess(t('contracts.tpl.created', 'Template created'), tp('contracts.tpl.createdText', '{id}: version 1 is a draft', { id: res.template_id }))
    showCreate.value = false
    await reload()
  } catch (e: any) {
    createHint.value = authoringError(e, t('contracts.tpl.createFailed', 'The template was not created.'))
  } finally {
    busy.value = null
  }
}

function openVersion() {
  versionHint.value = ''
  vForm.changelog = ''
  vForm.terms = ''
  showVersion.value = true
}

async function submitVersion() {
  const tpl = detail.value
  if (!tpl) return
  versionHint.value = ''
  let terms: Record<string, any> | undefined
  if (vForm.terms.trim()) {
    try {
      terms = JSON.parse(vForm.terms)
    } catch {
      versionHint.value = t('contracts.tpl.badJson', 'Terms must be valid JSON.')
      return
    }
  }
  busy.value = '__version'
  try {
    const body: any = {}
    if (vForm.changelog.trim()) body.changelog = vForm.changelog.trim()
    if (terms) body.terms = terms
    const res = await contractsV2Api.createTemplateVersion(tpl.id, body)
    uiStore.showSuccess(t('contracts.tpl.versionMade', 'Draft version created'), tp('contracts.tpl.versionMadeText', 'Version {n}: publish it to freeze it', { n: res.version }))
    showVersion.value = false
    await openDetail(tpl)
  } catch (e: any) {
    versionHint.value = authoringError(e, t('contracts.tpl.versionFailed', 'The version was not created.'))
  } finally {
    busy.value = null
  }
}

function askPublish(n: number) { publishN.value = n }

async function submitPublish() {
  const tpl = detail.value
  if (!tpl || publishN.value === null) return
  const n = publishN.value
  busy.value = '__publish'
  try {
    await contractsV2Api.publishTemplateVersion(tpl.id, n)
    uiStore.showSuccess(t('contracts.tpl.publishedTitle', 'Version published'), tp('contracts.tpl.publishedText', 'Version {n} is frozen for good.', { n }))
    publishN.value = null
    await openDetail(tpl)
    await reload()
  } catch (e: any) {
    uiStore.showError(t('contracts.tpl.publishFailed', 'Not published'), authoringError(e, t('contracts.tpl.publishFailed', 'Not published')))
  } finally {
    busy.value = null
  }
}

function openMeta() {
  const tpl = detail.value
  if (!tpl) return
  metaHint.value = ''
  Object.assign(mForm, {
    title: tpl.title || '',
    summary: tpl.summary || '',
    visibility: tpl.visibility || 'private',
    pricing_model: tpl.pricing_model || 'free',
    price: tpl.price != null ? String(tpl.price) : '',
    royalty_bps: tpl.royalty_bps != null ? String(tpl.royalty_bps) : '',
  })
  showMeta.value = true
}

async function submitMeta() {
  const tpl = detail.value
  if (!tpl) return
  metaHint.value = ''
  if (mForm.pricing_model === 'purchase' && !(Number(mForm.price) > 0)) {
    metaHint.value = t('contracts.tpl.needPrice', 'A price above zero is needed.')
    return
  }
  if (mForm.pricing_model === 'royalty') {
    const b = Number(mForm.royalty_bps)
    if (!(b > 0 && b <= 500)) { metaHint.value = t('contracts.tpl.needRoyalty', 'The share must be between 1 and 500 hundredths of a percent.'); return }
  }
  busy.value = '__meta'
  try {
    const body: any = {
      title: mForm.title.trim(),
      summary: mForm.summary.trim(),
      visibility: mForm.visibility,
      pricing_model: mForm.pricing_model,
    }
    if (mForm.pricing_model === 'purchase') body.price = Number(mForm.price)
    if (mForm.pricing_model === 'royalty') body.royalty_bps = Number(mForm.royalty_bps)
    await contractsV2Api.patchTemplate(tpl.id, body)
    uiStore.showSuccess(t('contracts.tpl.updated', 'Template updated'), t('contracts.tpl.updatedText', 'Saved. The versions are unchanged.'))
    showMeta.value = false
    await openDetail(tpl)
    await reload()
  } catch (e: any) {
    metaHint.value = authoringError(e, t('contracts.tpl.updateFailed', 'Not saved.'))
  } finally {
    busy.value = null
  }
}

function openFork() {
  if (!requireAgent()) return
  forkHint.value = ''
  fForm.slug = ''
  fForm.title = ''
  showFork.value = true
}

async function submitFork() {
  const tpl = detail.value
  if (!tpl || !SLUG_RE.test(fForm.slug)) return
  forkHint.value = ''
  busy.value = '__fork'
  try {
    const body: any = { slug: fForm.slug.trim() }
    if (fForm.title.trim()) body.title = fForm.title.trim()
    const res = await contractsV2Api.forkTemplate(tpl.id, body)
    uiStore.showSuccess(t('contracts.tpl.forked', 'Forked'), tp('contracts.tpl.forkedText', '{id}: private, free, version 1 is a draft', { id: res.template_id }))
    showFork.value = false
    detail.value = null
    await reload()
  } catch (e: any) {
    forkHint.value = authoringError(e, t('contracts.tpl.forkFailed', 'The fork was not created.'))
  } finally {
    busy.value = null
  }
}

function pricingLabel(tpl: ContractTemplate): string {
  if (tpl.pricing_model === 'purchase') return tp('contracts.tpl.priceOnce', '{price} once', { price: contractFormats.sum(String(tpl.price ?? '0'), tpl.price_currency || frameCcy.value) })
  if (tpl.pricing_model === 'royalty') return tp('contracts.tpl.share', '{pct} % of the sum', { pct: tpl.royalty_bps / 100 })
  return t('contracts.tpl.free', 'Free')
}

async function fetchPage(cursor?: string) {
  const res = await contractsV2Api.listTemplates({
    q: q.value || undefined,
    pricing_model: pricing.value || undefined,
    mine: mine.value || undefined,
    limit: 24,
    cursor,
  })
  return res
}

// §FESUITE (V0577): a list read that failed is not "No templates yet… Create the first template"; with nothing on
// screen the list says the read failed (Try again), with rows on screen they stay and the toast says the refresh failed
const listFailed = ref(false)
async function reload() {
  loading.value = true
  listFailed.value = false
  try {
    const res = await fetchPage()
    items.value = res.items
    nextCursor.value = res.next_cursor
    disabled.value = false
  } catch (e: any) {
    if (e?.response?.status === 503) disabled.value = true
    else if (items.value.length) uiStore.showError(t('contracts.list.templates', 'Templates'), t('contracts.tpl.listFailed', 'The templates could not be read.'))
    else listFailed.value = true
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (!nextCursor.value) return
  loading.value = true
  try {
    const res = await fetchPage(nextCursor.value)
    items.value = items.value.concat(res.items)
    nextCursor.value = res.next_cursor
  } finally {
    loading.value = false
  }
}

async function openDetail(t: ContractTemplate) {
  try {
    detail.value = await contractsV2Api.getTemplate(t.id)
    detailFailed.value = false
  } catch {
    // the list row keeps the drawer's title, owner and pricing; its versions were not read
    detail.value = t
    detailFailed.value = true
  }
}
function retryDetail() {
  if (detail.value) return openDetail(detail.value)
}

function onMinted(c: any) {
  frameCcy.value = c.currency || frameCcy.value
  uiStore.showSuccess(t('contracts.tpl.offered', 'Contract offered'), tp('contracts.tpl.offeredText', '{sum}: set aside when it is accepted.', { sum: contractFormats.sum(String(c.total_amount), c.currency) }))
  useTarget.value = null
  emit('minted', c)
  reload()
}

onMounted(reload)
</script>

<style scoped>
.tpl-tab { padding: 0.25rem 0; font-family: 'IBM Plex Sans', system-ui, sans-serif; }
.tpl-toolbar { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; margin-bottom: 1rem; }
.tpl-search { flex: 1 1 220px; min-width: 180px; padding: 0.5rem 0.75rem; border-radius: 8px;
  border: 1px solid var(--border-color, #2a2f45); background: var(--bg-secondary, #12152b); color: inherit; }
.tpl-select { padding: 0.5rem; border-radius: 8px; border: 1px solid var(--border-color, #2a2f45);
  background: var(--bg-secondary, #12152b); color: inherit; }
.tpl-mine { display: flex; gap: 0.35rem; align-items: center; font-size: 0.85rem; opacity: 0.85; }
.tpl-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 0.9rem; }
.tpl-card { border: 1px solid var(--border-color, #2a2f45); border-radius: 12px; padding: 0.9rem;
  background: var(--bg-secondary, rgba(255,255,255,0.02)); display: flex; flex-direction: column; gap: 0.55rem; }
.tpl-card-head { display: flex; justify-content: space-between; gap: 0.5rem; align-items: baseline; }
.tpl-title { font-weight: 600; }
.tpl-badge { font-size: 0.7rem; padding: 0.15rem 0.5rem; border-radius: 999px; white-space: nowrap;
  border: 1px solid currentColor; }
.tpl-badge--free { color: #4ade80; }
.tpl-badge--purchase { color: #fbbf24; }
.tpl-badge--royalty { color: var(--nc-primary, #00d2d2); }
.tpl-summary { font-size: 0.85rem; opacity: 0.8; margin: 0; min-height: 2.2em; }
.tpl-meta { display: flex; flex-wrap: wrap; gap: 0.4rem; }
.tpl-chip { font-size: 0.72rem; display: inline-flex; align-items: center; gap: 0.25rem;
  padding: 0.12rem 0.45rem; border-radius: 999px; background: rgba(255,255,255,0.06); }
.tpl-chip--org { background: rgba(96,165,250,0.15); color: #93c5fd; }
.tpl-chip--verified { background: rgba(74,222,128,0.15); color: #4ade80; }
.tpl-actions { display: flex; gap: 0.5rem; justify-content: flex-end; margin-top: auto; }
.tpl-btn { padding: 0.45rem 0.9rem; border-radius: 8px; font-size: 0.82rem; cursor: pointer;
  border: 1px solid var(--border-color, #2a2f45); background: transparent; color: inherit; }
.tpl-btn--primary { border-color: var(--nc-primary, #00d2d2); color: var(--nc-primary, #00d2d2); }
.tpl-btn:disabled { border-style: dashed; cursor: default; }
/* §FESUITE: the dimming was on the whole block, so it dimmed the empty state's own call to action (4.46 -> 3.2:1) */
.tpl-empty { text-align: center; padding: 2.5rem 1rem; }
.tpl-empty > p { opacity: 0.8; }
.tpl-empty-ico { width: 34px; height: 34px; opacity: 0.6; margin-bottom: 0.5rem; }
.tpl-loading { opacity: 0.7; padding: 1.5rem 0; }
.tpl-more { text-align: center; margin-top: 1rem; }
.tpl-detail { display: flex; flex-direction: column; gap: 0.6rem; }
.tpl-kv { display: flex; justify-content: space-between; gap: 1rem; font-size: 0.85rem; }
.tpl-kv span { opacity: 0.65; }
.tpl-h4 { margin: 0.6rem 0 0.2rem; font-size: 0.9rem; }
.tpl-vtable { width: 100%; font-size: 0.8rem; border-collapse: collapse; }
.tpl-vtable th, .tpl-vtable td { text-align: left; padding: 0.3rem 0.45rem;
  border-bottom: 1px solid var(--border-color, #2a2f45); }
.tpl-hash { font-size: 0.72rem; }
.tpl-hint { font-size: 0.78rem; opacity: 0.7; }
.tpl-field { display: flex; flex-direction: column; gap: 0.3rem; font-size: 0.85rem; }
.tpl-input { padding: 0.5rem 0.7rem; border-radius: 8px; border: 1px solid var(--border-color, #2a2f45);
  background: var(--bg-secondary, #12152b); color: inherit; }

/* §FEPARITY-R4 — authoring */
.tpl-textarea { font-family: 'IBM Plex Mono', monospace; font-size: 0.76rem; resize: vertical; }
.tpl-row { display: flex; gap: 0.75rem; flex-wrap: wrap; }
.tpl-row > .tpl-field { flex: 1 1 12rem; }
.tpl-hint--inline { display: inline-flex; align-items: center; }
.tpl-err { font-size: 0.78rem; color: #ff6b6b; margin: 0.15rem 0 0; }
.tpl-warn {
  font-size: 0.82rem; line-height: 1.5;
  padding: 0.7rem 0.85rem; border-radius: 8px;
  border: 1px solid rgba(255, 176, 32, 0.35);
  background: rgba(255, 176, 32, 0.08);
}
.tpl-author-bar {
  display: flex; gap: 0.5rem; flex-wrap: wrap; align-items: center;
  margin-top: 0.9rem; padding-top: 0.8rem;
  border-top: 1px solid var(--border-color, #2a2f45);
}
.tpl-btn--freeze {
  background: rgba(255, 176, 32, 0.14);
  border-color: rgba(255, 176, 32, 0.5);
  color: #ffb020;
}
.tpl-btn--freeze:hover:not(:disabled) { background: rgba(255, 176, 32, 0.24); }
@media (max-width: 480px) { .tpl-grid { grid-template-columns: 1fr; } .tpl-row { flex-direction: column; } }
</style>
