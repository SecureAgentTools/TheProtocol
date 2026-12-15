<template>
  <article class="scap" :data-testid="`story-card-${card.id}`">
    <h3 class="scap-title">{{ t(card.titleKey, card.title) }}</h3>
    <p class="scap-body">{{ t(card.bodyKey, card.body) }}</p>
    <slot />
    <p v-for="l in card.lines" :key="l.id" class="scap-line" :data-testid="`story-card-${card.id}-${l.id}`">{{ t(l.key, l.text) }}</p>
    <RouterLink v-if="card.door && card.door.to" :to="card.door.to" class="scap-door" :data-testid="`story-card-${card.id}-door`">
      {{ t(card.door.labelKey, card.door.label) }} <span aria-hidden="true">&rarr;</span>
    </RouterLink>
  </article>
</template>

<script setup lang="ts">
/** V0685 85-LB3: one capability card of the story landing page: its title, what it does, its own lines (each already
 *  gated by services/landing/capabilities.ts), what the section adds (the slot) and its door. */
import { useI18n } from '@/composables/useI18n'
import type { CapabilityCard } from '@/services/landing/capabilities'

defineProps<{ card: CapabilityCard }>()
const { t } = useI18n()
</script>

<style scoped>
/* a hairline over each card, no box */
.scap { display: flex; flex-direction: column; gap: 0.6rem; padding: 1.1rem 0 0; border-top: 1px solid rgba(var(--nc-primary-rgb), 0.24); }
.scap-title { margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 0.78rem; font-weight: 500; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); }
.scap-body { margin: 0; font-size: 0.9rem; line-height: 1.6; color: rgba(225, 232, 242, 0.82); }
.scap-line { margin: 0; font-size: 0.82rem; line-height: 1.55; color: rgba(225, 232, 242, 0.66); }
.scap-door { margin-top: auto; padding-top: 0.3rem; font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; letter-spacing: 0.12em; text-transform: uppercase; color: var(--nc-primary-bright, var(--nc-primary)); text-decoration: none; }
.scap-door:hover { text-decoration: underline; }
</style>
