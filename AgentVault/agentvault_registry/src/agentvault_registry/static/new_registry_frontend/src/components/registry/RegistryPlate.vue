<template>
  <!-- V0677 77-KP: the plate. Drawn only from what verified in this browser (services/registryCard/plate.ts); a demonstration
       says so; never the word "official": a certificate is the authority's statement, not this console's. -->
  <div v-if="plates.length || frame" class="rpl" :class="{ 'rpl--compact': compact }" data-testid="registry-plate">
    <!-- V0680 80-MP: one line per regulator (regulatorLines), not one per certificate -->
    <div v-for="(p, i) in lines" :key="i" class="rpl-plate" data-testid="rpl-regulated" :data-demo="p.demonstration ? '1' : '0'"
         :data-certificates="p.certificates"
         :title="p.certificates > 1 ? tp('registryPlate.certificates', '{n} certificates from this regulator', { n: p.certificates }) : undefined">
      <span class="rpl-label">{{ t('registryPlate.regulatedBy', 'Regulated by') }}</span>
      <span class="rpl-who">{{ p.authority }}</span>
      <span v-if="p.scopes.length" class="rpl-scope">{{ p.scopes.join(', ') }}</span>
      <span v-if="p.expiresAt && !compact" class="rpl-until">{{ tp('registryPlate.until', 'until {date}', { date: day(p.expiresAt) }) }}</span>
      <span v-if="p.demonstration" class="rpl-demo" data-testid="rpl-demo">{{ t('registryPlate.demonstration', 'DEMONSTRATION') }}</span>
    </div>
    <div v-if="frame" class="rpl-plate" data-testid="rpl-regulator-frame" :data-demo="frame.demonstration ? '1' : '0'">
      <span class="rpl-label">{{ t('registryPlate.regulatorFrame', 'Regulator frame') }}</span>
      <span class="rpl-who">{{ frame.authority }}</span>
      <span v-if="frame.jurisdictions.length || frame.domains.length" class="rpl-scope">{{ [frame.jurisdictions.join(', '), frame.domains.join(', ')].filter(Boolean).join(' · ') }}</span>
      <span v-if="frame.demonstration" class="rpl-demo" data-testid="rpl-demo">{{ t('registryPlate.demonstration', 'DEMONSTRATION') }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { computed } from 'vue'
import { regulatorLines, type RegulatedPlate, type RegulatorFramePlate } from '@/services/registryCard/plate'

const props = withDefaults(defineProps<{ plates: RegulatedPlate[], frame?: RegulatorFramePlate | null, compact?: boolean }>(), { frame: null, compact: false })
const lines = computed(() => regulatorLines(props.plates))
const { t, tp } = useI18n()
function day(iso: string): string {
  try { return new Date(iso).toLocaleDateString(appLocale()) } catch { return iso.slice(0, 10) }
}
</script>

<style scoped>
.rpl { display: flex; flex-direction: column; gap: 4px; margin-top: 6px; }
.rpl-plate { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; font-size: 12px; padding: 4px 8px; border: 1px solid var(--nc-border, rgba(255,255,255,0.15)); border-radius: 4px; }
.rpl--compact .rpl-plate { font-size: 11px; padding: 2px 6px; }
.rpl-label { text-transform: uppercase; letter-spacing: 0.05em; font-size: 10px; color: var(--nc-text-muted, #8a93a6); }
.rpl-who { font-weight: 600; color: var(--nc-text-primary, #e6ebf5); }
.rpl-scope, .rpl-until { color: var(--nc-text-secondary, #b8c0d0); }
.rpl-demo { font-weight: 700; letter-spacing: 0.06em; font-size: 10px; color: var(--nc-warning, #f59e0b); border: 1px solid currentColor; border-radius: 3px; padding: 0 4px; }
</style>
