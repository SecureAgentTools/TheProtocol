<template>
  <StorySection :def="def">
    <div class="sarch" data-testid="story-arch">
      <div class="sarch-diagram" data-testid="story-arch-diagram">
        <ArchLoom :arch="arch" variant="story" :aria-title="t(ARCH_ARIA.key, ARCH_ARIA.text)" />
      </div>
      <div class="sarch-list" data-testid="story-arch-list">
        <section v-for="g in groups" :key="g.id" class="sarch-group" :class="{ 'sarch-group--audit': g.id === 'audit' }" :data-testid="`story-arch-group-${g.id}`">
          <h3 class="sarch-group-name">{{ g.label }}</h3>
          <p class="sarch-group-sub">{{ g.sub }}</p>
          <ul class="sarch-parts">
            <li v-for="p in g.parts" :key="p.id" class="sarch-part" :data-kind="p.kind" :data-testid="`story-arch-part-${p.id}`">
              <span class="sarch-glyph" aria-hidden="true"></span>
              <span class="sarch-part-label">{{ p.label }}</span>
              <span class="sarch-part-sub">{{ p.sub }}</span>
            </li>
          </ul>
        </section>
      </div>
    </div>
  </StorySection>
</template>

<script setup lang="ts">
/**
 * V0685 85-LC7: the architecture for organizations, between "how you check us" and "run your own": what an organization
 * runs on its own frame, how other organizations audit it, and the network between them (services/landing/architecture.ts,
 * every part with its rails). On a wide screen the blueprints' own canvas draws it, and its trace tells one act across the
 * whole drawing until every part and line is lit; on a narrow screen, and for a screen reader, the same groups are a list.
 */
import { computed } from 'vue'
import StorySection from './StorySection.vue'
import ArchLoom from '@/components/blueprints/ArchLoom.vue'
import { useI18n } from '@/composables/useI18n'
import { sectionById } from '@/services/landing/story'
import { ARCH_ARIA, archList, orgArchitecture } from '@/services/landing/architecture'

const def = sectionById('architecture')
const { t, locale } = useI18n()
// both read the locale, so a language change redraws them
const arch = computed(() => { void locale?.value; return orgArchitecture(t) })
const groups = computed(() => { void locale?.value; return archList(t) })
</script>

<style scoped>
.sarch { position: relative; }
/* the canvas from a width where its smallest line still reads (the canvas is drawn at about its own size or larger);
   below it the list */
.sarch-diagram { display: none; }
@media (min-width: 1100px) {
  .sarch-diagram { display: block; }
  .sarch-list { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); clip-path: inset(50%); white-space: nowrap; }
}
/* the canvas's own lines, drawn at least 4.5:1 on the page; the audit between organizations carries the accent */
.sarch :deep(.arch-zone-label) { fill: var(--nc-primary-bright, var(--nc-primary)); }
.sarch :deep(.arch-zone--external .arch-zone-label) { fill: #b4bfcc; }
.sarch :deep(.arch-zone-sub) { fill: #98a4b2; }
.sarch :deep(.arch-zone--fabric .arch-zone-box) { fill: rgba(var(--nc-primary-rgb), 0.05); stroke: rgba(var(--nc-primary-rgb), 0.5); }
.sarch :deep(.arch-node-sub) { fill: #98a4b2; }
.sarch :deep(.arch-edge-label) { fill: #98a4b2; opacity: 1; }
.sarch :deep(.arch-trace-btn) { color: var(--nc-primary-bright, var(--nc-primary)); }
.sarch :deep(.arch-caption-step) { color: var(--nc-primary-bright, var(--nc-primary)); }
.sarch :deep(.arch-caption-text) { color: #c3ccd7; }
/* under reduced motion the steps stand as a numbered list in the caption's face, size and contrast */
.sarch :deep(.arch-legend) { padding-left: 2rem; list-style: decimal; }
.sarch :deep(.arch-legend li) { font-family: 'IBM Plex Mono', 'Fira Code', monospace; font-size: 0.7rem; line-height: 1.75; color: #c3ccd7; }
.sarch :deep(.arch-legend li::marker) { color: var(--nc-primary-bright, var(--nc-primary)); font-weight: 800; }

/* the list: a hairline over each group, its parts in two columns already on a phone (the longest label, 16 characters of
   the mono face, fits a column's 140 px there), more as the width allows */
.sarch-list { display: flex; flex-direction: column; gap: 1.6rem; }
.sarch-group { padding-top: 0.9rem; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); }
.sarch-group--audit { padding-left: 0.9rem; border-left: 2px solid var(--nc-primary); border-top-color: var(--nc-primary); }
.sarch-group-name { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; font-weight: 600; letter-spacing: 0.16em; color: var(--nc-primary-bright, var(--nc-primary)); }
.sarch-group-sub { margin: 0.3rem 0 0.8rem; font-size: 0.78rem; color: rgba(225, 232, 242, 0.66); }
.sarch-parts { margin: 0; padding: 0; list-style: none; display: grid; grid-template-columns: repeat(auto-fill, minmax(min(9.5rem, 100%), 1fr)); gap: 0.7rem 1.4rem; }
.sarch-part { display: grid; grid-template-columns: 0.9rem 1fr; column-gap: 0.55rem; align-items: baseline; }
.sarch-glyph { grid-row: 1 / span 2; align-self: center; width: 0.5rem; height: 0.5rem; border: 1px solid var(--nc-primary); }
/* a gate is a diamond, a party outside the frame a dashed ring, as on the canvas */
.sarch-part[data-kind='gate'] .sarch-glyph { transform: rotate(45deg); }
.sarch-part[data-kind='external'] .sarch-glyph { border-radius: 50%; border-style: dashed; }
.sarch-part-label { font-family: 'IBM Plex Mono', monospace; font-size: 0.84rem; color: #e6ecf3; }
.sarch-part-sub { font-size: 0.74rem; color: rgba(225, 232, 242, 0.66); }
</style>
