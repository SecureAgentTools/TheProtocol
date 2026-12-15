<template>
  <svg class="dlg" viewBox="0 0 16 16" aria-hidden="true" focusable="false"><path v-for="(d, i) in paths" :key="i" :d="d" /></svg>
</template>

<script setup lang="ts">
/** V0685 85-LC8: the Downloads page's line glyphs, drawn for it (no icon set): one stroke weight, the current colour. */
import { computed } from 'vue'

const GLYPHS = {
  kit: ['M2.5 5.2 8 2.5l5.5 2.7v5.6L8 13.5l-5.5-2.7Z', 'M2.5 5.2 8 7.9l5.5-2.7', 'M8 7.9v5.6'],
  images: ['M8 2.5 13.5 5 8 7.5 2.5 5Z', 'M2.5 8 8 10.5 13.5 8', 'M2.5 11 8 13.5 13.5 11'],
  file: ['M4 2.5h5l3 3v8H4Z', 'M9 2.5v3h3'],
  sdk: ['M6 3C4.6 3 4 3.7 4 5v1.3c0 .8-.5 1.2-1.3 1.2v1c.8 0 1.3.4 1.3 1.2V11c0 1.3.6 2 2 2', 'M10 3c1.4 0 2 .7 2 2v1.3c0 .8.5 1.2 1.3 1.2v1c-.8 0-1.3.4-1.3 1.2V11c0 1.3-.6 2-2 2'],
  tool: ['M2.5 3.5h11v9h-11Z', 'M5 6.5 7 8l-2 1.5', 'M8.5 10H11'],
  download: ['M8 2.5V10', 'M4.8 7.2 8 10.4l3.2-3.2', 'M3 13.2h10'],
  out: ['M6.5 3.5h6v6', 'M12.5 3.5 4 12'],
  doc: ['M4.5 2.5h7v11h-7Z', 'M6.5 5.5h3', 'M6.5 8h3', 'M6.5 10.5h2'],
  seal: ['M8 2 13 4v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4Z', 'M5.8 8l1.6 1.6 3-3.2'],
  copy: ['M5.5 5.5h7v7h-7Z', 'M3.5 10.5v-7h7'],
  done: ['M3.5 8.5 6.5 11.5l6-7'],
} as const

export type GlyphName = keyof typeof GLYPHS

const props = defineProps<{ name: GlyphName }>()
const paths = computed<readonly string[]>(() => GLYPHS[props.name] ?? [])
</script>

<style scoped>
.dlg { width: 1em; height: 1em; flex: 0 0 auto; fill: none; stroke: currentColor; stroke-width: 1.4; stroke-linecap: round; stroke-linejoin: round; }
</style>
