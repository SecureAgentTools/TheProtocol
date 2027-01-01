<template>
  <!-- V0657 (b), item 6: the list of organizations. This registry's listed ones first (its own public list), then the
       ones the federated index read from every other registry, each with its home. Only listed organizations are on
       either list: an organization is named in public only when it says so. -->
  <section class="odir" data-testid="org-directory">
    <h2 class="odir__title">{{ t('orgDirectory.title', 'Organizations') }}</h2>

    <h3 class="odir__sub">{{ tp('orgDirectory.here', 'On this registry{home}', { home: localHome?.name ? ` (${localHome.name})` : '' }) }}</h3>
    <p v-if="localState === 'loading'" class="odir__muted">{{ t('orgDirectory.loading', 'Reading the list…') }}</p>
    <p v-else-if="localState === 'failed'" class="odir__muted" data-testid="org-directory-local-failed">{{ t('orgDirectory.failed', 'The list could not be read just now.') }}</p>
    <p v-else-if="!local.length" class="odir__muted" data-testid="org-directory-local-empty">{{ t('orgDirectory.noneHere', 'No organization of this registry is listed. An organization lists itself in its settings.') }}</p>
    <ul v-else class="odir__grid">
      <li v-for="o in local" :key="'l:' + o.id" class="odir__card" data-testid="org-directory-local" :data-slug="o.slug"
          :class="{ 'odir__card--on': highlight && o.slug === highlight }">
        <OrgCardBody :firm="firmFromListed(o, localHome)" />
      </li>
    </ul>

    <h3 class="odir__sub">{{ t('orgDirectory.federation', 'Across the federation') }}</h3>
    <p v-if="fedState === 'off'" class="odir__muted" data-testid="org-directory-fed-off">{{ t('orgDirectory.noIndex', 'This registry reads no federated index, so only its own organizations are listed here.') }}</p>
    <p v-else-if="fedState === 'loading'" class="odir__muted">{{ t('orgDirectory.loading', 'Reading the list…') }}</p>
    <p v-else-if="fedState === 'unsupported'" class="odir__muted" data-testid="org-directory-fed-unsupported">{{ t('orgDirectory.indexOld', 'The federated index does not list organizations yet.') }}</p>
    <p v-else-if="fedState === 'failed'" class="odir__muted" data-testid="org-directory-fed-failed">{{ t('orgDirectory.indexFailed', 'The federated index could not be read just now.') }}</p>
    <p v-else-if="!federation.length" class="odir__muted" data-testid="org-directory-fed-empty">{{ t('orgDirectory.noneElsewhere', 'No other registry lists an organization yet.') }}</p>
    <ul v-else class="odir__grid">
      <li v-for="o in federation" :key="'f:' + o.source + ':' + o.id" class="odir__card" data-testid="org-directory-fed"
          :data-slug="o.slug || ''">
        <OrgCardBody :firm="firmFromDirectory(o)" />
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { computed, defineComponent, h, onMounted, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { organizationService, type ListedOrganization } from '@/services/api/organizationService'
import { directoryService, type DirectoryOrganization } from '@/services/api/directory'
import { byAgentsNotStated, countLine, firmFromDirectory, firmFromListed, settledBlock, type FirmCard } from '@/services/firmCard'
import OrgLookMark from '@/components/organizations/OrgLookMark.vue'
import OrgLookTexts from '@/components/organizations/OrgLookTexts.vue'

defineProps<{ highlight?: string | null }>()
const { t, tp } = useI18n()
const { loaded, directoryUrl } = useRegistryConfig()

const local = ref<ListedOrganization[]>([])
const localHome = ref<{ name?: string | null; origin?: string | null; console?: string | null } | null>(null)
const localState = ref<'loading' | 'ready' | 'failed'>('loading')
const allFed = ref<DirectoryOrganization[]>([])
const fedState = ref<'loading' | 'ready' | 'failed' | 'unsupported' | 'off'>('loading')

/** the federation's organizations, without this registry's own (they are listed above) */
const federation = computed(() => allFed.value.filter((o) => {
  const mine = localHome.value
  if (!mine) return true
  if (mine.origin && o.home?.origin && o.home.origin === mine.origin) return false
  return !(mine.name && (o.home?.name === mine.name || o.source === mine.name))
}))

/** V0670 70-V5: this card reads the SAME model as Discovery's Firms strip (services/firmCard.ts): a firm of this registry from its listed answer, a firm of
 *  another from the federated index, each with its home, logo, website and the one compact block of settled work (delivered and commissioned said once). */
function homeLine(f: FirmCard): string {
  const head = f.remote ? tp('firmsLane.home', 'On {home}', { home: f.homeName || t('firmsLane.homeUnknown', 'another registry') }) : ''
  return [head, countLine(f, t, tp)].filter(Boolean).join(' · ')
}

const MEMBER_TIP = () => t('orgDirectory.memberTip', 'Guild work its agents did or posted as themselves, not as the firm. Counted by the organization each belonged to when the order was awarded, shown apart from the firm\'s own count.')

const OrgCardBody = defineComponent({
  props: { firm: { type: Object, required: true } },
  setup(p) {
    return () => {
      const f = p.firm as FirmCard
      const blk = settledBlock(f)
      const row = (label: string, a: string, b: string, id?: string, title?: string) =>
        h('div', { class: 'odir__srow', ...(id ? { 'data-testid': id } : {}), ...(title ? { title } : {}) }, [h('span', { class: 'odir__slabel' }, label), h('span', null, a), h('span', null, b)])
      // V0691 91-OL: the organization's own look (drawn as text, its colour only the line beside the logo); an entry without one looks as before
      const look = f.look
      return h('div', { class: 'odir__body' }, [
        h(OrgLookMark, { class: 'odir__logo', logo: f.logo, color: look?.accentColor || null }),
        h('div', { class: 'odir__text' }, [
          f.pageUrl ? h('a', { class: 'odir__name', href: f.pageUrl, target: '_blank', rel: 'noopener noreferrer' }, f.name)
            : h('span', { class: 'odir__name' }, f.name),
          look?.tagline ? h('span', { class: 'odir__tagline', 'data-testid': 'org-directory-tagline' }, look.tagline) : null,
          f.description ? h('span', { class: 'odir__desc' }, f.description) : null,
          h('span', { class: 'odir__meta', 'data-testid': 'org-directory-home' }, homeLine(f)),
          look?.about || look?.workWithUs ? h(OrgLookTexts, { about: look.about, workWithUs: look.workWithUs }) : null,
          (blk.asFirm || blk.byAgents)
            ? h('div', { class: 'odir__settled', 'data-testid': 'org-directory-settled' }, [
              h('div', { class: 'odir__srow odir__shead' }, [h('span', { class: 'odir__slabel' }, t('firmsLane.settled', 'Settled work')),
                h('span', null, t('firmsLane.delivered', 'delivered')), h('span', null, t('firmsLane.commissionedCol', 'commissioned'))]),
              blk.asFirm ? row(t('firmsLane.asFirm', 'As the firm'), String(blk.asFirm.delivered), blk.asFirm.commissioned === null ? '–' : String(blk.asFirm.commissioned)) : null,
              blk.byAgents ? row(t('firmsLane.memberLabel', 'By its agents'), String(blk.byAgents.delivered), String(blk.byAgents.commissioned), 'org-directory-member-work', MEMBER_TIP()) : null,
              // V0674 74-X5: a remote firm whose home states nothing of its agents' work: "not stated", which is not "none"
              byAgentsNotStated(f) ? row(t('firmsLane.memberLabel', 'By its agents'), t('firmsLane.notStated', 'not stated'), '', 'org-directory-member-unstated',
                t('firmsLane.notStatedTip', 'This firm\'s home registry does not state the work its agents did (an older registry, or a read that failed). That is not the same as none.')) : null,
            ]) : null,
          f.website ? h('a', { class: 'odir__site', href: f.website, target: '_blank', rel: 'noopener noreferrer nofollow' }, f.website) : null,
        ]),
      ])
    }
  },
})

async function loadLocal() {
  localState.value = 'loading'
  try {
    const out = await organizationService.listListedOrganizations()
    local.value = out.organizations || []
    localHome.value = out.home || null
    localState.value = 'ready'
  } catch {
    localState.value = 'failed'
  }
}

async function loadFederation() {
  if (!loaded.value) return
  if (!directoryUrl.value) { fedState.value = 'off'; return }
  fedState.value = 'loading'
  try {
    const out = await directoryService.organizations(directoryUrl.value, 200)
    allFed.value = out.edges
    fedState.value = out.supported ? 'ready' : 'unsupported'
  } catch {
    fedState.value = 'failed'
  }
}

watch(loaded, (v) => { if (v) loadFederation() })
onMounted(() => { loadLocal(); loadFederation() })
defineExpose({ loadLocal, loadFederation })
</script>

<style scoped>
.odir { margin: 0 0 28px; }
.odir__title { font-size: 1.1rem; font-weight: 400; letter-spacing: .04em; margin: 0 0 6px; }
.odir__sub { font-size: .8rem; text-transform: uppercase; letter-spacing: .06em; opacity: .65; margin: 16px 0 8px; }
.odir__muted { font-size: .82rem; opacity: .65; margin: 0; }
.odir__grid { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px;
  /* a card is at least as wide as its row of figures needs: a narrower one let the row run past it */
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 316px), 1fr)); }
.odir__card { border: 1px solid var(--border-color, rgba(128,128,128,.25)); border-radius: 10px; padding: 12px; }
.odir__card--on { border-color: var(--nc-primary, #4fd8c4); }
:deep(.odir__body) { display: flex; gap: 10px; min-width: 0; }
:deep(.odir__settled) { display: grid; gap: 3px; margin-top: 6px; container-type: inline-size; }
:deep(.odir__srow) { display: grid; grid-template-columns: minmax(84px, 1.3fr) 1fr 1fr; gap: 8px; font-size: .72rem; }
:deep(.odir__shead) { opacity: .75; font-size: .62rem; text-transform: uppercase; letter-spacing: .06em; }
:deep(.odir__snone) { grid-column: 2 / -1; }
/* a phone too narrow for three columns: the name of a row stands above its two figures */
@container (max-width: 230px) {
  :deep(.odir__srow) { grid-template-columns: 1fr 1fr; }
  :deep(.odir__slabel) { grid-column: 1 / -1; }
}
:deep(.odir__logo) { flex: 0 0 auto; }
:deep(.odir__tagline) { font-size: .8rem; color: #e2e8f0; overflow-wrap: anywhere; }
:deep(.odir__text) { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
:deep(.odir__name) { font-weight: 600; color: inherit; overflow-wrap: anywhere; }
:deep(.odir__desc) { font-size: .78rem; opacity: .75; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
:deep(.odir__meta) { font-size: .72rem; opacity: .6; }
/* V0658 (v): a declared colour (an opacity over the inherited one is the class the proof's contrast gate fails) */
:deep(.odir__members) { font-size: .72rem; color: rgba(148, 163, 184, 0.85); }
:deep(.odir__site) { font-size: .72rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
