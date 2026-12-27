<template>
  <!-- V0689 89-CP: the contracts of the reader: figures on top that filter, what waits for them first, a bar of parts per contract, search. -->
  <section class="cl" data-testid="contract-list">
    <header class="cl-head">
      <h1 class="cl-title">{{ t('contracts.list.title', 'Contracts') }}</h1>
      <RouterLink :to="to({ view: 'offers' })" class="cl-door" data-testid="cl-offers">{{ offers === null ? t('contracts.list.offers', 'Open offers') : tp('contracts.list.offersN', 'Open offers {n}', { n: offers }) }}</RouterLink>
      <RouterLink :to="to({ view: 'templates' })" class="cl-door" data-testid="cl-templates" data-tour="contracts-tab-templates">{{ t('contracts.list.templates', 'Templates') }}</RouterLink>
      <RouterLink :to="to({ view: 'new' })" class="cl-new" data-testid="cl-new">{{ t('contracts.list.new', 'New contract') }}</RouterLink>
    </header>

    <div class="cl-figures" role="group" :aria-label="t('contracts.list.figures', 'Figures')">
      <button v-for="g in [...GROUPS, 'all' as const]" :key="g" type="button" class="cl-figure" :class="{ on: show === g }"
              :aria-pressed="show === g" :data-testid="'cl-figure-' + g" @click="setShow(g)">
        <span class="cl-figure-word">{{ say(tp, GROUP_WORDS[g]) }}</span>
        <span class="cl-figure-n">{{ figures ? (g === 'all' ? total(figures) : figures[g].count) : '' }}</span>
        <span class="cl-figure-sum">{{ figures && g !== 'all' ? figureSum(g, figures[g], contractFormats.sum) : '' }}</span>
      </button>
    </div>

    <div class="cl-tools" data-tour="wd-filters">
      <input :value="q" type="search" class="cl-search" :placeholder="t('contracts.list.search', 'Search title, words or number')"
             :aria-label="t('contracts.list.search', 'Search title, words or number')" data-testid="cl-search" @input="typed(($event.target as HTMLInputElement).value)" />
      <select :value="role" class="cl-filter" :aria-label="t('contracts.list.filter', 'Filter')" data-testid="cl-filter" @change="setRole(($event.target as HTMLSelectElement).value)">
        <option value="">{{ t('contracts.list.bothSides', 'Both sides') }}</option>
        <option value="client">{{ t('contracts.list.iPay', 'I pay') }}</option>
        <option value="provider">{{ t('contracts.list.iWork', 'I work') }}</option>
      </select>
    </div>

    <p v-if="failed" class="cl-failed" role="status" data-testid="cl-failed">{{ readAt ? tp('contracts.read.stale', '{why} Shown: what was read {time}.', { why: failed, time: readAt }) : failed }}</p>
    <p v-if="loading && !figures" class="cl-note" data-testid="cl-loading">{{ t('common.loading', 'Loading…') }}</p>

    <ContractsEmpty v-else-if="figures && !total(figures) && !query && !role" :offers="offers" />
    <p v-else-if="figures && !shown.some(s => s.list.length)" class="cl-note" data-testid="cl-none">
      {{ query || role ? t('contracts.list.noneFound', 'No contract matches.') : t('contracts.list.noneHere', 'Nothing here.') }}
    </p>

    <div data-tour="wd-rows">
    <div v-for="s in shown" :key="s.group" class="cl-group" :data-testid="'cl-group-' + s.group">
      <template v-if="s.list.length">
        <h2 class="cl-group-title">{{ say(tp, GROUP_WORDS[s.group]) }}</h2>
        <ContractRow v-for="x in s.list" :key="x.c.id" :contract="x.c" :row="x.row" :selected="selected === x.c.id" @select="id => emit('select', id)" />
        <button v-if="show === 'all' && s.group === 'ended' && s.more" type="button" class="cl-more" data-testid="cl-all-ended" @click="setShow('ended')">
          {{ tp('contracts.list.allEnded', 'Show all {n} ended', { n: figures?.ended.count ?? 0 }) }}
        </button>
        <button v-else-if="s.more" type="button" class="cl-more" :disabled="loading" :data-testid="'cl-older-' + s.group" @click="older(s.group)">
          {{ t('contracts.list.older', 'Show older') }}
        </button>
      </template>
    </div>
    </div>

    <p v-if="readAt && !failed" class="cl-note" data-testid="cl-read">{{ tp('contracts.read.at', 'Read {time}', { time: readAt }) }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ContractRow from './ContractRow.vue'
import ContractsEmpty from './ContractsEmpty.vue'
import { useI18n } from '@/composables/useI18n'
import { useContractViewer, CONTRACT_POLL_MS } from '@/composables/useContract'
import { contractsV2Api } from '@/services/api/contractsV2'
import { refusalMessage } from '@/services/api/refusal'
import { appLocale } from '@/services/appLocale'
import { nameUnnamed } from '@/services/contracts/block'
import { contractFormats } from '@/services/contracts/formats'
import { GROUPS, GROUP_WORDS, figureSum, isGroup, ordered, total, type Figures } from '@/services/contracts/list'
import { rowOf, type ContractLike, type Group } from '@/services/contracts/next'
import { say } from '@/services/contracts/say'

defineProps<{ selected?: string | null }>()
const emit = defineEmits<{ (e: 'select', id: string): void }>()
const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const viewer = useContractViewer()

/** How many a group shows before "Show older" when every group is shown. */
const FIRST: Record<Group, number> = { yours: 100, running: 20, disputed: 10, ended: 5 }
const PAGE = 25

const one = (v: unknown) => (typeof v === 'string' ? v : '')
const show = computed<Group | 'all'>(() => (isGroup(route.query.show) ? route.query.show : 'all'))
const query = computed(() => one(route.query.q))
const role = computed<'' | 'client' | 'provider'>(() => (route.query.side === 'client' || route.query.side === 'provider' ? route.query.side : ''))
const q = ref(query.value)

const to = (extra: Record<string, string | undefined>) => {
  const next: Record<string, string> = {}
  for (const [k, v] of Object.entries({ ...route.query, item: undefined, ref: undefined, ...extra })) if (typeof v === 'string' && v) next[k] = v
  return { name: 'guild-tab', params: { tab: 'contracts' }, query: next }
}
const setShow = (g: Group | 'all') => router.replace(to({ show: g === 'all' ? undefined : g }))
const setRole = (v: string) => router.replace(to({ side: v || undefined }))
let typing: ReturnType<typeof setTimeout> | null = null
function typed(v: string) {
  q.value = v
  if (typing) clearTimeout(typing)
  typing = setTimeout(() => { void router.replace(to({ q: v.trim() || undefined })) }, 300)
}

interface Page { items: ContractLike[]; next: string | null }
const pages = ref<Partial<Record<Group, Page>>>({})
const figures = ref<Figures | null>(null)
const loading = ref(false)
const failed = ref('')
const readAt = ref('')
const offers = ref<number | null>(null)
const now = ref(Date.now())
let seq = 0

const wanted = computed<Group[]>(() => (show.value === 'all' ? GROUPS : [show.value]))
const sizeOf = (g: Group) => (show.value === 'all' ? FIRST[g] : PAGE)

async function fetchGroup(g: Group, limit: number, cursor?: string) {
  return contractsV2Api.ownedList({ state: g, limit, ...(cursor ? { cursor } : {}), ...(query.value ? { q: query.value } : {}), ...(role.value ? { role: role.value } : {}) })
}

/** Reads the first page of every group that is shown. A later read keeps what was paged in, by asking for as much again. */
async function load(again = false) {
  const mine = ++seq
  loading.value = true
  if (!again) { pages.value = {}; figures.value = null; failed.value = '' }
  try {
    const groups = wanted.value
    const answers = await Promise.all(groups.map(g => fetchGroup(g, Math.min(100, Math.max(sizeOf(g), pages.value[g]?.items.length || 0)))))
    if (mine !== seq) return
    pages.value = Object.fromEntries(groups.map((g, i) => [g, { items: answers[i].items as unknown as ContractLike[], next: answers[i].next_cursor }]))
    figures.value = answers[0].figures
    failed.value = ''
    now.value = Date.now()
    readAt.value = new Date(now.value).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' })
  } catch (e: any) {
    if (mine !== seq) return
    failed.value = refusalMessage(e, t('contracts.list.failed', 'The contracts could not be read; try again.'))
  } finally {
    if (mine === seq) loading.value = false
  }
}

async function older(g: Group) {
  const at = pages.value[g]
  if (!at?.next || loading.value) return
  const mine = seq
  loading.value = true
  try {
    const out = await fetchGroup(g, PAGE, at.next)
    if (mine !== seq) return
    const have = new Set(at.items.map(c => c.id))
    pages.value = { ...pages.value, [g]: { items: [...at.items, ...(out.items as unknown as ContractLike[]).filter(c => !have.has(c.id))], next: out.next_cursor } }
  } catch (e: any) {
    if (mine === seq) failed.value = refusalMessage(e, t('contracts.list.failed', 'The contracts could not be read; try again.'))
  } finally {
    if (mine === seq) loading.value = false
  }
}

const shown = computed(() => wanted.value.map(group => {
  const unnamed = t('guildDesk.party.unnamed', 'an agent with no name')
  const list = (pages.value[group]?.items || []).map(raw => {
    const c = nameUnnamed(raw, unnamed)
    // the reader's parties of this row count as theirs, the treasury of their organization too
    const parties = Object.fromEntries((raw.my_parties || []).map(m => [m.agent_did, m.organization_name || m.name || m.agent_did]))
    return { c, row: rowOf(c, { ...viewer.value, mine: { ...parties, ...viewer.value.mine } }, contractFormats, now.value) }
  })
  return { group, list: ordered(group, list), more: !!pages.value[group]?.next }
}))

async function countOffers() {
  try {
    const out = await contractsV2Api.listOpenOffers({ limit: 50 })
    offers.value = out.next_cursor ? null : out.items.length
  } catch { offers.value = null }
}

let timer: ReturnType<typeof setInterval> | null = null
const onVisible = () => { if (document.visibilityState !== 'hidden' && !loading.value) void load(true) }
onMounted(() => {
  void countOffers()
  timer = setInterval(onVisible, CONTRACT_POLL_MS)
  document.addEventListener('visibilitychange', onVisible)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
  if (typing) clearTimeout(typing)
  document.removeEventListener('visibilitychange', onVisible)
})
watch([show, query, role], () => { if (q.value.trim() !== query.value) q.value = query.value; void load() }, { immediate: true })
defineExpose({ reload: () => load(true) })
</script>

<style scoped>
.cl { font-family: 'IBM Plex Sans', system-ui, sans-serif; container: contracts / inline-size; display: flex; flex-direction: column; gap: 10px; min-width: 0; font-size: 14px; }
.cl-head { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.cl-title { margin: 0; font-size: 1.3rem; margin-right: auto; }
.cl-door { color: inherit; }
.cl-new { color: var(--nc-primary, #00d2d2); border: 1px solid currentColor; border-radius: 4px; padding: 5px 14px; text-decoration: none; font-weight: 600; }
.cl-figures { display: flex; gap: 6px; flex-wrap: wrap; }
.cl-figure { flex: 1 1 110px; display: flex; flex-direction: column; align-items: flex-start; gap: 2px; background: transparent; color: inherit; font: inherit; border: 1px solid var(--border-color, rgba(128,128,128,.3)); border-radius: 4px; padding: 8px 10px; cursor: pointer; text-align: left; }
.cl-figure.on { border-color: var(--nc-primary, #00d2d2); box-shadow: inset 0 -2px 0 var(--nc-primary, #00d2d2); }
.cl-figure-word { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--nc-text-muted, inherit); }
.cl-figure-n { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 1.4rem; line-height: 1.1; font-variant-numeric: tabular-nums; min-height: 1.5rem; }
.cl-figure-sum { font-size: .8rem; color: var(--nc-text-muted, inherit); min-height: 1em; overflow-wrap: anywhere; }
.cl-tools { display: flex; gap: 8px; flex-wrap: wrap; }
.cl-search { flex: 1 1 220px; }
.cl-search, .cl-filter { background: transparent; color: inherit; font: inherit; border: 1px solid var(--border-color, rgba(128,128,128,.4)); border-radius: 4px; padding: 6px 8px; }
.cl-group-title { font-family: 'IBM Plex Mono', ui-monospace, monospace; margin: 8px 0 0; font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--nc-text-muted, inherit); }
.cl-group { display: flex; flex-direction: column; }
.cl-more { align-self: flex-start; background: transparent; border: 0; padding: 8px 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
.cl-note { margin: 0; color: var(--nc-text-muted, inherit); }
.cl-failed { margin: 0; color: var(--nc-warning, #d98a2b); }
@container contracts (max-width: 559px) {
  .cl-figures { display: grid; grid-template-columns: 1fr 1fr; }
  .cl-figure:last-child { grid-column: 1 / -1; }
}
</style>
