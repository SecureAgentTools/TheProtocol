<template>
  <div v-if="served" class="mb-3 disc-filter-group pf" data-testid="disc-physical-filters">
    <!-- V0683 83-PB: discovery's filters for the physical profile extension. They render only where the frame serves the
         extension (the registry reads the physical_* parameters only there); the options are the registry's own facets of
         the page's population (facets.physical), each a value its owner declares. -->
    <h4 class="pf-h">
      <svg class="pf-glyph" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 12.5h9V6.5H6.5L4.5 9H2z M11 12.5V3.5" /></svg>
      {{ t('physicalCard.filters.title', 'Machines') }}
      <span v-if="facets" class="pf-count">{{ facets.total }}</span>
    </h4>
    <label class="pf-row">
      <input type="checkbox" :checked="modelValue.only" data-testid="pf-only" @change="set('only', ($event.target as HTMLInputElement).checked)" />
      <span>{{ t('physicalCard.filters.only', 'Only machines with a physical profile') }}</span>
    </label>
    <label v-for="sel in selects" :key="sel.key" class="pf-field">
      <span class="pf-label">{{ sel.label }}</span>
      <select class="pf-select" :value="modelValue[sel.key]" :data-testid="'pf-' + sel.key" @change="set(sel.key, ($event.target as HTMLSelectElement).value)">
        <option value="">{{ t('physicalCard.filters.any', 'Any') }}</option>
        <option v-for="o in sel.options" :key="o.name" :value="o.name">{{ o.label }} ({{ o.count }})</option>
      </select>
    </label>
    <label class="pf-field">
      <span class="pf-label">{{ t('physicalCard.filters.minPayload', 'Declared payload of at least (kg)') }}</span>
      <input class="pf-select" type="text" inputmode="decimal" :value="modelValue.min_payload_kg"
             :placeholder="facets?.max_payload_kg ? tp('physicalCard.filters.maxHere', 'up to {n} here', { n: facets.max_payload_kg }) : ''"
             data-testid="pf-min_payload_kg" @change="set('min_payload_kg', ($event.target as HTMLInputElement).value)" />
    </label>
    <label class="pf-row">
      <input type="checkbox" :checked="modelValue.safe_park" data-testid="pf-safe_park" @change="set('safe_park', ($event.target as HTMLInputElement).checked)" />
      <span>{{ t('physicalCard.filters.safePark', 'It can be asked to park') }}<span v-if="facets" class="pf-n"> ({{ facets.safe_park }})</span></span>
    </label>
    <label class="pf-row">
      <input type="checkbox" :checked="modelValue.anchored" data-testid="pf-anchored" @change="set('anchored', ($event.target as HTMLInputElement).checked)" />
      <span>{{ t('physicalCard.filters.anchored', 'Anchored evidence in the last day') }}</span>
    </label>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { usePhysicalProfiles } from '@/composables/usePhysicalProfiles'
import { useI18n } from '@/composables/useI18n'
import type { FacetCount } from '@/services/quantum/quantumCard'
import type { PhysicalDiscoverFacets, PhysicalFilters } from '@/services/physical/physicalCard'

const props = defineProps<{ modelValue: PhysicalFilters; facets: PhysicalDiscoverFacets | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: PhysicalFilters): void; (e: 'change'): void }>()

const { t, tp } = useI18n()
const { served } = usePhysicalProfiles()

type Key = 'kinematic_class' | 'site' | 'zone' | 'jurisdiction'

function set(key: keyof PhysicalFilters, value: string | boolean) {
  emit('update:modelValue', { ...props.modelValue, [key]: value } as PhysicalFilters)
  emit('change')
}

function opts(rows: FacetCount[] | undefined, chosen: string, label: (n: string) => string) {
  const list = (rows || []).map((r) => ({ name: r.name, count: r.count, label: label(r.name) }))
  if (chosen && !list.some((o) => o.name === chosen)) list.push({ name: chosen, count: 0, label: label(chosen) })
  return list
}

const selects = computed<Array<{ key: Key; label: string; options: Array<{ name: string; count: number; label: string }> }>>(() => {
  const f = props.facets
  const v = props.modelValue
  const same = (n: string) => n
  return [
    { key: 'kinematic_class', label: t('physicalCard.filters.kind', 'Kind of machine'), options: opts(f?.kinematic_classes, v.kinematic_class, same) },
    { key: 'site', label: t('physicalCard.filters.site', 'Site'), options: opts(f?.sites, v.site, same) },
    { key: 'zone', label: t('physicalCard.filters.zone', 'Zone'), options: opts(f?.zones, v.zone, same) },
    { key: 'jurisdiction', label: t('physicalCard.filters.jurisdiction', 'Jurisdiction'), options: opts(f?.jurisdictions, v.jurisdiction, same) },
  ]
})
</script>

<style scoped>
.pf { font-weight: 300; }
.pf-h { display: flex; align-items: center; gap: 6px; color: #efc98a; font-size: 12px; font-weight: 500; margin: 0 0 6px; }
.pf-glyph { width: 13px; height: 13px; fill: none; stroke: #efc98a; stroke-width: 1; stroke-linejoin: round; }
.pf-count { color: #b4c0d0; font-size: 11px; font-weight: 400; margin-left: auto; }
.pf-row { display: flex; align-items: center; gap: 6px; color: #dfe7f1; font-size: 12px; margin-bottom: 6px; cursor: pointer; }
.pf-n { color: #b4c0d0; }
.pf-field { display: grid; gap: 2px; margin-bottom: 6px; }
.pf-label { color: #b4c0d0; font-size: 11px; }
.pf-select { width: 100%; color: #e8eef6; background: #0a0e1a; border: 1px solid rgba(201, 211, 224, 0.28); border-radius: 2px; font-size: 12px; padding: 3px 6px; }
.pf-select:focus-visible { outline: 1px solid #efc98a; outline-offset: 1px; }
</style>
