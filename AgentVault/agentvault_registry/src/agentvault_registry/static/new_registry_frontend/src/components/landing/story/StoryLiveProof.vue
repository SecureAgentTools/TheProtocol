<template>
  <StorySection :def="def" class="sproof-sec">
    <div class="sproof-status" data-testid="story-status">
      <span class="sproof-dot" :class="`sproof-dot--${verdict}`" aria-hidden="true"></span>
      <span class="sproof-status-text" data-testid="story-status-text">{{ statusText }}</span>
      <span v-if="ago" class="sproof-status-ago" data-testid="story-status-checked">· {{ agoText }}</span>
      <RouterLink to="/status" class="sproof-status-link" data-testid="story-status-link">{{ t('landingStory.pill.status', 'Status page') }} &rarr;</RouterLink>
    </div>
    <div class="sproof-strips" data-testid="story-strips">
      <McSection id="ls-listings" :title="t('mc.section.listings', 'AGORA · LISTINGS')" icon="mdi:chart-candlestick">
        <ExchangeTicker rows="main" />
      </McSection>
      <McSection id="ls-tape" :title="t('mc.section.tape', 'AGORA · LIVE TICKER')" icon="mdi:chart-line-variant">
        <ExchangeTicker rows="tape" :cta="false" />
      </McSection>
      <McSection id="ls-ledger" :title="t('mc.section.ledger', 'LIVE LEDGER')" icon="mdi:swap-horizontal">
        <McLedger public />
      </McSection>
      <McSection v-if="sandboxStrip" id="ls-sandbox-ledger" :title="t('mc.section.sandboxLedger', 'SANDBOX · LIVE LEDGER')" icon="mdi:test-tube">
        <McLedger public strip="sandbox" />
      </McSection>
    </div>
    <div class="sproof-disc"><LandingDiscovery /></div>
    <!-- V0685 85-LC8: the strip as the image registry page draws its parts: three numbered parts on a fine grid, the red mark at
         the release, the burning rule above and the drawing's corner ticks; what it says and where each link goes are
         unchanged, and the Downloads link opens the Downloads page -->
    <div class="sproof-strip" data-testid="story-strip">
      <div v-if="releaseLine" class="sproof-row sproof-release" data-testid="story-release">
        <span class="sproof-label sproof-release-label">{{ t('landingStory.release.label', 'Latest release') }}</span>
        <div class="sproof-release-body">
          <ProtocolMark :size="26" class="sproof-release-mark" aria-hidden="true" />
          <strong data-testid="story-release-version">{{ releaseLine.release }}</strong>
          <span v-if="releaseLine.title" class="sproof-release-title" data-testid="story-release-title">{{ releaseLine.title }}</span>
        </div>
        <RouterLink :to="{ path: '/docs/38' }" class="sproof-release-door" data-testid="story-release-door"><span>{{ t('landingStory.release.notes', 'Release notes') }}</span></RouterLink>
      </div>
      <div class="sproof-row sproof-get" data-testid="story-get">
        <span class="sproof-label sproof-get-label">{{ t('landingStory.get.label', 'Run it yourself') }}</span>
        <ul class="sproof-verify-list sproof-get-list">
          <li><a :href="safeExternalUrl(IMAGE_REGISTRY_URL)" target="_blank" rel="noopener" class="sproof-get-link" data-testid="story-get-images"><ProtocolMark :size="15" class="sproof-get-mark" aria-hidden="true" /><span>{{ t('landingStory.get.images', 'Image registry') }}</span></a></li>
          <li><RouterLink :to="DOWNLOADS_PAGE" class="sproof-get-link" data-testid="story-get-downloads"><DlGlyph name="download" class="sproof-get-glyph" /><span>{{ t('landingStory.get.downloads', 'Downloads') }}</span></RouterLink></li>
        </ul>
      </div>
      <div class="sproof-row sproof-verify" data-testid="story-verify">
        <span class="sproof-label sproof-verify-label">{{ t('landingStory.verify.label', 'Verify it yourself') }}</span>
        <ul class="sproof-verify-list">
          <li v-for="v in verify" :key="v.id">
            <a v-if="v.href" :href="safeExternalUrl(v.href)" target="_blank" rel="noopener" class="sproof-verify-link" :data-testid="`story-verify-${v.id}`"><span>{{ t(v.labelKey, v.fallback) }}</span></a>
            <RouterLink v-else-if="v.to" :to="v.to" class="sproof-verify-link" :data-testid="`story-verify-${v.id}`"><span>{{ t(v.labelKey, v.fallback) }}</span></RouterLink>
          </li>
        </ul>
      </div>
    </div>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB1: section 2, it runs: the status line's verdict, the folded strips (the markets and the ledgers, the same
 * components the classic page folds) and the agents you can call now (LandingDiscovery).
 * V0685 85-LB2: the status line counts the services the stack health scores and says how long ago it answered; the
 * latest release (the frame's signed card, with the release notes' first line for that release) and "Verify it
 * yourself": the public reads anyone can check against this frame.
 * V0685 85-LC6: the release, where to get it (the image registry, with the protocol's mark, and the Downloads chapter) and
 * the public reads are one strip: three rows on one label column, a hairline under each, and a shorter band below it.
 * V0685 85-LC8: the strip in the image registry page's family: three numbered parts side by side on a fine grid (the release
 * across the top on a tablet, stacked on a phone), the red mark at the release and its version large, the burning rule
 * above and corner ticks; the Downloads link opens the Downloads page.
 */
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, unref } from 'vue'
import StorySection from './StorySection.vue'
import McSection from '@/components/dashboard/McSection.vue'
import ExchangeTicker from '@/components/exchange/ExchangeTicker.vue'
import LandingDiscovery from '@/components/landing/LandingDiscovery.vue'
import { useI18n } from '@/composables/useI18n'
import { stripHasFrames } from '@/composables/useLedgerStream'
import { useCardRelease, useLatestNews, useStackVerdict } from '@/composables/landing/useStoryLive'
import { registryBase } from '@/services/frameHost'
import { safeExternalUrl } from '@/utils/safeUrl'
import ProtocolMark from '@/components/ProtocolMark.vue'
import DlGlyph from '@/components/landing/DlGlyph.vue'
import { DOWNLOADS_PAGE, IMAGE_REGISTRY_URL } from '@/components/landing/projectLinks'
import {
  STORY_SECTIONS, checkedAgo, formatCount, latestReleaseLine, serviceCounts, verifyLinks, type StatusVerdict,
} from '@/services/landing/story'

const McLedger = defineAsyncComponent(() => import('@/components/dashboard/McLedger.vue'))

const def = STORY_SECTIONS[1]
const { t, tp, locale } = useI18n()
const { verdict, health, at } = useStackVerdict()
const { release } = useCardRelease()
const { news } = useLatestNews()
const sandboxStrip = computed(() => stripHasFrames('sandbox'))
const lang = computed(() => String(unref(locale) || 'en'))

const STATUS_FALLBACK: Record<StatusVerdict, string> = {
  wait: 'Reading the services',
  up: 'All {total} services up',
  partial: '{up} of {total} services up',
}
/** "All 11 services up" / "10 of 11 services up", the numbers the verdict reads, in the reader's locale. */
const statusText = computed(() => {
  const c = verdict.value === 'wait' ? null : serviceCounts(health.value)
  const v: StatusVerdict = c ? verdict.value : 'wait'
  const n = c ? { up: formatCount(c.up, lang.value), total: formatCount(c.total, lang.value) } : {}
  return tp(`landingStory.status.${v}`, STATUS_FALLBACK[v], n)
})

/* "checked 12 s ago": a clock the line reads, ticking each second while the section is mounted. */
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
onMounted(() => { tick = setInterval(() => { now.value = Date.now() }, 1000) })
onUnmounted(() => { if (tick) { clearInterval(tick); tick = null } })
const ago = computed(() => (verdict.value === 'wait' ? null : checkedAgo(at.value, now.value)))
const agoText = computed(() => {
  const a = ago.value
  if (!a) return ''
  const n = formatCount(a.n, lang.value)
  return a.unit === 's'
    ? tp('landingStory.status.checkedSeconds', 'checked {n} s ago', { n })
    : tp('landingStory.status.checkedMinutes', 'checked {n} min ago', { n })
})

const releaseLine = computed(() => latestReleaseLine(release.value, news.value))
const verify = verifyLinks(registryBase(typeof window !== 'undefined' ? window.location.origin : ''))
</script>

<style scoped>
/* the status line between hairlines, no box */
.sproof-status {
  display: flex; align-items: center; gap: 0.65rem; flex-wrap: wrap; padding: 0.7rem 0; margin-bottom: 0;
  border-top: 1px solid rgba(var(--nc-primary-rgb), 0.14); border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.14);
  font-family: 'IBM Plex Mono', monospace; font-size: 0.68rem; letter-spacing: 0.06em;
}
/* the state by shape as well as colour: an open ring while the services are read, half filled when some are down,
   filled when all are up */
.sproof-dot { box-sizing: border-box; width: 9px; height: 9px; border-radius: 50%; border: 1.5px solid rgba(255, 255, 255, 0.4); background: transparent; flex: 0 0 auto; }
.sproof-dot--up { border-color: #00c853; background: #00c853; box-shadow: 0 0 8px rgba(0, 200, 83, 0.6); }
.sproof-dot--partial { border-color: #f5a623; background: linear-gradient(90deg, #f5a623 50%, transparent 50%); }
.sproof-status-text { color: rgba(255, 255, 255, 0.85); }
.sproof-status-link { margin-left: auto; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; letter-spacing: 0.1em; text-transform: uppercase; font-size: 0.6rem; }
.sproof-status-link:hover { text-decoration: underline; }
.sproof-strips { display: flex; flex-direction: column; gap: 0; margin-bottom: 2.4rem; }
/* the strips continue the status line's list: a hairline under each row, the page's Plex, no box (the dashboard keeps its
   own look) */
.sproof-strips :deep(.mcs) { border: 0; border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.14); border-radius: 0; background: none; }
.sproof-strips :deep(.mcs-head) { padding: 0.75rem 0; border-radius: 0; }
.sproof-strips :deep(.mcs-head:hover) { background: none; }
.sproof-strips :deep(.mcs-head:hover .mcs-title), .sproof-strips :deep(.mcs-head:focus-visible .mcs-title) { color: var(--nc-primary); }
.sproof-strips :deep(.mcs-title) { font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; font-weight: 500; color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-strips :deep(.mcs-body) { padding: 0.15rem 0 1rem; }
.sproof-status-ago { color: rgba(255, 255, 255, 0.5); }
/* the release strip, in the image registry page's family: the release, where to get it and what to check as three numbered
   parts side by side on a fine grid, the red mark at the release and its version large, the burning rule above the strip
   and the drawing's corner ticks around it. The grid, the glow, the rule and the ticks are gradients on the strip's own
   two layers, so nothing repaints on a scroll and nothing moves; the strip itself carries no fill and no box. The band
   under the strip is shorter than a section's (the next section's own space follows). */
.ssec.sproof-sec { padding-bottom: 1.25rem; }
.sproof-strip {
  position: relative; isolation: isolate; counter-reset: sproof-part;
  display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 0.9fr) minmax(0, 1.25fr);
  margin: 2.6rem 0 0; padding: 1.7rem 0 0.5rem;
}
/* before the card is read there is no release part: the other two keep their widths */
.sproof-strip:not(:has(> .sproof-release)) { grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.25fr); }
.sproof-strip::before, .sproof-strip::after { content: ''; position: absolute; inset: 0; z-index: -1; pointer-events: none; }
/* the engineering grid, fading out to the right and down, and one faint glow at the release */
.sproof-strip::before {
  background-image:
    radial-gradient(ellipse 34% 90% at 0% 0%, rgba(var(--nc-primary-rgb), 0.08), transparent 70%),
    linear-gradient(rgba(var(--nc-primary-rgb), 0.07) 1px, transparent 1px),
    linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.07) 1px, transparent 1px);
  background-size: 100% 100%, 24px 24px, 24px 24px;
  -webkit-mask-image: linear-gradient(105deg, #000 0%, rgba(0, 0, 0, 0.55) 45%, transparent 92%);
  mask-image: linear-gradient(105deg, #000 0%, rgba(0, 0, 0, 0.55) 45%, transparent 92%);
}
/* the burning rule across the top (the image page's hero rule) and a tick at each corner */
.sproof-strip::after {
  --tick: rgba(var(--nc-primary-rgb), 0.55);
  background:
    linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.9), rgba(var(--nc-primary-rgb), 0.22) 55%, rgba(var(--nc-primary-rgb), 0.08)) 0 0 / 100% 1px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 0 0 / 1px 12px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 100% 0 / 1px 12px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 0 100% / 12px 1px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 0 100% / 1px 12px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 100% 100% / 12px 1px no-repeat,
    linear-gradient(var(--tick), var(--tick)) 100% 100% / 1px 12px no-repeat;
}
/* a part: its number and label over what it names, a hairline between parts */
.sproof-row {
  counter-increment: sproof-part;
  display: flex; flex-direction: column; align-items: flex-start; gap: 0.85rem;
  min-width: 0; padding: 0.2rem 1.7rem 1.3rem; border-left: 1px solid rgba(var(--nc-primary-rgb), 0.16);
}
.sproof-row:first-child { padding-left: 0; border-left: 0; }
.sproof-label {
  display: flex; align-items: center; gap: 0.65rem; align-self: stretch;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.62rem; letter-spacing: 0.16em; text-transform: uppercase; color: rgba(255, 255, 255, 0.62);
}
/* the part's number, as the image page numbers its parts (silent to a screen reader: the label says what it is) */
.sproof-label::before { content: counter(sproof-part, decimal-leading-zero) / ""; color: var(--nc-primary-bright, var(--nc-primary)); letter-spacing: 0.12em; }
.sproof-label::after { content: ''; flex: 1 1 auto; height: 1px; min-width: 1.5rem; background: linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.3), transparent); }
/* the release: the red mark beside the version, large and light, its title under them */
.sproof-release-body { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: center; column-gap: 0.75rem; row-gap: 0.45rem; }
.sproof-release-mark { flex: 0 0 auto; }
.sproof-release strong {
  font-family: 'IBM Plex Sans', system-ui, sans-serif; font-size: clamp(1.7rem, 2.6vw, 2.25rem); font-weight: 300; line-height: 1; letter-spacing: -0.01em;
  color: var(--nc-primary-bright, var(--nc-primary));
}
.sproof-release-title { grid-column: 1 / -1; max-width: 26rem; font-size: 0.84rem; line-height: 1.55; color: rgba(225, 232, 242, 0.78); }
.sproof-release-door, .sproof-verify-link, .sproof-get-link {
  display: inline-flex; align-items: center; min-height: 36px; text-decoration: none;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; color: rgba(255, 255, 255, 0.85);
}
.sproof-release-door { gap: 0.5rem; color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-verify-list { display: flex; flex-direction: column; gap: 0.05rem; margin: 0; padding: 0; list-style: none; }
/* the four reads in two columns where there is room */
.sproof-verify .sproof-verify-list { display: grid; grid-template-columns: repeat(2, minmax(0, max-content)); column-gap: 1.8rem; }
/* links, not pills: a hairline under the words, the touch height kept, a drawn glyph after the words (an outside page
   gets a corner, a page of the console a chevron); the image registry carries the protocol's mark, Downloads its own
   glyph */
.sproof-verify-link > span, .sproof-get-link > span, .sproof-release-door > span { border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.35); padding-bottom: 0.15rem; transition: border-color 0.2s, color 0.2s; }
.sproof-verify-link:hover > span, .sproof-verify-link:focus-visible > span,
.sproof-get-link:hover > span, .sproof-get-link:focus-visible > span,
.sproof-release-door:hover > span, .sproof-release-door:focus-visible > span { color: var(--nc-primary); border-bottom-color: var(--nc-primary); }
.sproof-verify-link::after, .sproof-release-door::after {
  content: ''; flex: 0 0 auto; box-sizing: border-box; width: 6px; height: 6px; margin-left: 0.5rem;
  border-top: 1.4px solid rgba(var(--nc-primary-rgb), 0.7); border-right: 1.4px solid rgba(var(--nc-primary-rgb), 0.7);
}
.sproof-verify-link:not([target])::after, .sproof-release-door::after { transform: rotate(45deg); margin-left: 0.35rem; }
.sproof-get-link { gap: 0.6rem; }
.sproof-get-mark { flex: 0 0 auto; }
.sproof-get-glyph { flex: 0 0 auto; font-size: 15px; color: var(--nc-primary-bright, var(--nc-primary)); }
/* a tablet: the release across the top, the other two side by side under it */
@media (max-width: 1099px) {
  .sproof-strip, .sproof-strip:not(:has(> .sproof-release)) { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .sproof-release { grid-column: 1 / -1; padding-left: 0; border-left: 0; border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.16); margin-bottom: 1.1rem; }
  .sproof-release + .sproof-row { padding-left: 0; border-left: 0; }
}
/* a narrow tablet: two columns of reads would wrap their names, so they stand in one */
@media (max-width: 899px) {
  .sproof-verify .sproof-verify-list { grid-template-columns: minmax(0, 1fr); }
}
/* a phone: the parts stacked, a hairline between them, the reads in one column */
@media (max-width: 640px) {
  .sproof-strip, .sproof-strip:not(:has(> .sproof-release)) { grid-template-columns: minmax(0, 1fr); }
  .sproof-row { padding: 1rem 0 1.1rem; border-left: 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.16); }
  .sproof-row:first-child { padding-top: 0.2rem; border-top: 0; }
  .sproof-release { margin-bottom: 0; border-bottom: 0; }
  .sproof-verify .sproof-verify-list { grid-template-columns: minmax(0, 1fr); }
}
@media (prefers-reduced-motion: reduce) {
  .sproof-verify-link > span, .sproof-get-link > span, .sproof-release-door > span { transition: none; }
}
/* the discovery block in the story's own type and lines (the classic page keeps its look): a primary hairline above,
   the kicker, the light title and the lead as a section's, the door as the hero's, lit in the frame's own colour */
/* the preview keeps the section's edge on a wide screen too (its own container stops at 1200 px on the classic page) */
.sproof-disc :deep(.lp-container) { max-width: none; }
.sproof-disc :deep(.lp-disc) { border-top-color: rgba(var(--nc-primary-rgb), 0.14); }
.sproof-disc :deep(.lp-strips-kicker) { font-size: 0.64rem; letter-spacing: 0.2em; color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-disc :deep(.lp-disc-title) { font-weight: 300; letter-spacing: -0.02em; color: #eef3f9; }
.sproof-disc :deep(.lp-disc-lead) { max-width: 46rem; font-size: 1rem; line-height: 1.7; color: rgba(225, 232, 242, 0.72); opacity: 1; }
/* the note under the door reads like the story's other notes (the shared component fades it to about 3.7:1) */
.sproof-disc :deep(.lp-disc-note) { opacity: 1; color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.lp-cta) {
  padding: 0.8rem 1.35rem; border-radius: 8px; color: var(--nc-on-primary);
  font-family: 'IBM Plex Mono', monospace; font-size: 0.74rem; font-weight: 600; letter-spacing: 0.12em; text-transform: uppercase;
  box-shadow: 0 0 26px rgba(var(--nc-primary-rgb), 0.35);
}
.sproof-disc :deep(.lp-cta:hover), .sproof-disc :deep(.lp-cta:focus-visible) { background: var(--nc-primary); box-shadow: 0 0 36px rgba(var(--nc-primary-rgb), 0.55); transform: translateY(-1px); }
@media (prefers-reduced-motion: reduce) {
  .sproof-disc :deep(.lp-cta:hover), .sproof-disc :deep(.lp-cta:focus-visible) { transform: none; }
}

/* the firms and agents in the story's dress (the explore page and the classic landing keep their cards): the same
   markup, doors and modal, with a hairline above each card instead of a box, the marks as words in the page's inks,
   and the frame's one colour for what is bonded and how far it has matured. A live agent keeps its green and a
   dispute its warning colour. Where a state of a shared card sets the same property, the rule here outranks it, so the
   look never rests on the order the stylesheets load in. */
.sproof-disc :deep(.grid:has(> .disc-agent-card)) { gap: 2rem 2.4rem; }
.sproof-disc :deep(.disc-agent-card) {
  padding: 1.1rem 0 0; border: 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); border-radius: 0;
  background: none; box-shadow: none; backdrop-filter: none; -webkit-backdrop-filter: none; overflow: visible;
}
.sproof-disc :deep(.disc-agent-card::before) { display: none; }
.sproof-disc :deep(.disc-agent-card:hover) {
  border: 0; border-top: 1px solid var(--nc-primary); border-radius: 0; background: none; box-shadow: none; transform: none;
}
.sproof-disc :deep(.disc-agent-card--index), .sproof-disc :deep(.disc-agent-card--index:hover) { border-top-style: dashed; }
.sproof-disc :deep(.disc-agent-card .disc-badge-active),
.sproof-disc :deep(.disc-agent-card .disc-badge-inactive) { padding-left: 0; padding-right: 0; border: 0; background: none; }
.sproof-disc :deep(.disc-agent-card .disc-badge-inactive) { color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.disc-agent-card .text-cyan-400), .sproof-disc :deep(.disc-agent-card .text-cyan-300) { color: rgba(225, 232, 242, 0.72); }
.sproof-disc :deep(.disc-agent-card .bg-cyan-300) { background-color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.disc-prov-badge) { padding: 0; border: 0; background: none; color: rgba(225, 232, 242, 0.62); font-family: 'IBM Plex Mono', monospace; }
.sproof-disc :deep(.disc-price-hero--paid) { font-size: 15px; font-weight: 500; color: #eef3f9; }
.sproof-disc :deep(.disc-price-hero--free) { font-weight: 500; color: rgba(225, 232, 242, 0.68); }
.sproof-disc :deep(.disc-bond-chip) { padding: 0; border: 0; background: none; font-weight: 500; color: rgba(225, 232, 242, 0.75); }
.sproof-disc :deep(.disc-card-chips), .sproof-disc :deep(.disc-tr-band) { gap: 0.2rem 0.9rem; }
.sproof-disc :deep(.disc-card-chip),
.sproof-disc :deep(.disc-agent-card:hover .disc-card-chip:not(.disc-card-chip--more)) { padding: 0; border: 0; background: none; color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.disc-tr-chip),
.sproof-disc :deep(.disc-tr-band:hover .disc-tr-chip--jobs) { padding: 0; border: 0; background: none; color: rgba(225, 232, 242, 0.75); }
.sproof-disc :deep(.disc-tr-chip--disputes) { color: #fb7185; }
.sproof-disc :deep(.disc-tr-more) { color: var(--nc-primary-bright, var(--nc-primary)); opacity: 1; }
.sproof-disc :deep(.bmf .bmf-label) { font-weight: 500; color: rgba(225, 232, 242, 0.75); }
.sproof-disc :deep(.bmf .bmf-pct) { font-weight: 500; color: rgba(225, 232, 242, 0.68); }
.sproof-disc :deep(.bmf .bmf-note) { color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.bmf-seg) { height: 3px; border-radius: 0; background: rgba(255, 255, 255, 0.12); }
.sproof-disc :deep(.bmf-seg .bmf-fill) { border-radius: 0; background: var(--nc-primary); }
.sproof-disc :deep(.bmf--burning .bmf-core) {
  background: linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.3), var(--nc-primary)); box-shadow: 0 0 8px rgba(var(--nc-primary-rgb), 0.45);
}
.sproof-disc :deep(.bmf-flame) { background: radial-gradient(ellipse at 50% 85%, #ffffff 0%, rgba(var(--nc-primary-rgb), 0.95) 30%, rgba(var(--nc-primary-rgb), 0) 78%); }
.sproof-disc :deep(.bmf--embers .bmf-core) { background: linear-gradient(90deg, rgba(var(--nc-primary-rgb), 0.12), rgba(var(--nc-primary-rgb), 0.55)); box-shadow: none; }
.sproof-disc :deep(.bmf-spark) { background: var(--nc-primary); }
.sproof-disc :deep(.fl-title-ic) { display: none; }
.sproof-disc :deep(.fl-title) { font-weight: 500; }
.sproof-disc :deep(.fl-grid) { gap: 2rem 2.4rem; }
.sproof-disc :deep(.fl-card) { padding: 1.1rem 0 0; border: 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); border-radius: 0; background: none; }
.sproof-disc :deep(.fl-card--remote) { border-top-style: dashed; }
.sproof-disc :deep(.fl-stat strong) { color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-disc :deep(.ua-initials) { color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-disc :deep(.fl-open) { padding: 0; border: 0; background: none; color: rgba(225, 232, 242, 0.62); }
.sproof-disc :deep(.fl-doors .fl-btn) {
  display: inline-flex; align-items: center; min-height: 36px; padding: 0; border: 0; border-radius: 0; background: none;
  color: rgba(255, 255, 255, 0.85); text-decoration: underline; text-decoration-thickness: 1px;
  text-decoration-color: rgba(var(--nc-primary-rgb), 0.35); text-underline-offset: 5px;
}
.sproof-disc :deep(.fl-doors .fl-btn--primary) { color: var(--nc-primary-bright, var(--nc-primary)); }
.sproof-disc :deep(.fl-doors .fl-btn:hover:not(:disabled)),
.sproof-disc :deep(.fl-doors .fl-btn:focus-visible) { background: none; color: var(--nc-primary); text-decoration-color: var(--nc-primary); }
</style>
