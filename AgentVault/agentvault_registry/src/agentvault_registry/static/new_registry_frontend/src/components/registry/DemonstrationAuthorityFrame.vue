<!--
  V0679 79-JP: a demonstration authority, framed as one. Whatever rests on an authority whose claim the network's genesis signed as a demonstration
  (V0674 74-DM) is drawn inside this caution frame, with DEMONSTRATION AUTHORITY on the frame itself and one sentence that says what it is not, on the
  registry card modal and on the authority's own page. It is the frame for a demonstration authority only; a real authority is never drawn in it.
-->
<template>
  <div class="daf" role="group" :aria-label="legend" data-testid="demo-authority-frame">
    <span class="daf-legend" aria-hidden="true" data-testid="demo-authority-legend">{{ legend }}</span>
    <div class="daf-body">
      <slot />
      <p class="daf-note" data-testid="demo-authority-note">{{ note || defaultNote }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'

defineProps<{
  /** the caller's own sentence about what rests on the authority; the frame's legend stays */
  note?: string
}>()

const { t } = useI18n()
const legend = t('demoAuthority.legend', 'DEMONSTRATION AUTHORITY')
const defaultNote = t('demoAuthority.note', 'A demonstration authority, not a real regulator: what it issues is for demonstration only and authorizes nothing.')
</script>

<style scoped>
/* a caution frame: amber and near-black stripes as the border, the legend set on the frame itself */
.daf {
  position: relative;
  margin-top: 11px;
  padding: 4px;
  border-radius: 9px;
  background: repeating-linear-gradient(-45deg, #f2c230 0 8px, #17140b 8px 16px);
}
.daf-legend {
  position: absolute;
  top: -11px;
  left: 12px;
  z-index: 1;
  padding: 1px 8px;
  border-radius: 3px;
  background: #f2c230;
  color: #15130c;
  font-size: 0.66rem;
  font-weight: 600;
  letter-spacing: 0.16em;
  line-height: 1.5;
  white-space: nowrap;
}
.daf-body {
  border-radius: 7px;
  padding: 14px 12px 10px;
  background: #121218;
}
.daf-note {
  margin: 8px 0 0;
  font-size: 0.78rem;
  line-height: 1.45;
  color: #f2d27a;
}
</style>
