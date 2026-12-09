<template>
  <!-- V0677 77-KC: the one view of a registry card on every surface (DESIGN_2026-11-25_REGISTRY_CARD.md, Console). Every leaf
       of the card is shown once, in its section or under "Other fields"; the versions are the card's own. -->
  <div class="rcv" data-testid="registry-card-view">
    <p v-if="!hasCard" class="rcv-empty" data-testid="rcv-empty">{{ t('registryCardView.empty', 'No card to show.') }}</p>
    <template v-else>
      <details v-for="s in view.sections" :key="s.key" class="rcv-sec" :open="s.open" :data-testid="`rcv-section-${s.key}`">
        <summary class="rcv-sum">{{ s.title }} <span class="rcv-count">{{ s.fields.length }}</span></summary>
        <dl class="rcv-dl">
          <div v-if="s.key === 'identity'" class="rcv-row" data-testid="rcv-signature" :data-state="sigState">
            <dt>{{ t('registryCardView.signature', 'Signature') }}</dt>
            <dd :class="`rcv-sig rcv-sig--${sigState}`">{{ sigText }}</dd>
          </div>
          <div v-for="f in s.fields" :key="f.path" class="rcv-row" data-testid="rcv-field" :data-path="f.path" :data-origin="f.origin"
               :data-covers="f.covers ? f.covers.join(' ') : undefined">
            <dt :title="pathTitle(f.path)">
              <span class="rcv-origin" :class="`rcv-origin--${f.origin}`" role="img" :title="originText(f.origin)" :aria-label="originText(f.origin)"></span>
              {{ f.label }}
            </dt>
            <dd :class="`rcv-v rcv-v--${f.kind}`" :title="f.full || undefined">
              <a v-if="f.kind === 'link' && safeExternalUrl(f.value)" :href="safeExternalUrl(f.value)" target="_blank" rel="noopener noreferrer">{{ f.value }}</a>
              <template v-else>{{ f.value }}</template>
            </dd>
          </div>
        </dl>
      </details>
      <details v-if="view.other.length" class="rcv-sec" data-testid="rcv-other">
        <summary class="rcv-sum">{{ t('registryCardView.other', 'Other fields') }} <span class="rcv-count">{{ view.other.length }}</span></summary>
        <dl class="rcv-dl">
          <div v-for="f in view.other" :key="f.path" class="rcv-row" data-testid="rcv-field" :data-path="f.path" :data-origin="f.origin">
            <dt class="rcv-mono" translate="no" :title="pathTitle(f.path)">{{ f.path }}</dt>
            <dd :class="`rcv-v rcv-v--${f.kind}`" :title="f.full || undefined">{{ f.value }}</dd>
          </div>
        </dl>
      </details>
      <details v-if="showRaw" class="rcv-sec rcv-raw" data-testid="rcv-raw" @toggle="rawOpen = ($event.target as HTMLDetailsElement).open">
        <summary class="rcv-sum">{{ t('registryCardView.raw', 'The card as published') }}</summary>
        <button type="button" class="rcv-copy" data-testid="rcv-copy" @click="copyRaw">
          {{ copied ? t('registryCardView.copied', 'Copied') : t('registryCardView.copy', 'Copy') }}
        </button>
        <!-- drawn only when opened: the raw text carries what the sections show as a count (a certificate this page cannot read) -->
        <pre v-if="rawOpen" class="rcv-pre" data-testid="rcv-raw-text">{{ raw }}</pre>
      </details>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { safeExternalUrl } from '@/utils/safeUrl'
import { cardSections, type FieldOrigin } from '@/services/registryCard/sections'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { regulatedActWords } from '@/services/permissionLabel'

const props = withDefaults(defineProps<{
  card: Record<string, unknown> | null | undefined
  /** whether the card's signature verified where it was read (the envelope's card_signature_verified); null = unknown */
  signatureVerified?: boolean | null
  showRaw?: boolean
}>(), { signatureVerified: null, showRaw: true })

const { t, tp } = useI18n()
const { actLabel } = useRegulatedAct()
// V0678: a field's path is named as the card's field; alone (title="operator.bio") it read as an untranslated key
const pathTitle = (path: string) => tp('registryCardView.fieldPath', 'Card field: {path}', { path })

const hasCard = computed(() => !!props.card && typeof props.card === 'object' && Object.keys(props.card).length > 0)
const view = computed(() => cardSections(props.card, (k, fb) => t(k, fb), {
  yes: t('registryCardView.yes', 'Yes'),
  no: t('registryCardView.no', 'No'),
  empty: '—',
  date: (iso: string) => { try { return new Date(iso).toLocaleString(appLocale()) } catch { return iso } },
  // V0680 80-MP: a regulated act reads in the label map's words, its API id on hover
  act: (id: string) => (regulatedActWords(id) ? actLabel(id) : null),
  // V0681 80-RF: a declared act's sentences carry values (its mode, the authority the operator names): resolved and filled in one pass
  tp: (key: string, fallback: string, params: Record<string, string>) => tp(key, fallback, params),
}))

const sigState = computed(() => props.signatureVerified === true ? 'verified' : props.signatureVerified === false ? 'unverified' : 'unknown')
const sigText = computed(() => {
  const alg = String(((props.card as any)?.signature || {}).alg || '')
  if (props.signatureVerified === true) return alg ? tp('registryCardView.sigVerifiedAlg', 'Verified ({alg})', { alg }) : t('registryCardView.sigVerified', 'Verified')
  if (props.signatureVerified === false) return t('registryCardView.sigUnverified', 'Not verified')
  return t('registryCardView.sigUnknown', 'Not checked here')
})

function originText(o: FieldOrigin): string {
  if (o === 'operator') return t('registryCardView.origin.operator', 'Set by the operator')
  if (o === 'signature') return t('registryCardView.origin.signature', 'Part of the signature')
  return t('registryCardView.origin.derived', 'Derived by the registry')
}

const raw = computed(() => JSON.stringify(props.card ?? {}, null, 2))
const copied = ref(false)
const rawOpen = ref(false)
async function copyRaw() {
  try {
    await navigator.clipboard.writeText(raw.value)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1200)
  } catch { /* the clipboard is not available here; the text stays selectable */ }
}
</script>

<style scoped>
.rcv { display: flex; flex-direction: column; gap: 8px; }
.rcv-empty { color: var(--nc-text-muted, #8a93a6); font-size: 13px; }
.rcv-sec { border: 1px solid var(--nc-border, rgba(255,255,255,0.08)); border-radius: 6px; padding: 4px 10px; }
.rcv-sum { cursor: pointer; font-size: 12px; letter-spacing: 0.04em; text-transform: uppercase; color: var(--nc-text-secondary, #b8c0d0); padding: 6px 0; }
.rcv-count { color: var(--nc-text-muted, #8a93a6); font-size: 11px; margin-left: 4px; }
.rcv-dl { margin: 0 0 6px; display: grid; gap: 2px; }
.rcv-row { display: grid; grid-template-columns: minmax(140px, 34%) 1fr; gap: 10px; font-size: 13px; padding: 2px 0; }
.rcv-row dt { color: var(--nc-text-muted, #8a93a6); display: flex; align-items: center; gap: 6px; min-width: 0; }
.rcv-row dd { margin: 0; color: var(--nc-text-primary, #e6ebf5); overflow-wrap: anywhere; min-width: 0; }
.rcv-v--mono, .rcv-mono { font-family: var(--nc-font-mono, ui-monospace, monospace); font-size: 12px; }
.rcv-v--empty { color: var(--nc-text-muted, #8a93a6); }
.rcv-v a { color: var(--nc-primary, #00d2d2); text-decoration: underline; }
.rcv-origin { width: 6px; height: 6px; border-radius: 50%; flex: 0 0 6px; background: var(--nc-text-muted, #8a93a6); }
.rcv-origin--operator { background: var(--nc-warning, #f59e0b); }
.rcv-origin--signature { background: var(--nc-primary, #00d2d2); }
.rcv-sig { font-weight: 600; }
.rcv-sig--verified { color: var(--nc-success, #00e676); }
.rcv-sig--unverified { color: var(--nc-warning, #f59e0b); }
.rcv-sig--unknown { color: var(--nc-text-muted, #8a93a6); }
.rcv-copy { font-size: 12px; padding: 2px 8px; margin: 4px 0; border: 1px solid var(--nc-border, rgba(255,255,255,0.15)); border-radius: 4px; background: transparent; color: inherit; cursor: pointer; }
.rcv-pre { max-height: 320px; overflow: auto; font-size: 11px; font-family: var(--nc-font-mono, ui-monospace, monospace); white-space: pre; margin: 0 0 6px; }
</style>
