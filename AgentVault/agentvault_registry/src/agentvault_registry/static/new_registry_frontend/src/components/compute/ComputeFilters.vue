<template>
  <div v-if="served" class="mb-3 disc-filter-group cf" data-testid="disc-compute-filters">
    <!-- V0683 83-PB: discovery's filters for the compute workload extension, only where the frame serves it; the options
         are the registry's facets of the page's population (facets.compute), each a value its owner declares. -->
    <h4 class="cf-h">
      <svg class="cf-glyph" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4h8v8H4z M6 4V2 M10 4V2 M6 12v2 M10 12v2" /></svg>
      {{ t('computeCard.filters.title', 'Compute workloads') }}
      <span v-if="facets" class="cf-count">{{ facets.total }}</span>
    </h4>
    <label class="cf-row">
      <input type="checkbox" :checked="modelValue.only" data-testid="cf-only" @change="set('only', ($event.target as HTMLInputElement).checked)" />
      <span>{{ t('computeCard.filters.only', 'Only agents with the compute extension') }}</span>
    </label>
    <label v-for="sel in selects" :key="sel.key" class="cf-field">
      <span class="cf-label">{{ sel.label }}</span>
      <select class="cf-select" :value="modelValue[sel.key]" :data-testid="'cf-' + sel.key" @change="set(sel.key, ($event.target as HTMLSelectElement).value)">
        <option value="">{{ t('computeCard.filters.any', 'Any') }}</option>
        <option v-for="o in sel.options" :key="o.name" :value="o.name">{{ o.name }} ({{ o.count }})</option>
      </select>
    </label>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useComputeWorkloads } from '@/composables/useComputeWorkloads'
import { useI18n } from '@/composables/useI18n'
import type { FacetCount } from '@/services/quantum/quantumCard'
import type { ComputeDiscoverFacets, ComputeFilters } from '@/services/compute/computeCard'

const props = defineProps<{ modelValue: ComputeFilters; facets: ComputeDiscoverFacets | null }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: ComputeFilters): void; (e: 'change'): void }>()

const { t } = useI18n()
const { served } = useComputeWorkloads()

type Key = 'role' | 'hardware_class' | 'format'

function set(key: keyof ComputeFilters, value: string | boolean) {
  emit('update:modelValue', { ...props.modelValue, [key]: value } as ComputeFilters)
  emit('change')
}

function opts(rows: FacetCount[] | undefined, chosen: string) {
  const list = (rows || []).map((r) => ({ name: r.name, count: r.count }))
  if (chosen && !list.some((o) => o.name === chosen)) list.push({ name: chosen, count: 0 })
  return list
}

const selects = computed<Array<{ key: Key; label: string; options: Array<{ name: string; count: number }> }>>(() => {
  const f = props.facets
  const v = props.modelValue
  return [
    { key: 'hardware_class', label: t('computeCard.filters.hardware', 'Hardware'), options: opts(f?.hardware_classes, v.hardware_class) },
    { key: 'format', label: t('computeCard.filters.format', 'Number format'), options: opts(f?.formats, v.format) },
    { key: 'role', label: t('computeCard.filters.role', 'Role'), options: opts(f?.roles, v.role) },
  ]
})
</script>

<style scoped>
.cf { font-weight: 300; }
.cf-h { display: flex; align-items: center; gap: 6px; color: #8fd3c7; font-size: 12px; font-weight: 500; margin: 0 0 6px; }
.cf-glyph { width: 13px; height: 13px; fill: none; stroke: #8fd3c7; stroke-width: 1; stroke-linejoin: round; }
.cf-count { color: #b4c0d0; font-size: 11px; font-weight: 400; margin-left: auto; }
.cf-row { display: flex; align-items: center; gap: 6px; color: #dfe7f1; font-size: 12px; margin-bottom: 6px; cursor: pointer; }
.cf-field { display: grid; gap: 2px; margin-bottom: 6px; }
.cf-label { color: #b4c0d0; font-size: 11px; }
.cf-select { width: 100%; color: #e8eef6; background: #0a0e1a; border: 1px solid rgba(201, 211, 224, 0.28); border-radius: 2px; font-size: 12px; padding: 3px 6px; }
.cf-select:focus-visible { outline: 1px solid #8fd3c7; outline-offset: 1px; }
</style>
