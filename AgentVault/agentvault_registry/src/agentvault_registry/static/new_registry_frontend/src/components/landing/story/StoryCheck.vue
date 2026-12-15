<template>
  <StorySection :def="def">
    <div class="schk-cards" data-testid="story-check-cards">
      <article v-if="cards.includes('supply')" class="schk-card" data-testid="story-check-supply">
        <h3 class="schk-title">{{ t('landingStory.s6.supply.title', 'Supply, live') }}</h3>
        <p class="schk-value" :data-state="supply.state" data-testid="story-check-supply-value">{{ supply.value }}</p>
        <p v-if="supply.checkedAt" class="schk-meta" data-testid="story-check-supply-at">{{ tp('landingStory.s6.supply.at', 'checked {time} UTC', { time: supply.checkedAt }) }}</p>
        <p class="schk-body">{{ t('landingStory.s6.supply.body', 'This frame\'s own check of its ledger: the units in circulation against the units issued, less those destroyed. A drift of zero means the two agree.') }}</p>
        <a :href="safeExternalUrl(AUDITOR_URL)" target="_blank" rel="noopener" class="schk-door" data-testid="story-check-supply-door">{{ t('landingStory.drift.go', 'Public auditor') }} &rarr;</a>
      </article>
      <article v-if="cards.includes('audit')" class="schk-card" data-testid="story-check-audit">
        <h3 class="schk-title">{{ t('landingStory.s6.audit.title', 'Audit grants') }}</h3>
        <p class="schk-body">{{ t('landingStory.s6.audit.body', 'An owner can give an outside auditor read access to one scope for a limited time. Every read is logged before the answer leaves, and the auditor can check a signed manifest of the log offline.') }}</p>
        <RouterLink to="/docs/42" class="schk-door">{{ t('landingStory.s6.audit.door', 'Audit grants') }} &rarr;</RouterLink>
      </article>
      <article v-if="cards.includes('regulators')" class="schk-card" data-testid="story-check-regulators">
        <h3 class="schk-title">{{ t('landingStory.s6.regulators.title', 'Regulator frames') }}</h3>
        <p class="schk-body">{{ t('landingStory.s6.regulators.body', 'A public authority can run its own frame and certify the frames it oversees; a certified frame publishes the certificate on its card.') }}</p>
        <p v-if="regulators && regulators.frames > 0" class="schk-meta" data-testid="story-check-regulators-count">
          {{ tp('landingStory.s6.regulators.count', 'Regulator frames in this network: {n}', { n: n(regulators.frames) }) }}
        </p>
        <p v-if="regulators && regulators.demonstration" class="schk-meta" data-testid="story-check-regulators-demo">{{ t('landingStory.s6.regulators.demo', 'The regulators on this network are demonstrations.') }}</p>
        <RouterLink to="/docs/43" class="schk-door">{{ t('landingStory.s6.regulators.door', 'The regulator frame') }} &rarr;</RouterLink>
      </article>
      <article v-if="cards.includes('iso')" class="schk-card" data-testid="story-check-iso">
        <h3 class="schk-title">{{ t('landingStory.s6.iso.title', 'ISO/IEC 42001') }}</h3>
        <p class="schk-body" data-testid="story-check-iso-body">{{ isoLine }}</p>
        <RouterLink to="/compliance" class="schk-door">{{ t('landingStory.s6.iso.door', 'Read them') }} &rarr;</RouterLink>
      </article>
    </div>
    <p class="schk-own" data-testid="story-check-own">
      <span class="schk-own-label">{{ t('landingStory.s6.own.label', 'Run on its own') }}:</span>
      {{ t('landingStory.s6.own.body', 'a frame from the kit keeps its own ledger, unit and members, and federates only by invitation.') }}
      <RouterLink to="/docs/18" class="schk-own-door">{{ t('landingStory.s6.own.door', 'Frames') }} &rarr;</RouterLink>
    </p>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB3: section 6, how you check us: the supply as this frame checks it (read, a dash until it answers), audit
 * grants only where they are served, regulator frames only where the frame's topology has them (and saying so where every
 * certificate seen is a demonstration), the ISO/IEC 42001 self-assessment with the size of the alignment and the number
 * of documents the console publishes, and the line on running a frame on its own.
 */
import { computed, unref } from 'vue'
import StorySection from './StorySection.vue'
import { COMPLIANCE_DOCS } from '@/content/complianceDocs'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useBuildFacts, useHeroStats, useLegendClasses, useRegulatorFacts } from '@/composables/landing/useStoryLive'
import { AUDITOR_URL, STORY_SECTIONS, driftReading, formatCount } from '@/services/landing/story'
import { safeExternalUrl } from '@/utils/safeUrl'
import { checkCards, type CapabilityConfig } from '@/services/landing/capabilities'

const DASH = '–'
const def = STORY_SECTIONS[5]
const { t, tp, locale } = useI18n()
const lang = computed(() => String(unref(locale) || 'en'))
const n = (v: number | null | undefined) => (typeof v === 'number' ? formatCount(v, lang.value) : DASH)
const { config } = useRegistryConfig()
const { classes } = useLegendClasses()
const { facts: regulators } = useRegulatorFacts()
const { stats } = useHeroStats()
const { iso } = useBuildFacts()

const cards = computed(() => checkCards(config.value as CapabilityConfig | null, classes.value))
// V0685 85-LC2: the same reading as the hero's figure: Δ 0 only for a read 0 (a small drift is never rounded to it), a
// dash until the source answers
const supply = computed(() => driftReading(stats.value.drift, lang.value, DASH))
const isoLine = computed(() => tp('landingStory.s6.iso.body', 'Self-assessed against {n} sub-clauses, not certified. {docs} documents you can read.', {
  n: n(iso.value?.subClauses), docs: n(COMPLIANCE_DOCS.length),
}))
</script>

<style scoped>
.schk-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr)); gap: 2rem 2.4rem; margin-bottom: 2.2rem; }
/* a hairline over each card, no box */
.schk-card { display: flex; flex-direction: column; gap: 0.5rem; padding: 1.1rem 0 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); }
.schk-title { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.78rem; font-weight: 500; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.schk-value { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 1.6rem; color: rgba(240, 244, 250, 0.95); }
.schk-meta { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.68rem; letter-spacing: 0.06em; color: rgba(225, 232, 242, 0.6); }
.schk-body { margin: 0; font-size: 0.86rem; line-height: 1.58; color: rgba(225, 232, 242, 0.78); }
.schk-door { margin-top: auto; font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; }
.schk-door:hover { text-decoration: underline; }
.schk-own { margin: 0; font-size: 0.86rem; line-height: 1.6; color: rgba(225, 232, 242, 0.76); }
.schk-own-label { font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); margin-right: 0.3rem; }
.schk-own-door { margin-left: 0.4rem; font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; }
</style>
