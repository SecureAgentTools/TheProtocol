<template>
  <!-- V0689 89-CP: the Contracts tab of the desk. Wide: the list and beside it the chosen contract. Narrower: the list, and a press
       opens the contract's page. The desk's own width decides, not the window's. -->
  <div ref="root" class="cd" :class="{ wide }" data-testid="contracts-desk">
    <ContractList ref="list" class="cd-list" :selected="wide ? openId : null" @select="open" />
    <aside v-if="wide" class="cd-pane" :aria-label="t('contracts.pane.aria', 'The chosen contract')" data-testid="contracts-pane" data-tour="wd-pane">
      <p v-if="!openId" class="cd-note">{{ t('contracts.pane.pick', 'Choose a contract to see it here.') }}</p>
      <ContractPane v-else :key="openId" :id="openId" @changed="list?.reload()" />
    </aside>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ContractList from './ContractList.vue'
import ContractPane from './ContractPane.vue'
import { useI18n } from '@/composables/useI18n'
import { getWorkItem } from '@/services/api/workItems'
import { isGroup } from '@/services/contracts/list'

/** From this width of the desk the chosen contract stands beside the list. */
const WIDE = 1040

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()

const root = ref<HTMLElement | null>(null)
const width = ref(0)
const wide = computed(() => width.value >= WIDE)

/** The contract the address names: a work item's key, or an id or reference of an older link (a chat card's, a dispute's). */
const named = computed(() => (typeof route.query.item === 'string' ? route.query.item : ''))
const openId = ref<string | null>(null)
watch(named, async item => {
  if (!item) { openId.value = null; return }
  const keyed = /^(?:contract|replica):(.+)$/.exec(item)
  if (keyed) { openId.value = keyed[1]; return }
  try {
    const found = (await getWorkItem(item)).item
    if (named.value === item) openId.value = found.contract_id || item
  } catch {
    if (named.value === item) openId.value = item      // the contract read says what it is
  }
}, { immediate: true })

const list = ref<InstanceType<typeof ContractList> | null>(null)

const page = (id: string) => ({ name: 'guild-contract', params: { id }, query: isGroup(route.query.show) ? { show: route.query.show } : {} })
function open(id: string) {
  if (wide.value) void router.replace({ name: route.name as string, params: route.params, query: { ...route.query, item: `contract:${id}` } })
  else void router.push(page(id))
}
/* a link that names a contract, opened in a narrow window, lands on the contract's page */
watch([openId, width], () => {
  if (width.value && !wide.value && openId.value) void router.replace(page(openId.value))
})

let observer: ResizeObserver | null = null
onMounted(() => {
  if (!root.value) return
  width.value = root.value.clientWidth
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(entries => { width.value = Math.round(entries[0].contentRect.width) })
    observer.observe(root.value)
  }
})
onUnmounted(() => observer?.disconnect())
</script>

<style scoped>
.cd { min-width: 0; }
.cd.wide { display: grid; grid-template-columns: minmax(560px, 1fr) 432px; gap: 20px; align-items: start; }
.cd-list { min-width: 0; }
.cd-pane { position: sticky; top: 8px; max-height: calc(100vh - 96px); overflow-y: auto; border-left: 1px solid var(--border-color, rgba(128,128,128,.25)); padding-left: 16px; min-width: 0; }
.cd-note { margin: 0; color: var(--nc-text-muted, inherit); font-family: 'IBM Plex Sans', system-ui, sans-serif; font-size: 14px; }
</style>
