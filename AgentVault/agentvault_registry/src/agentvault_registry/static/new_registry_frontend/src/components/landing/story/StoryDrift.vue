<template>
  <a
    class="sdrift"
    data-testid="story-drift"
    :data-state="reading.state"
    :href="safeExternalUrl(AUDITOR_URL)"
    target="_blank"
    rel="noopener"
    :title="label"
    :aria-label="label"
  >
    <span class="sdrift-fig">
      <span class="sdrift-val" data-testid="story-drift-value">{{ reading.value }}</span>
      <svg class="sdrift-hint" width="9" height="9" viewBox="0 0 12 12" fill="none" aria-hidden="true" data-testid="story-drift-hint">
        <path d="M3.5 8.5 8.5 3.5M4.5 3.5h4v4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </span>
    <span class="sdrift-label" aria-hidden="true">
      <span class="sdrift-label-rest" data-testid="story-drift-label">{{ t('landingStory.stats.drift', 'Supply drift') }}</span>
      <span class="sdrift-label-go" data-testid="story-drift-go">{{ t('landingStory.drift.go', 'Public auditor') }}</span>
    </span>
  </a>
</template>

<script setup lang="ts">
/**
 * V0685 85-LC2: the supply drift as a quiet door to the public auditor: a fourth figure in the stats row, in the figures'
 * own type and with its own label under it, no pill and no box. A faint arrow is the only hint that it opens something;
 * on hover and on keyboard focus the figure lights up and its label names the public auditor. It says the drift its
 * source read ("Δ 0" only when the source read exactly zero, the number when it read another), a dash while the source
 * has not answered, and keeps the time of the check in its title.
 */
import { computed, unref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { AUDITOR_URL, driftReading, type SupplyDrift } from '@/services/landing/story'
import { safeExternalUrl } from '@/utils/safeUrl'

const props = defineProps<{ drift: SupplyDrift | null }>()

const DASH = '–'
const { t, tp, locale } = useI18n()

const reading = computed(() => driftReading(props.drift, String(unref(locale) || 'en'), DASH))

/** The control's title and accessible name: the drift and when it was checked, then where it leads. */
const label = computed(() => {
  const r = reading.value
  const name = t('landingStory.stats.drift', 'Supply drift')
  const open = t('landingStory.drift.open', 'Opens the public auditor in a new tab')
  if (r.number === null) return `${name}: ${t('landingStory.drift.wait', 'not read yet')} · ${open}`
  const at = r.checkedAt ? ` · ${tp('landingStory.stats.checked', 'checked {time} UTC', { time: r.checkedAt })}` : ''
  return `${name} ${r.number}${at} · ${open}`
})
</script>

<style scoped>
/* the figure: the stats' number over the stats' label, the same type and the same gap as the other three cells */
.sdrift { display: inline-flex; flex-direction: column; align-items: flex-start; gap: 0.3rem; color: inherit; text-decoration: none; cursor: pointer; }
.sdrift-fig { display: inline-flex; align-items: flex-start; gap: 0.2rem; }
.sdrift-val {
  font-family: 'IBM Plex Mono', monospace; font-size: 1.45rem; white-space: nowrap;
  color: var(--nc-primary-bright, var(--nc-primary)); text-shadow: 0 0 18px rgba(var(--nc-primary-rgb), 0.35);
  transition: color 0.25s, text-shadow 0.25s;
}
/* the only hint that the figure opens something */
.sdrift-hint { flex: none; margin-top: 0.2rem; color: var(--nc-primary); opacity: 0.3; transition: opacity 0.25s, transform 0.25s; }
/* the label and, in the same place, where the door leads: the cell keeps the wider of the two, so nothing moves on hover */
.sdrift-label { display: grid; font-family: 'IBM Plex Mono', monospace; font-size: 0.58rem; letter-spacing: 0.14em; text-transform: uppercase; }
.sdrift-label > span { grid-area: 1 / 1; white-space: nowrap; transition: opacity 0.25s; }
.sdrift-label-rest { color: rgba(255, 255, 255, 0.5); }
.sdrift-label-go { color: var(--nc-primary-bright, var(--nc-primary)); opacity: 0; }
/* hover and keyboard focus: the figure lights up and names the public auditor */
.sdrift:hover .sdrift-val, .sdrift:focus-visible .sdrift-val { color: #fff; text-shadow: 0 0 2px rgba(var(--nc-primary-rgb), 0.9), 0 0 22px rgba(var(--nc-primary-rgb), 0.85); }
.sdrift:hover .sdrift-hint, .sdrift:focus-visible .sdrift-hint { opacity: 1; transform: translate(1px, -1px); }
.sdrift:hover .sdrift-label-rest, .sdrift:focus-visible .sdrift-label-rest { opacity: 0; }
.sdrift:hover .sdrift-label-go, .sdrift:focus-visible .sdrift-label-go { opacity: 1; }
/* a keyboard user sees where the focus is; a mouse click never draws the ring */
.sdrift:focus { outline: none; }
.sdrift:focus-visible { outline: 1px solid var(--nc-primary); outline-offset: 5px; }
@media (prefers-reduced-motion: reduce) {
  .sdrift-val, .sdrift-hint, .sdrift-label > span { transition: none; }
  .sdrift:hover .sdrift-hint, .sdrift:focus-visible .sdrift-hint { transform: none; }
}
</style>
