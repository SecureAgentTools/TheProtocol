<template>
  <section :id="def.id" class="ssec" :data-testid="`story-section-${def.id}`">
    <div class="ssec-inner">
      <header class="ssec-head">
        <p class="ssec-kicker"><span class="ssec-index">{{ String(def.index).padStart(2, '0') }}</span>{{ t(def.kickerKey, def.kicker) }}</p>
        <h2 class="ssec-title">{{ t(def.titleKey, def.title) }}</h2>
        <p class="ssec-lead">{{ t(def.leadKey, def.lead) }}</p>
      </header>
      <slot />
    </div>
  </section>
</template>

<script setup lang="ts">
/** V0685 85-LB1: one section of the story landing page: its place, kicker, title and lead, and what the section shows. */
import { useI18n } from '@/composables/useI18n'
import type { StorySectionDef } from '@/services/landing/story'

defineProps<{ def: StorySectionDef }>()
const { t } = useI18n()
</script>

<style scoped>
.ssec { position: relative; z-index: 1; padding: 5.5rem 0 3.5rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.05); }
/* the page's one content edge (--story-edge, on the page's root) */
.ssec-inner { max-width: var(--story-edge, 1180px); margin: 0 auto; padding: 0 2rem; }
.ssec-head { max-width: 46rem; margin-bottom: 2.2rem; }
.ssec-kicker {
  display: flex; align-items: center; gap: 0.7rem; margin: 0 0 0.8rem;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; letter-spacing: 0.2em; text-transform: uppercase;
  color: var(--nc-primary-bright, var(--nc-primary));
}
/* small captions keep at least 4.5:1 on the page's #060810 (white at 0.5 is 5.3:1); the accent at full strength */
.ssec-index { color: rgba(255, 255, 255, 0.5); }
/* the hero's light Plex, a size down */
.ssec-title { margin: 0 0 0.8rem; font-size: clamp(1.6rem, 3vw, 2.4rem); font-weight: 300; line-height: 1.15; letter-spacing: -0.02em; color: #eef3f9; }
.ssec-lead { margin: 0; font-size: 1rem; line-height: 1.7; color: rgba(225, 232, 242, 0.72); }
@media (max-width: 900px) {
  .ssec { padding: 4rem 0 2.5rem; }
  .ssec-inner { padding: 0 1.25rem; }
}
</style>
