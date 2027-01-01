<template>
  <nav ref="el" class="mt" :class="{ 'fade-l': fade.left, 'fade-r': fade.right }" :aria-label="t('memory.title', 'Memory')" data-testid="memory-tabs">
    <RouterLink v-for="x in items" :key="x.name" :to="{ name: x.name }" class="mt-a" :class="{ on: current === x.name }"
                :aria-current="current === x.name ? 'page' : undefined" :data-testid="`memory-tab-${x.name}`">{{ x.label }}</RouterLink>
  </nav>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { edgeFade } from '@/services/migrate/tabsFade'
import { useI18n } from '@/composables/useI18n'

const props = defineProps<{ current: string }>()
const { t } = useI18n()
// a row that scrolls says so: it fades at the edge that is cut off, and the chosen tab is kept in view
const el = ref<HTMLElement | null>(null)
const fade = reactive({ left: false, right: false })
const measure = () => { const e = el.value; if (!e) return; const f = edgeFade(e.scrollLeft, e.clientWidth, e.scrollWidth); fade.left = f.left; fade.right = f.right }
const show = () => { el.value?.querySelector('[aria-current="page"]')?.scrollIntoView?.({ inline: 'center', block: 'nearest' }); measure() }
let ro: ResizeObserver | null = null
onMounted(() => {
  show()
  el.value?.addEventListener('scroll', measure, { passive: true })
  if (typeof ResizeObserver !== 'undefined' && el.value) { ro = new ResizeObserver(measure); ro.observe(el.value) }
})
onBeforeUnmount(() => { el.value?.removeEventListener('scroll', measure); ro?.disconnect() })
watch(() => props.current, () => nextTick(show))
const items = computed(() => [
  { name: 'memory', label: t('memory.tabs.lanes', 'Lanes') },
  { name: 'memory-rights', label: t('memory.tabs.rights', 'Rights') },
  { name: 'memory-who', label: t('memory.tabs.who', 'Who says yes') },
  { name: 'memory-unopened', label: t('memory.tabs.unopened', 'Not opened') },
  { name: 'memory-back', label: t('memory.tabs.back', 'Take back') },
])
</script>

<style scoped>
.mt { display: flex; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: none; gap: 4px; margin: 0.35rem 0 0.9rem; border-bottom: 1px solid var(--nc-border); }
.mt::-webkit-scrollbar { display: none; }
.mt-a { display: inline-flex; flex: none; align-items: center; min-height: 40px; padding: 0 0.75rem; border-bottom: 2px solid transparent; color: var(--nc-text-secondary); font-size: 0.82rem; white-space: nowrap; text-decoration: none; }
.mt-a:hover { color: var(--nc-text-primary); }
.mt-a.on { color: var(--nc-primary); border-bottom-color: var(--nc-primary); }
.mt.fade-r { -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 36px), transparent); mask-image: linear-gradient(to right, #000 calc(100% - 36px), transparent); }
.mt.fade-l { -webkit-mask-image: linear-gradient(to left, #000 calc(100% - 36px), transparent); mask-image: linear-gradient(to left, #000 calc(100% - 36px), transparent); }
.mt.fade-l.fade-r { -webkit-mask-image: linear-gradient(to right, transparent, #000 36px, #000 calc(100% - 36px), transparent); mask-image: linear-gradient(to right, transparent, #000 36px, #000 calc(100% - 36px), transparent); }
@media (max-width: 640px) { .mt-a { min-height: 44px; } }
</style>
