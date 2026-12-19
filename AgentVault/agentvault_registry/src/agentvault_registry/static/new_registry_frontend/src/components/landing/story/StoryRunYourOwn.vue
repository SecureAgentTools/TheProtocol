<template>
  <StorySection :def="def">
    <div v-if="doors.length" class="srun-doors" data-testid="story-run-doors">
      <RouterLink v-for="d in doors" :key="d.id" :to="d.to" class="srun-door" :data-testid="`story-run-${d.id}`">
        <span class="srun-door-title">{{ t(d.labelKey, d.fallback) }} <span aria-hidden="true">&rarr;</span></span>
        <span class="srun-door-note">{{ t(d.noteKey, d.note) }}</span>
      </RouterLink>
    </div>
    <p class="srun-status" data-testid="story-run-status">
      <span class="srun-dot" aria-hidden="true"></span>
      <span>{{ t('landingStory.s7.active', 'Active development') }}</span>
      <span class="srun-sep" aria-hidden="true">·</span>
      <span data-testid="story-run-release">{{ release || DASH }}</span>
      <template v-if="stage">
        <span class="srun-sep" aria-hidden="true">·</span>
        <span data-testid="story-run-stage">{{ stage === 'production' ? t('landingStory.badge.production', 'Live in production') : t('landingStory.badge.sandbox', 'Sandbox') }}</span>
      </template>
    </p>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB2: section 7, run your own: the doors this frame offers and the line that says where the project stands:
 * the release the frame's signed card states and the stage the frame states. V0686 86-LD: each door where the page it
 * opens is offered: on a frame that is not itself a cloud operator, a cloud operator under it and the Frame Commander page
 * to request a frame of your own (whatever the frame kit download says); on a cloud operator neither.
 */
import { computed } from 'vue'
import StorySection from './StorySection.vue'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useCardRelease } from '@/composables/landing/useStoryLive'
import { frameStage, runYourOwnDoors, sectionById } from '@/services/landing/story'

const DASH = '–'
const def = sectionById('run-your-own')
const { t } = useI18n()
const { config } = useRegistryConfig()
const { release } = useCardRelease()
const doors = computed(() => runYourOwnDoors(config.value))
const stage = computed(() => frameStage(config.value))
</script>

<style scoped>
.srun-doors { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(18rem, 100%), 1fr)); gap: 2rem 2.4rem; margin-bottom: 2.4rem; }
/* a hairline over each door, no box; the line takes the accent on hover */
.srun-door { display: flex; flex-direction: column; gap: 0.45rem; padding: 1.1rem 0 0; text-decoration: none; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); transition: border-color 0.2s; }
.srun-door:hover, .srun-door:focus-visible { border-top-color: var(--nc-primary); }
.srun-door-title { font-family: 'IBM Plex Mono', monospace; font-size: 0.78rem; font-weight: 500; letter-spacing: 0.1em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.srun-door-note { font-size: 0.86rem; line-height: 1.55; color: rgba(225, 232, 242, 0.72); }
.srun-status {
  display: flex; align-items: center; gap: 0.55rem; flex-wrap: wrap; margin: 0;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.14em; text-transform: uppercase; color: rgba(255, 255, 255, 0.7);
}
.srun-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--nc-primary); box-shadow: 0 0 10px rgba(var(--nc-primary-rgb), 0.7); }
.srun-sep { opacity: 0.45; }
</style>
