<template>
  <StorySection :def="def">
    <div class="sbp" data-testid="story-blueprints">
      <dl class="sbp-counts">
        <div class="sbp-count">
          <dt>{{ t('landingStory.s5.blueprints', 'Blueprints') }}</dt>
          <dd data-testid="story-bp-count">{{ n(stats.blueprints) }}</dd>
        </div>
        <div class="sbp-count">
          <dt>{{ t('landingStory.s5.rails', 'Refusal rails') }}</dt>
          <dd data-testid="story-bp-rails">{{ n(stats.rails) }}</dd>
        </div>
        <div class="sbp-count">
          <dt>{{ t('landingStory.s5.architectures', 'Reference architectures') }}</dt>
          <dd data-testid="story-bp-architectures">{{ n(stats.architectures) }}</dd>
        </div>
        <div class="sbp-count">
          <dt>{{ t('landingStory.s5.phases', 'Adoption phases, each ending on a proof') }}</dt>
          <dd data-testid="story-bp-phases">{{ n(stats.phases) }}</dd>
        </div>
      </dl>
      <div class="sbp-featured">
        <RouterLink v-for="f in featured" :key="f.id" :to="`/blueprints/${f.id}`" class="sbp-card" :data-testid="`story-bp-featured-${f.id}`">
          <span class="sbp-card-rank">{{ String(f.rank).padStart(2, '0') }}</span>
          <span class="sbp-card-industry">{{ f.industry }}</span>
          <span class="sbp-card-name">{{ f.system }}</span>
          <span class="sbp-card-promise">{{ f.promise }}</span>
        </RouterLink>
      </div>
      <details class="sbp-index" data-testid="story-bp-index">
        <summary class="sbp-index-summary">{{ tp('landingStory.s5.index', 'The index: all {n} blueprints', { n: n(stats.blueprints) }) }}</summary>
        <ol class="sbp-index-list">
          <li v-for="r in index" :key="r.id">
            <RouterLink :to="`/blueprints/${r.id}`" class="sbp-index-row" :data-testid="`story-bp-row-${r.id}`">
              <span class="sbp-index-rank">{{ String(r.rank).padStart(2, '0') }}</span>
              <span class="sbp-index-name">{{ r.system }}</span>
              <span class="sbp-index-industry">{{ r.industry }}</span>
            </RouterLink>
          </li>
        </ol>
      </details>
      <div class="sbp-doors">
        <RouterLink to="/blueprints" class="sbp-door" data-testid="story-bp-door">{{ t('landingStory.s5.door', 'Enter the atlas') }} &rarr;</RouterLink>
      </div>
    </div>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB3: section 5, what people build: the blueprint atlas's four numbers, its flagship three and its index, all
 * from the atlas file the build generates from the blueprint data (src/data/landingAtlas.generated.json, written by
 * scripts/gen-landing-atlas.mjs), so the landing's first load carries none of the blueprint modules. Each flagship and
 * each index row opens its blueprint; the door opens the atlas.
 */
import { computed, unref } from 'vue'
import StorySection from './StorySection.vue'
import atlas from '@/data/landingAtlas.generated.json'
import { useI18n } from '@/composables/useI18n'
import { STORY_SECTIONS, formatCount } from '@/services/landing/story'

const def = STORY_SECTIONS[4]
const { t, tp, locale } = useI18n()
const lang = computed(() => String(unref(locale) || 'en'))
const n = (v: number) => formatCount(v, lang.value)
const stats = atlas.stats
// the three shown are chosen for range (finance, trade, machines at work), not the first three by number
const featured = atlas.range
const index = atlas.index
</script>

<style scoped>
.sbp { display: flex; flex-direction: column; gap: 1.6rem; }
.sbp-counts { display: flex; gap: 2.4rem; flex-wrap: wrap; margin: 0; }
/* the figures on one line: each packs to the top of its column, its label under it, however many lines the label takes */
.sbp-count { display: flex; flex-direction: column-reverse; justify-content: flex-end; gap: 0.3rem; margin: 0; max-width: 12rem; }
.sbp-count dd { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 2rem; color: var(--nc-primary); text-shadow: 0 0 18px rgba(var(--nc-primary-rgb), 0.35); }
.sbp-count dt { font-family: 'IBM Plex Mono', monospace; font-size: 0.6rem; letter-spacing: 0.16em; text-transform: uppercase; color: rgba(255, 255, 255, 0.55); }
.sbp-featured { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(16rem, 100%), 1fr)); gap: 2rem 2.4rem; }
/* a hairline over each card, no box; the line takes the accent on hover */
.sbp-card { display: flex; flex-direction: column; gap: 0.4rem; padding: 1.1rem 0 0; text-decoration: none; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); transition: border-color 0.2s; }
.sbp-card:hover, .sbp-card:focus-visible { border-top-color: var(--nc-primary); }
.sbp-card-rank { font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; color: rgba(255, 255, 255, 0.5); }
.sbp-card-industry { font-size: 0.74rem; letter-spacing: 0.04em; color: rgba(225, 232, 242, 0.66); }
.sbp-card-name { font-family: 'IBM Plex Mono', monospace; font-size: 1rem; font-weight: 500; letter-spacing: 0.1em; color: var(--nc-primary-bright, var(--nc-primary)); }
.sbp-card-promise { font-size: 0.86rem; line-height: 1.55; color: rgba(225, 232, 242, 0.8); }
.sbp-index { border-top: 1px solid rgba(var(--nc-primary-rgb), 0.14); border-bottom: 1px solid rgba(var(--nc-primary-rgb), 0.14); }
.sbp-index-summary { padding: 0.8rem 0; cursor: pointer; font-family: 'IBM Plex Mono', monospace; font-size: 0.7rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.sbp-index-list { margin: 0; padding: 0 0 1rem; list-style: none; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(19rem, 100%), 1fr)); gap: 0.15rem 1.2rem; }
.sbp-index-row { display: grid; grid-template-columns: 2rem 7rem 1fr; gap: 0.5rem; padding: 0.3rem 0; text-decoration: none; font-size: 0.78rem; color: rgba(225, 232, 242, 0.75); }
.sbp-index-row:hover .sbp-index-name { color: var(--nc-primary); }
.sbp-index-rank { font-family: 'IBM Plex Mono', monospace; color: rgba(255, 255, 255, 0.5); }
.sbp-index-name { font-family: 'IBM Plex Mono', monospace; letter-spacing: 0.06em; color: rgba(240, 244, 250, 0.88); }
.sbp-index-industry { overflow-wrap: anywhere; }
.sbp-doors { display: flex; gap: 0.8rem; flex-wrap: wrap; }
.sbp-door {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.72rem; letter-spacing: 0.12em; text-transform: uppercase;
  color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; padding: 0.6rem 1rem; border: 1px solid rgba(var(--nc-primary-rgb), 0.3); border-radius: 8px;
}
.sbp-door:hover { border-color: var(--nc-primary); box-shadow: 0 0 20px rgba(var(--nc-primary-rgb), 0.2); }
@media (max-width: 640px) {
  /* two by two on a phone */
  .sbp-counts { display: grid; grid-template-columns: 1fr 1fr; gap: 1.4rem 1.6rem; }
}
</style>
