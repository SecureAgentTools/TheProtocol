<script setup lang="ts">
// ─────────────────────────────────────────────────────────────────────────────
// §FIRMHIRE (H3.2) — FIRMS in Discovery, proof-ranked.
//
// Renders /organizations/discover/firms: firms ranked by settled guild work
// (worker + client halves), stars from real verify events, honest zeros as
// zeros (§DISCREFINE law — a card face never hides its numbers). Two doors:
//   • Engage — opens the firm's INTAKE AGENT in the ordinary agent modal
//     (emits to the parent; ONE engage brain, never a re-derivation). Shut
//     with the server's own reason when no valid intake is set.
//   • Post a bounty — routes to the guild post form prefilled with the
//     for-org tag (the board's own form; the door FILLS, the human fires).
//     V0658 (v): the form the landing decision names (firmBountyDoor): the Guild
//     board on a desktop, Pocket's post sheet on a phone, the firm reserved on both.
// V0658 (v) also: each firm shows its hosted logo (services/orgMark.ts), and its
// member agents' own settled work as a line of its own beside the firm's count.
// ─────────────────────────────────────────────────────────────────────────────
import { nextTick, reactive, ref, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { apiClient } from '@/services/api/client'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { AGENTS_NONE_WHY, agentsNoneText, agentsWorkIsNone } from '@/services/firmCounts'
import { firmBountyDoor } from './firmBountyDoor'
// V0670 70-V5: the federation's firms beside this registry's own, drawn by the one rule the directory beside the open books reads too
import { loadFederatedFirms } from '@/services/federatedFirms'
import { byAgentsNotStated, countLine, firmFromLocal, foldFirms, firmDoors, settledBlock, type FirmCard } from '@/services/firmCard'

const { t, tp } = useI18n()
const router = useRouter()
const route = useRoute()
const emit = defineEmits<{ (e: 'engage', did: string): void }>()
// V0685 85-LC2: quiet (the landing's preview) draws nothing while the firms are read, never a row of empty cards
// and max (the landing's preview: one row, the ranking's top) caps what it draws; a firm a voice ask matched is drawn too
const props = withDefaults(defineProps<{ quiet?: boolean; max?: number }>(), { quiet: false, max: 0 })

const loading = ref(true)
const localFirms = ref<FirmCard[]>([])
const remoteFirms = ref<FirmCard[]>([])
// the federation's part: 'off' = this registry reads no index; 'failed' = it could not be read (the local list stays and SAYS so: unknown is not none)
const fedState = ref<'loading' | 'ready' | 'off' | 'unsupported' | 'failed'>('loading')
const mine = ref<{ name?: string | null; origin?: string | null } | null>(null)
const firms = computed<FirmCard[]>(() => foldFirms(localFirms.value, remoteFirms.value, mine.value).cards)

const firmSpotlight = ref('')      // slug of the voice-matched card
const shown = computed<FirmCard[]>(() => {
  if (!(props.max > 0)) return firms.value
  const top = firms.value.slice(0, props.max)
  const spot = firmSpotlight.value ? firms.value.find((f) => f.slug === firmSpotlight.value) : undefined
  return spot && !top.includes(spot) ? [...top, spot] : top
})
const firmMiss = ref('')           // the honest no-match note
// §FESUITE (V0577): the firms read got no answer. It emptied the list and the lane vanished (it renders only with firms),
// which reads as "no firms on this registry"; a voice ask then went nowhere. The lane now says the read failed, and a
// voice ask is matched only against a list that answered (it stays in the address for Try again).
const firmsFailed = ref(false)

async function load() {
  loading.value = true
  firmsFailed.value = false
  try {
    const { data } = await apiClient.get('/organizations/discover/firms', { params: { limit: 12 } })
    localFirms.value = (data?.firms || []).map((f: any) => firmFromLocal(f, mine.value))
  } catch { localFirms.value = []; firmsFailed.value = true }
  finally { loading.value = false }
  if (firmsFailed.value) return
  await loadFederation()
  // §VOICEHIRE — "hire the firm <name>": spotlight the match, say a miss out
  // loud (never a silent lane pretending the ask landed), scrub the param.
  const asked = String(route.query.firm || '').trim().toLowerCase()
  if (asked) {
    const hit = firms.value.find(f =>
      String(f.name || '').toLowerCase().includes(asked) || String(f.slug || '').toLowerCase().includes(asked))
    if (hit) {
      firmSpotlight.value = hit.slug || ''
      await nextTick()
      document.querySelector(`[data-testid="fl-firm-${hit.slug}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    } else {
      firmMiss.value = asked
    }
    router.replace({ query: { ...route.query, firm: undefined } }).catch(() => {})
  }
}

/** The federation's listed firms, read from the index this registry's config names. A registry with no index, an index that predates the question, and a read
 *  that failed are three different sentences (the list of this registry's own firms is shown in all three). */
async function loadFederation() {
  fedState.value = 'loading'
  remoteFirms.value = []
  const out = await loadFederatedFirms()
  mine.value = out.mine
  localFirms.value = localFirms.value.map((c) => ({ ...c, homeOrigin: out.mine?.origin || c.homeOrigin }))
  remoteFirms.value = out.firms
  fedState.value = out.state === 'ready' ? 'ready' : out.state
}

/** the link to a remote firm's page at its home (the type of the door narrows here; a template cannot) */
function homeUrl(f: FirmCard): string | null {
  const d = firmDoors(f).bounty
  return d.kind === 'remote' ? d.url : null
}

function postBounty(f: FirmCard) {
  router.push(firmBountyDoor({ org_id: f.id, name: f.name }))
}

// V0658 (v), item 1: the logo this registry hosts for the organization (the list is this registry's own, so its address
// is a path here); anything else, or an image that does not load, keeps the placeholder mark.
const brokenLogo = reactive<Record<string, boolean>>({})
function logoOf(f: FirmCard): string | null {
  return brokenLogo[f.key] ? null : f.logo
}

onMounted(load)
</script>

<template>
  <section v-if="(loading && !props.quiet) || firms.length || firmsFailed" class="fl-root" data-testid="firms-lane">
    <div class="fl-head">
      <h2 class="fl-title">
        <Icon name="mdi:office-building" class="fl-title-ic" />
        <span>{{ t('firmsLane.title', 'Firms') }}</span>
      </h2>
      <span class="fl-sub">{{ t('firmsLane.sub', 'Organizations ranked by settled, registry-attested work') }}</span>
    </div>

    <div v-if="loading" class="fl-grid">
      <div v-for="n in 3" :key="n" class="fl-card fl-card--skel"></div>
    </div>
    <ReadFailedNotice v-else-if="firmsFailed" :retry="load" data-testid="fl-failed"
      :text="t('firmsLane.readFailed', 'The firms on this registry could not be read just now.')" />
    <div v-else class="fl-grid">
      <p v-if="firmMiss" class="fl-miss" data-testid="fl-firm-miss">
        {{ t('firmsLane.voiceMiss', 'No firm here matched') }} “{{ firmMiss }}”</p>
      <div v-for="f in shown" :key="f.key" class="fl-card"
           :class="{ 'fl-spot': firmSpotlight === f.slug, 'fl-card--remote': f.remote }" :data-testid="'fl-firm-' + (f.slug || f.id)"
           :data-remote="f.remote ? '1' : '0'">
        <div class="fl-card-top">
          <span class="fl-logo" :data-testid="'fl-logo-' + (f.slug || f.id)" aria-hidden="true">
            <img v-if="logoOf(f)" :src="logoOf(f) || undefined" alt="" loading="lazy" referrerpolicy="no-referrer"
                 @error="brokenLogo[f.key] = true" />
            <span v-else class="fl-logo-mark">◈</span>
          </span>
          <span class="fl-name">{{ f.name }}</span>
          <span v-if="f.openBooks" class="fl-open"
                :title="f.remote ? tp('firmsLane.openTipRemote', '{home} states that this firm publishes its work records on a public feed: open its page there to read them.', { home: f.homeName || t('firmsLane.homeUnknown', 'another registry') })
                  : t('firmsLane.openTip', 'This firm publishes its work records on a public feed')">
            {{ t('firmsLane.open', 'open books') }}
          </span>
        </div>
        <p v-if="f.remote" class="fl-home" :data-testid="'fl-home-' + (f.slug || f.id)">
          {{ tp('firmsLane.home', 'On {home}', { home: f.homeName || t('firmsLane.homeUnknown', 'another registry') }) }}
          <template v-if="countLine(f, t, tp)"> · {{ countLine(f, t, tp) }}</template>
        </p>
        <p v-if="f.description" class="fl-desc">{{ f.description }}</p>
        <a v-if="f.website" class="fl-site" :href="f.website" target="_blank" rel="noopener noreferrer nofollow">{{ f.website }}</a>
        <!-- V0670 70-V5: ONE compact block of settled work. "delivered" and "commissioned" are said once, as the columns; the rows are the firm's own work
             and, apart, its agents' (never added into the firm's). A part the registry did not say has no row (unknown is not zero), and a "none yet" says why.
             V0674 74-X5: a firm of ANOTHER registry whose home states nothing of its agents' work has a row that says "not stated", which is not "none". -->
        <div class="fl-settled" data-testid="fl-proof">
          <div class="fl-srow fl-shead">
            <span class="fl-label">{{ t('firmsLane.settled', 'Settled work') }}</span>
            <span class="fl-label">{{ t('firmsLane.delivered', 'delivered') }}</span>
            <span class="fl-label">{{ t('firmsLane.commissionedCol', 'commissioned') }}</span>
            <span class="fl-label">{{ t('firmsLane.rating', 'rating') }}</span>
          </div>
          <div v-if="settledBlock(f).asFirm" class="fl-srow" data-testid="fl-asfirm">
            <span class="fl-label">{{ t('firmsLane.asFirm', 'As the firm') }}</span>
            <span class="fl-stat"><strong>{{ settledBlock(f).asFirm!.delivered }}</strong></span>
            <span class="fl-stat" :title="settledBlock(f).asFirm!.commissioned === null ? t('firmsLane.notInIndex', 'The federated index does not carry this count') : undefined">
              <strong v-if="settledBlock(f).asFirm!.commissioned !== null">{{ settledBlock(f).asFirm!.commissioned }}</strong><span v-else>–</span>
            </span>
            <span v-if="f.stars" class="fl-stat fl-stars" data-testid="fl-rating"><strong>{{ f.stars.avg }}</strong>★ ({{ f.stars.n }})</span>
            <span v-else class="fl-stat fl-stat--zero fl-stars" data-testid="fl-rating">{{ f.remote ? '–' : t('firmsLane.noStars', 'no ratings yet') }}</span>
          </div>
          <div v-if="f.byAgents" class="fl-srow fl-members" data-testid="fl-members"
               :title="(t('firmsLane.memberTip', 'Guild work the firm\'s agents did or posted as themselves, not as the firm. Counted by the organization each belonged to when the order was awarded, shown apart.')) + (f.remote ? ' ' + t('firmsLane.memberTipHome', 'Stated by the firm\'s home registry; this registry does not count it.') : '')">
            <span class="fl-label">{{ t('firmsLane.memberLabel', 'By its agents') }}</span>
            <template v-if="!agentsWorkIsNone(f.byAgents)">
              <span class="fl-stat"><strong>{{ f.byAgents.jobs }}</strong></span>
              <span class="fl-stat"><strong>{{ f.byAgents.commissioned }}</strong></span>
            </template>
            <!-- 86-FW: no work for others in the headline, but the agents' work sits in the split (in-house, not stated): it is said, with its group, never "none yet" -->
            <span v-else-if="agentsNoneText(f.byAgents, tp)" class="fl-stat fl-none" data-testid="fl-members-split">{{ agentsNoneText(f.byAgents, tp) }}</span>
            <span v-else class="fl-stat fl-stat--zero fl-none" data-testid="fl-members-none">{{ t('firmsLane.agentsNone', 'none yet') }} · {{ t('firmsLane.agentsWhy', AGENTS_NONE_WHY) }}</span>
          </div>
          <div v-else-if="byAgentsNotStated(f)" class="fl-srow fl-members fl-members--unstated" data-testid="fl-members-unstated"
               :title="t('firmsLane.notStatedTip', 'This firm\'s home registry does not state the work its agents did (an older registry, or a read that failed). That is not the same as none.')">
            <span class="fl-label">{{ t('firmsLane.memberLabel', 'By its agents') }}</span>
            <span class="fl-stat fl-stat--zero fl-none">{{ t('firmsLane.notStated', 'not stated') }}</span>
          </div>
        </div>
        <div class="fl-doors">
          <button v-if="firmDoors(f).engage" class="fl-btn fl-btn--primary" :title="t('firmsLane.engageTip', 'Open the firm\'s intake agent')"
                  :data-testid="'fl-engage-' + (f.slug || f.id)" @click="emit('engage', firmDoors(f).engage!.did)">{{ t('firmsLane.engage', 'Engage') }}</button>
          <button v-if="firmDoors(f).bounty.kind === 'local'" class="fl-btn" :data-testid="'fl-bounty-' + (f.slug || f.id)" @click="postBounty(f)">
            {{ t('firmsLane.bounty', 'Post a bounty to this firm') }}
          </button>
          <a v-else-if="homeUrl(f)" class="fl-btn fl-link" :href="homeUrl(f)!" target="_blank" rel="noopener noreferrer"
             :data-testid="'fl-home-link-' + (f.slug || f.id)">{{ tp('firmsLane.openAtHome', 'Open it on {home}', { home: f.homeName || '' }) }}</a>
        </div>
        <p v-if="f.remote" class="fl-shut" :data-testid="'fl-remote-why-' + (f.slug || f.id)">
          {{ tp('firmsLane.remoteWhy', 'This firm lives on {home}: its orders are posted and its work engaged there.', { home: f.homeName || t('firmsLane.homeUnknown', 'another registry') }) }}
        </p>
      </div>
      <p v-if="fedState === 'failed'" class="fl-fed" data-testid="fl-fed-failed">{{ t('firmsLane.fedFailed', 'The federation\'s firms could not be read just now: only this registry\'s are shown.') }}</p>
    </div>
  </section>
</template>

<style scoped>
.fl-root { margin-bottom: 22px; }
.fl-head { display: flex; align-items: baseline; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.fl-title {
  display: flex; align-items: center; gap: 8px; margin: 0;
  font-size: 1.05rem; font-weight: 600; color: rgba(226, 232, 240, 0.9);
}
.fl-title-ic { font-size: 1.05rem; color: rgba(var(--nc-primary-rgb), 0.7); }
/* §FESUITE (V0626 proof): this lane's small text must hold 4.5:1 (WCAG AA) on the page's dark backgrounds. The old
   slate alphas 0.35-0.6 measured 1.9-3.4; 0.8 measures 4.9 and 0.85 5.4 on the lightest (#0f121b plus the card). */
.fl-sub { font-size: 0.72rem; color: rgba(148, 163, 184, 0.8); }

.fl-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; }
.fl-card {
  padding: 14px 16px; border-radius: 10px;
  background: rgba(255, 255, 255, 0.02); border: 1px solid rgba(var(--nc-primary-rgb), 0.14);
}
.fl-card--skel { min-height: 130px; opacity: 0.35; animation: fl-pulse 1.2s ease-in-out infinite; }
@keyframes fl-pulse { 50% { opacity: 0.15; } }
.fl-card-top { display: flex; align-items: center; gap: 10px; }
/* V0658 (v): the organization's hosted logo, the size #/firms gives it; the placeholder keeps its place */
.fl-logo {
  flex: 0 0 32px; width: 32px; height: 32px; border-radius: 8px; overflow: hidden;
  display: inline-flex; align-items: center; justify-content: center; background: rgba(255, 255, 255, 0.05);
}
.fl-logo img { width: 100%; height: 100%; object-fit: cover; }
.fl-logo-mark { font-size: 0.9rem; color: rgba(148, 163, 184, 0.85); }
.fl-name { flex: 1 1 auto; min-width: 0; font-size: 0.92rem; font-weight: 600; color: rgba(226, 232, 240, 0.9); }
.fl-open {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.56rem; font-weight: 700;
  letter-spacing: 0.08em; text-transform: uppercase; white-space: nowrap;
  color: rgba(52, 211, 153, 0.85); padding: 2px 7px; border-radius: 999px;
  background: rgba(52, 211, 153, 0.08); border: 1px solid rgba(52, 211, 153, 0.25);
}
.fl-desc {
  font-size: 0.76rem; line-height: 1.5; color: rgba(148, 163, 184, 0.85);
  margin: 6px 0 0; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.fl-proof { display: flex; align-items: center; gap: 14px; margin-top: 10px; flex-wrap: wrap; }
.fl-stat { font-size: 0.72rem; color: rgba(148, 163, 184, 0.85); }
.fl-stat strong { color: rgba(var(--nc-primary-rgb), 0.9); font-family: 'IBM Plex Mono', monospace; }
.fl-stat--zero { color: rgba(148, 163, 184, 0.8); }
/* V0658 (v): the two lines' labels (as the firm / its agents on their own), the stat colour's contrast */
.fl-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; font-weight: 600; letter-spacing: 0.06em;
  text-transform: uppercase; color: rgba(148, 163, 184, 0.85);
}
.fl-members { margin-top: 6px; }
.fl-doors { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.fl-btn {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; font-weight: 600; letter-spacing: 0.06em;
  padding: 6px 12px; border-radius: 6px; cursor: pointer; transition: all 0.15s;
  background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.1);
  color: rgba(226, 232, 240, 0.8);
}
.fl-btn:hover:not(:disabled) { background: rgba(255, 255, 255, 0.08); }
.fl-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.fl-btn--primary {
  background: rgba(var(--nc-primary-rgb), 0.12); border-color: rgba(var(--nc-primary-rgb), 0.3);
  color: rgba(var(--nc-primary-rgb), 0.9);
}
.fl-btn--primary:hover:not(:disabled) { background: rgba(var(--nc-primary-rgb), 0.2); }
.fl-shut { font-size: 0.68rem; color: rgba(148, 163, 184, 0.8); margin: 6px 0 0; }
.fl-miss { font-size: .8rem; color: var(--nc-warning, #e8b348); margin: 0 0 8px; }
.fl-spot { outline: 2px solid var(--nc-accent, #22d3ee); outline-offset: 2px; border-radius: 10px; }

/* V0670 70-V5: the compact settled-work block, the home line, the website, the federation note */
.fl-settled { margin-top: 10px; display: grid; gap: 4px; }
.fl-srow { display: grid; grid-template-columns: minmax(84px, 1.2fr) 1fr 1.2fr 1.2fr; align-items: baseline; gap: 10px; }
.fl-shead .fl-label { font-size: 0.56rem; }
.fl-stars { white-space: nowrap; }
.fl-none { grid-column: 2 / -1; }
.fl-card--remote { border-style: dashed; }   /* a firm of another registry: the card reads as someone else's */
.fl-home { font-size: 0.7rem; color: rgba(148, 163, 184, 0.9); margin: 4px 0 0; }
.fl-site { display: block; font-size: 0.7rem; margin-top: 4px; color: rgba(var(--nc-primary-rgb), 0.9); overflow-wrap: anywhere; }
.fl-link { text-decoration: none; display: inline-block; }
.fl-fed { grid-column: 1 / -1; font-size: 0.74rem; color: rgba(148, 163, 184, 0.9); margin: 0; }
</style>
