<script setup lang="ts">
// Administration > Files (V0686 86-FX): every file uploaded to this registry, who uploaded it, where it lives and the storage
// it takes. Two reads (services/api/adminFiles.ts): the summary draws the storage, the disk against the rows, the top
// uploaders, 30 days of use, the quotas and the tree (kind, then uploader, then room or organization); the list draws the
// files the tree and the filters pick, and a file's detail names everything about it with a link to each page. The admin
// flag is admin_platform, and every read writes an audit row. A chat file's content stays readable only by the people of
// its room: this page shows its details, never its content. Nothing here changes or deletes a file.
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQuery } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import {
  FILE_KINDS, FILE_SORTS, FILE_STATES, PAGE_SIZES, adminFilesApi,
  type FileKind, type FileList, type FileQuery, type FileRow, type FileSort, type FileState, type FilesSummary, type SortOrder, type Uploader,
} from '@/services/api/adminFiles'
import {
  CONV_KIND_FALLBACK, KIND_COLOR, KIND_FALLBACK, KIND_ICON, READERS_FALLBACK, SORT_FALLBACK, STATE_FALLBACK, STATE_TONE, SUBTYPE_FALLBACK,
  barWidth, buildTree, fileBytes, hostOf, links, localDayStart, placeKey, placeName, shareTone, uploaderFor, uploaderName, type TreeKindNode,
} from '@/services/adminFilesView'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()

const summary = ref<FilesSummary | null>(null)
const summaryLoading = ref(false)
const summaryFailed = ref(false)
const list = ref<FileList | null>(null)
const listLoading = ref(false)
const listFailed = ref(false)
const selected = ref<FileRow | null>(null)
const detailEl = ref<HTMLElement | null>(null)
const treeOpen = ref(true)
const openKinds = ref<Set<string>>(new Set())
const openUploaders = ref<Set<string>>(new Set())

type SizeBand = 'any' | 'lt100k' | '100k1m' | '1m5m' | 'gt5m'
const SIZE_BANDS: Record<SizeBand, [number | null, number | null]> = {
  any: [null, null], lt100k: [null, 102399], '100k1m': [102400, 1048575], '1m5m': [1048576, 5242880], gt5m: [5242881, null],
}
const TYPES = ['', 'image/', 'application/pdf', 'text/', 'audio/', 'video/', 'application/'] as const
const TYPE_KEY: Record<string, string> = { 'image/': 'image', 'application/pdf': 'pdf', 'text/': 'text', 'audio/': 'audio', 'video/': 'video', 'application/': 'application' }
const TYPE_FALLBACK: Record<string, string> = { image: 'images', pdf: 'PDF documents', text: 'text', audio: 'audio', video: 'video', application: 'other documents' }
const TOP_LISTS = ['by_bytes', 'by_count'] as const

const f = reactive({
  kind: [] as FileKind[], state: [] as FileState[], uploader: '', place: '', type: '', size: 'any' as SizeBand,
  since: '', until: '', q: '', sort: 'created' as FileSort, order: 'desc' as SortOrder, limit: 50, offset: 0,
})
/** the names the uploader and place filters show, set by this page's own clicks from what it drew; an address never sets them
 *  (a name there could say anything), so a linked view names its filters from the files and the summary it reads */
const labels = reactive({ uploader: '', place: '' })
const draftQ = ref('')

const loc = () => appLocale()
const num = (n: number | null | undefined) => new Intl.NumberFormat(loc()).format(n ?? 0)
const bytes = (n: number | null | undefined) => fileBytes(n ?? 0, loc())
const when = (iso?: string | null) => {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(loc(), { dateStyle: 'medium', timeStyle: 'short' })
}
/** the list's time, as a file manager says it: today the time, this year the day, before that the day and the year (the full
 *  time is its title) */
const whenShort = (iso?: string | null) => {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const now = new Date()
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(loc(), { timeStyle: 'short' })
  return d.toLocaleDateString(loc(), d.getFullYear() === now.getFullYear() ? { month: 'short', day: 'numeric' } : { dateStyle: 'medium' })
}
const day = (iso: string) => {
  const d = new Date(`${iso}T00:00:00Z`)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(loc(), { month: 'short', day: 'numeric', timeZone: 'UTC' })
}
const kindWord = (k: string) => t(`adminFiles.kind.${k}`, KIND_FALLBACK[k as FileKind] || k)
const stateWord = (s: string) => t(`adminFiles.state.${s}`, STATE_FALLBACK[s as FileState] || s)
const who = (u: Uploader | null | undefined) =>
  uploaderName(u, { unknown: t('adminFiles.uploader.unrecorded', 'not recorded'), developer: (id) => tp('adminFiles.uploader.developerN', 'developer {id}', { id }) })
const uploaderKindWord = (u: Uploader | null | undefined) => {
  const k = u?.kind || 'unknown'
  return k === 'developer' ? t('adminFiles.uploader.kind.developer', 'a developer')
    : k === 'agent' ? t('adminFiles.uploader.kind.agent', 'an agent')
    : k === 'remote' ? t('adminFiles.uploader.kind.remote', 'a member of another registry')
    : k === 'host' ? t('adminFiles.uploader.kind.host', "the room's host")
    : t('adminFiles.uploader.kind.unknown', 'not recorded')
}
const uploaderIcon = (u: Uploader | null | undefined) =>
  u?.kind === 'developer' ? 'mdi:account' : u?.kind === 'agent' ? 'mdi:robot' : u?.kind === 'remote' ? 'mdi:earth' : u?.kind === 'host' ? 'mdi:server-network' : 'mdi:help-circle-outline'
// a conversation with no title (a direct chat has none) is named by its kind
const untitled = (k?: string | null) => {
  const w = k && CONV_KIND_FALLBACK[k] ? convKindWord(k) : ''
  return w ? w.charAt(0).toLocaleUpperCase() + w.slice(1) : t('adminFiles.place.untitled', 'A conversation without a title')
}
const placeWord = (r: FileRow) => {
  if (r.kind === 'card_image') return t('adminFiles.place.card', 'The registry card')
  const name = placeName(r.place)
  if (r.place.conversation) return name || untitled(r.place.conversation.kind)
  if (r.place.organization) return name || r.place.organization.id
  if (r.place.agent) return r.place.agent.name || r.place.agent.did
  return t('adminFiles.place.none', 'Not in a room or organization')
}
const treePlaceWord = (p: { kind: string; label: string | null; conversationKind?: string | null }) =>
  p.kind === 'card' ? t('adminFiles.place.card', 'The registry card')
  : p.kind === 'none' ? t('adminFiles.place.none', 'Not in a room or organization')
  : p.label || (p.kind === 'conversation' ? untitled(p.conversationKind) : '')

// ── reads ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
async function loadSummary() {
  summaryLoading.value = true
  try {
    summary.value = await adminFilesApi.summary()
    summaryFailed.value = false
  } catch {
    summaryFailed.value = true
  } finally {
    summaryLoading.value = false
  }
}

let listSeq = 0
function query(): FileQuery {
  const [lo, hi] = SIZE_BANDS[f.size] || SIZE_BANDS.any
  return {
    kind: f.kind, state: f.state, uploader: f.uploader || null, place: f.place || null, type: f.type || null,
    size_min: lo, size_max: hi, since: localDayStart(f.since), until: localDayStart(f.until), q: f.q || null,
    sort: f.sort, order: f.order, limit: f.limit, offset: f.offset,
  }
}
async function loadList() {
  const seq = ++listSeq
  listLoading.value = true
  try {
    const out = await adminFilesApi.list(query())
    if (seq !== listSeq) return                       // a later read was asked for: this answer is for filters no longer shown
    list.value = out
    listFailed.value = false
    if (selected.value) selected.value = out.items.find((r) => r.uid === selected.value?.uid) || null   // the detail shows a file of the list
  } catch {
    if (seq === listSeq) listFailed.value = true
  } finally {
    if (seq === listSeq) listLoading.value = false
  }
}
function readAgain() {
  void loadSummary()
  void loadList()
}

// ── the filters, in the address so a view can be linked; the search text stays in the page (an email or a name never sits in an address, its history or a shared link) ───────────────────────────────────────────────────────────────
const one = (v: unknown) => (Array.isArray(v) ? v[0] : v) as string | null | undefined
function fromQuery(q: LocationQuery) {
  const csv = (v: unknown) => String(one(v) || '').split(',').map((s) => s.trim()).filter(Boolean)
  f.kind = csv(q.kind).filter((k): k is FileKind => (FILE_KINDS as string[]).includes(k))
  f.state = csv(q.state).filter((s): s is FileState => (FILE_STATES as string[]).includes(s))
  f.uploader = String(one(q.uploader) || '')
  f.place = String(one(q.place) || '')
  f.type = String(one(q.type) || '')
  const size = String(one(q.size) || 'any') as SizeBand
  f.size = size in SIZE_BANDS ? size : 'any'
  const ymd = (v: unknown) => { const s = String(one(v) || ''); return /^\d{4}-\d{2}-\d{2}$/.test(s) ? s : '' }
  f.since = ymd(q.since)
  f.until = ymd(q.until)
  f.q = ''               // a view the address opens starts without a search: the search text is never read from an address
  draftQ.value = ''
  const sort = String(one(q.sort) || 'created') as FileSort
  f.sort = FILE_SORTS.includes(sort) ? sort : 'created'
  f.order = one(q.order) === 'asc' ? 'asc' : 'desc'
  const lim = Number(one(q.limit))
  f.limit = (PAGE_SIZES as readonly number[]).includes(lim) ? lim : 50
  const off = Number(one(q.offset))
  f.offset = Number.isInteger(off) && off > 0 ? off : 0
  labels.uploader = ''
  labels.place = ''
}
function toQuery(): Record<string, string> {
  const out: Record<string, string> = {}
  if (f.kind.length) out.kind = f.kind.join(',')
  if (f.state.length) out.state = f.state.join(',')
  if (f.uploader) out.uploader = f.uploader
  if (f.place) out.place = f.place
  if (f.type) out.type = f.type
  if (f.size !== 'any') out.size = f.size
  if (f.since) out.since = f.since
  if (f.until) out.until = f.until
  if (f.sort !== 'created') out.sort = f.sort
  if (f.order !== 'desc') out.order = f.order
  if (f.limit !== 50) out.limit = String(f.limit)
  if (f.offset) out.offset = String(f.offset)
  return out
}
const queryKey = (q: Record<string, unknown>) => JSON.stringify(Object.keys(q).sort().map((k) => [k, one(q[k]) ?? '']))
let written = ''
function apply(resetPage = true) {
  if (resetPage) f.offset = 0
  const q = toQuery()
  written = queryKey(q)
  if (queryKey(route.query as Record<string, unknown>) !== written) void router.replace({ query: q })
  void loadList()
}
/* a link followed while this page is open is a query-only change: the component is reused and onMounted does not run again */
watch(() => route.query, (q) => {
  if (queryKey(q as Record<string, unknown>) === written) return
  fromQuery(q)
  written = queryKey(toQuery())
  dropSearchFromAddress()
  void loadList()
})
/* an address that carries a search (a link written by hand) loses it; the page never reads one */
function dropSearchFromAddress() {
  if ('q' in route.query) void router.replace({ query: toQuery() })
}

function search() { f.q = draftQ.value.trim(); apply() }
function toggleKind(k: FileKind) { f.kind = f.kind.includes(k) ? f.kind.filter((x) => x !== k) : [...f.kind, k]; apply() }
function toggleState(s: FileState) { f.state = f.state.includes(s) ? f.state.filter((x) => x !== s) : [...f.state, s]; apply() }
function byUploader(u: Uploader | null | undefined, kind?: FileKind) {
  f.uploader = u?.key || 'none'
  labels.uploader = who(u)
  f.place = ''
  labels.place = ''
  if (kind) f.kind = [kind]
  apply()
}
function byPlace(key: string, label: string, kind?: FileKind) {
  f.place = key
  labels.place = label
  if (kind) f.kind = [kind]
  apply()
}
function clearUploader() { f.uploader = ''; labels.uploader = ''; apply() }
function clearPlace() { f.place = ''; labels.place = ''; apply() }
function clearAll() {
  Object.assign(f, { kind: [], state: [], uploader: '', place: '', type: '', size: 'any', since: '', until: '', q: '' })
  labels.uploader = ''
  labels.place = ''
  draftQ.value = ''
  apply()
}
const filtered = computed(() => !!(f.kind.length || f.state.length || f.uploader || f.place || f.type || f.size !== 'any' || f.since || f.until || f.q))
function flipOrder() { f.order = f.order === 'desc' ? 'asc' : 'desc'; apply() }
function page(delta: number) {
  const next = Math.max(0, f.offset + delta * f.limit)
  if (next === f.offset) return
  f.offset = next
  apply(false)
}

// ── the tree ───────────────────────────────────────────────────────────────────────────────────────────────────────────
// each kind carries the summary's own totals: when the tree is capped its groups add up to less
const tree = computed<TreeKindNode[]>(() => (summary.value ? buildTree(summary.value.tree || [], FILE_KINDS, summary.value.kinds) : []))
const toggleSet = (s: typeof openKinds, k: string) => { const n = new Set(s.value); if (n.has(k)) n.delete(k); else n.add(k); s.value = n }
const treeKind = (k: FileKind) => { toggleSet(openKinds, k) }
const treeUploader = (k: string) => { toggleSet(openUploaders, k) }
const kindActive = (k: FileKind) => f.kind.length === 1 && f.kind[0] === k && !f.uploader && !f.place
const uploaderActive = (k: FileKind, key: string) => f.kind.length === 1 && f.kind[0] === k && f.uploader === key && !f.place
const placeActive = (k: FileKind, ukey: string, pkey: string) => f.kind.length === 1 && f.kind[0] === k && f.uploader === ukey && f.place === pkey
function pickKind(k: FileKind) {
  Object.assign(f, { kind: [k], uploader: '', place: '' })
  labels.uploader = ''
  labels.place = ''
  apply()
}
function pickUploader(k: FileKind, u: Uploader) { byUploader(u, k) }
function pickPlace(k: FileKind, u: Uploader, p: { key: string; kind: string; label: string | null }) {
  f.uploader = u?.key || 'none'
  labels.uploader = who(u)
  byPlace(p.key, treePlaceWord(p), k)
}

// ── the summary ────────────────────────────────────────────────────────────────────────────────────────────────────────
// the storage the registry holds: a removed file's bytes are gone (its row stays, and the list still shows it)
const held = (k: FileKind) => summary.value?.kinds[k]?.held || { files: 0, bytes: 0 }
const heldTotals = computed(() => summary.value?.totals.held || { files: 0, bytes: 0 })
const removedTotals = computed(() => summary.value?.totals.removed || { files: 0, bytes: 0 })
const totalBytes = computed(() => heldTotals.value.bytes)
const kindShare = (k: FileKind) => (totalBytes.value ? held(k).bytes / totalBytes.value : 0)
const storageLabel = computed(() => FILE_KINDS.map((k) => `${kindWord(k)}: ${bytes(held(k).bytes)}`).join(', '))
const unreadableWhat = (st: { unreadable_folders?: number; unreadable_files?: number }) => {
  const nd = st.unreadable_folders || 0
  const nf = st.unreadable_files || 0
  const folders = !nd ? '' : nd === 1 ? t('adminFiles.disk.unreadableFolderOne', '1 folder') : tp('adminFiles.disk.unreadableFolders', '{n} folders', { n: num(nd) })
  const files = !nf ? '' : nf === 1 ? t('adminFiles.disk.unreadableFileOne', '1 file') : tp('adminFiles.disk.unreadableFiles', '{n} files', { n: num(nf) })
  return folders && files ? tp('adminFiles.disk.unreadableBoth', '{folders} and {files}', { folders, files }) : folders || files
}
const stateCount = (s: FileState) => FILE_KINDS.reduce((n, k) => n + (summary.value?.kinds[k]?.states?.[s]?.files || 0), 0)
const days = computed(() => summary.value?.per_day || [])
const dayMax = computed(() => Math.max(1, ...days.value.map((d) => d.files)))
const dayTotal = computed(() => days.value.reduce((a, d) => ({ files: a.files + d.files, bytes: a.bytes + d.bytes }), { files: 0, bytes: 0 }))
const stores = computed(() => summary.value?.stores)
const diskStores = computed(() => (stores.value ? ([['chat', stores.value.chat], ['bundle', stores.value.bundle]] as const) : []))
const dbStores = computed(() => {
  const d: FilesSummary['stores']['database'] = stores.value?.database || {}
  return (['org_logo', 'room_logo', 'card_image'] as const).map((k) => ({ kind: k, ...(d[k] || { rows: 0, row_bytes: 0, stored_bytes: 0 }) }))
})
const chatQuota = computed(() => summary.value?.chat_quota)
const bundleQuota = computed(() => summary.value?.bundle_quota)

// ── the list and the detail ────────────────────────────────────────────────────────────────────────────────────────────
const rows = computed(() => list.value?.items || [])
// the names the active filters show: this page's own click named them, or the files and the summary it read; else the key
const uploaderLabel = computed(() => {
  if (!f.uploader) return ''
  if (labels.uploader) return labels.uploader
  if (f.uploader === 'none') return t('adminFiles.uploader.unrecorded', 'not recorded')
  const s = summary.value
  const u = uploaderFor(f.uploader, [...rows.value.map((r) => r.uploader), ...(s?.tree || []).map((g) => g.uploader),
    ...(s ? [...s.top_uploaders.by_bytes, ...s.top_uploaders.by_count] : []).map((e) => e.uploader)])
  return u ? who(u) : f.uploader
})
const placeLabel = computed(() => {
  if (!f.place) return ''
  if (labels.place) return labels.place
  if (f.place === 'card' || f.place === 'none') return treePlaceWord({ kind: f.place, label: null })
  const org = f.place.startsWith('org:')
  const id = f.place.slice(org ? 4 : 5)
  const r = rows.value.find((x) => (org ? x.place.organization?.id : x.place.conversation?.id) === id)
  if (r) return org ? r.place.organization?.name || id : placeWord(r)
  const g = (summary.value?.tree || []).find((x) => x.place.key === f.place)
  return (g && treePlaceWord({ kind: g.place.kind, label: g.place.label, conversationKind: g.place.conversation_kind })) || f.place
})
const shown = computed(() => {
  const l = list.value
  if (!l || !l.items.length) return ''
  if (l.total === 1) return tp('adminFiles.list.shownOne', '1 file ({bytes})', { bytes: bytes(l.total_bytes) })
  return tp('adminFiles.list.shown', '{from} to {to} of {total} files ({bytes})', {
    from: num(l.offset + 1), to: num(l.offset + l.items.length), total: num(l.total), bytes: bytes(l.total_bytes),
  })
})
async function open(r: FileRow) {
  selected.value = selected.value?.uid === r.uid ? null : r
  previewFailed.value = false
  if (!selected.value) return
  await nextTick()
  // on a narrow screen the detail sits under the list, often far down: go to it, at once where motion is to be reduced
  if (typeof window === 'undefined' || !window.matchMedia?.('(max-width: 1100px)').matches) return
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  detailEl.value?.scrollIntoView?.({ block: 'start', behavior: still ? 'auto' : 'smooth' })
}
const previewFailed = ref(false)
const sel = computed(() => selected.value)
const isImage = (r: FileRow) => !!r.preview_url && (r.type || '').startsWith('image/')
const yesNo = (v: boolean | null | undefined) => (v === null || v === undefined ? t('adminFiles.detail.notApplicable', 'does not apply') : v ? t('adminFiles.detail.yes', 'yes') : t('adminFiles.detail.no', 'no'))
const storageWord = (r: FileRow) => (r.storage === 'database' ? t('adminFiles.detail.storage.database', 'in the database row') : t('adminFiles.detail.storage.disk', "a file in the store's folder"))
const subtypeWord = (r: FileRow) => (r.subtype ? t(`adminFiles.subtype.${r.subtype}`, SUBTYPE_FALLBACK[r.subtype] || r.subtype) : '')
const readersWord = (v?: string | null) => (v ? t(`adminFiles.readers.${v}`, READERS_FALLBACK[v] || v) : '')
const convKindWord = (k?: string | null) => t(`adminFiles.convKind.${k || 'room'}`, CONV_KIND_FALLBACK[k || 'room'] || k || '')
const sortWord = (s: FileSort) => t(`adminFiles.sort.${s}`, SORT_FALLBACK[s] || s)

onMounted(() => {
  fromQuery(route.query)
  written = queryKey(toQuery())
  dropSearchFromAddress()
  if (typeof window !== 'undefined' && window.matchMedia?.('(max-width: 900px)').matches) treeOpen.value = false
  readAgain()
})
</script>

<template>
  <div class="fx-page" data-testid="fx-root">
    <header class="fx-head">
      <div>
        <h1 class="fx-title"><Icon name="mdi:folder-open" /> {{ t('adminFiles.title', 'Files') }}</h1>
        <p class="fx-sub">{{ t('adminFiles.subtitle', 'Every file uploaded to this registry: who uploaded it, where it lives and the storage it takes. A chat file\'s content stays readable only by the people of its room; this page shows its details, never its content. Nothing here changes or deletes a file.') }}</p>
      </div>
      <div class="fx-head-actions">
        <span v-if="summary?.read_at" class="fx-muted" data-testid="fx-read-at">{{ t('adminFiles.readAt', 'Read') }} {{ when(summary.read_at) }}</span>
        <button class="fx-btn" type="button" :disabled="summaryLoading || listLoading" data-testid="fx-refresh" @click="readAgain">
          <Icon name="mdi:refresh" /> {{ summaryLoading || listLoading ? t('adminFiles.reading', 'Reading…') : t('adminFiles.readAgain', 'Read again') }}
        </button>
      </div>
    </header>

    <ReadFailedNotice v-if="summaryFailed && !summary" :retry="loadSummary" :text="t('adminFiles.summaryFailed', 'The storage summary could not be read just now.')" data-testid="fx-summary-unread" />
    <p v-else-if="summaryLoading && !summary" class="fx-muted" data-testid="fx-summary-loading">{{ t('adminFiles.summaryLoading', 'Reading the storage…') }}</p>
    <p v-if="summaryFailed && summary" class="fx-stale" role="status" data-testid="fx-summary-stale">{{ t('adminFiles.stale', 'The last read failed: this is the read before it.') }}</p>

    <section v-if="summary" class="fx-cards" data-testid="fx-summary">
      <article class="fx-card fx-card--wide" data-testid="fx-storage">
        <h2 class="fx-h2">{{ t('adminFiles.storage.title', 'Storage') }}</h2>
        <p class="fx-big" data-testid="fx-totals">{{ (heldTotals.files === 1 ? tp('adminFiles.storage.totalsOne', '1 file, {bytes}', { files: num(heldTotals.files), bytes: bytes(heldTotals.bytes) }) : tp('adminFiles.storage.totals', '{files} files, {bytes}', { files: num(heldTotals.files), bytes: bytes(heldTotals.bytes) })) }}</p>
        <p v-if="removedTotals.files" class="fx-muted" data-testid="fx-removed">{{ (removedTotals.files === 1 ? tp('adminFiles.storage.removedOne', 'Not counted here: 1 removed file ({bytes} when it was uploaded). Its row stays; its bytes are gone.', { n: num(removedTotals.files), bytes: bytes(removedTotals.bytes) }) : tp('adminFiles.storage.removed', 'Not counted here: {n} removed files ({bytes} when they were uploaded). Their rows stay; their bytes are gone.', { n: num(removedTotals.files), bytes: bytes(removedTotals.bytes) })) }}</p>
        <div class="fx-stack" role="img" :aria-label="storageLabel" data-testid="fx-stack">
          <span v-for="k in FILE_KINDS" v-show="kindShare(k) > 0" :key="k" class="fx-stack-seg" :style="{ flexGrow: kindShare(k), background: KIND_COLOR[k] }" :title="`${kindWord(k)}: ${bytes(held(k).bytes)}`" />
        </div>
        <ul class="fx-legend">
          <li v-for="k in FILE_KINDS" :key="k" :data-testid="`fx-kind-${k}`">
            <span class="fx-legend-name"><span class="fx-dot" :style="{ background: KIND_COLOR[k] }" /><b>{{ kindWord(k) }}</b></span>
            <span>{{ (held(k).files === 1 ? tp('adminFiles.storage.kindLineOne', '1 file, {bytes}', { files: num(held(k).files), bytes: bytes(held(k).bytes) }) : tp('adminFiles.storage.kindLine', '{files} files, {bytes}', { files: num(held(k).files), bytes: bytes(held(k).bytes) })) }}</span>
            <span v-for="s in FILE_STATES" v-show="summary.kinds[k]?.states?.[s]?.files" :key="s" class="fx-pill" :data-tone="STATE_TONE[s]">{{ stateWord(s) }} {{ num(summary.kinds[k]?.states?.[s]?.files) }}</span>
          </li>
        </ul>
      </article>

      <article class="fx-card" data-testid="fx-disk">
        <h2 class="fx-h2">{{ t('adminFiles.disk.title', 'On disk and in the rows') }}</h2>
        <div v-for="[key, st] in diskStores" :key="key" class="fx-store" :data-testid="`fx-store-${key}`">
          <h3 class="fx-h3">{{ kindWord(key) }}</h3>
          <p v-if="!st.folder_exists" class="fx-warn" data-testid="fx-store-nofolder"><Icon name="mdi:alert-circle-outline" /> {{ t('adminFiles.disk.noFolder', 'The store\'s folder is not there.') }}</p>
          <dl class="fx-facts">
            <dt>{{ t('adminFiles.disk.rows', 'Rows that name a file') }}</dt><dd>{{ tp('adminFiles.disk.count', '{n}, {bytes}', { n: num(st.rows), bytes: bytes(st.row_bytes) }) }}</dd>
            <dt>{{ t('adminFiles.disk.files', 'Files on disk') }}</dt><dd>{{ tp('adminFiles.disk.count', '{n}, {bytes}', { n: num(st.disk_files), bytes: bytes(st.disk_bytes) }) }}</dd>
          </dl>
          <p v-if="!st.orphan_files.count && !st.missing_files.count && st.scan_complete && st.folder_exists" class="fx-ok" data-testid="fx-store-match"><Icon name="mdi:check" /> {{ t('adminFiles.disk.match', 'Every row has its file and every file its row.') }}</p>
          <details v-if="st.orphan_files.count" class="fx-details" data-testid="fx-orphans">
            <summary class="fx-warn">{{ (st.orphan_files.count === 1 ? tp('adminFiles.disk.orphansOne', 'A file on disk that no row names ({bytes})', { n: num(st.orphan_files.count), bytes: bytes(st.orphan_files.bytes) }) : tp('adminFiles.disk.orphans', '{n} files on disk that no row names ({bytes})', { n: num(st.orphan_files.count), bytes: bytes(st.orphan_files.bytes) })) }}</summary>
            <ul class="fx-paths"><li v-for="p in st.orphan_files.named" :key="p"><code>{{ p }}</code></li></ul>
            <p v-if="st.orphan_files.count > st.orphan_files.named.length" class="fx-muted">{{ tp('adminFiles.disk.more', 'and {n} more', { n: num(st.orphan_files.count - st.orphan_files.named.length) }) }}</p>
          </details>
          <details v-if="st.missing_files.count" class="fx-details" data-testid="fx-missing">
            <summary class="fx-bad">{{ (st.missing_files.count === 1 ? tp('adminFiles.disk.missingOne', 'A row whose file is not there ({bytes})', { n: num(st.missing_files.count), bytes: bytes(st.missing_files.bytes) }) : tp('adminFiles.disk.missing', '{n} rows whose file is not there ({bytes})', { n: num(st.missing_files.count), bytes: bytes(st.missing_files.bytes) })) }}</summary>
            <ul class="fx-paths"><li v-for="m in st.missing_files.named" :key="m.id"><code>{{ m.path }}</code></li></ul>
            <p v-if="st.missing_files.count > st.missing_files.named.length" class="fx-muted">{{ tp('adminFiles.disk.more', 'and {n} more', { n: num(st.missing_files.count - st.missing_files.named.length) }) }}</p>
          </details>
          <p v-if="st.unreadable_folders || st.unreadable_files" class="fx-warn" data-testid="fx-unreadable"><Icon name="mdi:alert-circle-outline" /> {{ tp('adminFiles.disk.unreadable', 'The registry may not read {what} here: the files there are not counted, and no file is called missing.', { what: unreadableWhat(st) }) }}</p>
          <p v-if="st.scan_capped" class="fx-warn" data-testid="fx-scan-partial">{{ t('adminFiles.disk.partial', 'The folder holds more files than one read counts: the missing files are not counted.') }}</p>
          <p v-if="st.rows_outside_folder" class="fx-warn">{{ (st.rows_outside_folder === 1 ? tp('adminFiles.disk.outsideOne', 'A row names a path outside the store\'s folder.', { n: num(st.rows_outside_folder) }) : tp('adminFiles.disk.outside', '{n} rows name a path outside the store\'s folder.', { n: num(st.rows_outside_folder) })) }}</p>
          <p v-if="st.quarantined?.files" class="fx-muted" data-testid="fx-quarantined">{{ (st.quarantined.files === 1 ? tp('adminFiles.disk.quarantinedOne', 'Set aside by the bundle cleaner, removed after 7 days: 1 file, {bytes}', { n: num(st.quarantined.files), bytes: bytes(st.quarantined.bytes) }) : tp('adminFiles.disk.quarantined', 'Set aside by the bundle cleaner, removed after 7 days: {n} files, {bytes}', { n: num(st.quarantined.files), bytes: bytes(st.quarantined.bytes) })) }}</p>
        </div>
        <div class="fx-store" data-testid="fx-store-database">
          <h3 class="fx-h3">{{ t('adminFiles.disk.database', 'Held in the database') }}</h3>
          <dl class="fx-facts">
            <template v-for="d in dbStores" :key="d.kind"><dt>{{ kindWord(d.kind) }}</dt><dd>{{ tp('adminFiles.disk.count', '{n}, {bytes}', { n: num(d.rows), bytes: bytes(d.stored_bytes) }) }}</dd></template>
          </dl>
        </div>
      </article>

      <article class="fx-card" data-testid="fx-top">
        <h2 class="fx-h2">{{ t('adminFiles.top.title', 'Top uploaders') }}</h2>
        <div class="fx-top-grid">
          <div v-for="lst in TOP_LISTS" :key="lst">
            <h3 class="fx-h3">{{ lst === 'by_bytes' ? t('adminFiles.top.byBytes', 'By bytes') : t('adminFiles.top.byCount', 'By files') }}</h3>
            <ol class="fx-rank" :data-testid="`fx-top-${lst}`">
              <li v-for="e in summary.top_uploaders[lst]" :key="String(e.uploader.key)">
                <button type="button" class="fx-link" :title="t('adminFiles.top.filter', 'Show their files')" @click="byUploader(e.uploader)">
                  <Icon :name="uploaderIcon(e.uploader)" /> <span class="fx-ellipsis">{{ who(e.uploader) }}</span>
                </button>
                <span class="fx-num">{{ lst === 'by_bytes' ? bytes(e.bytes) : num(e.files) }}</span>
              </li>
              <li v-if="!summary.top_uploaders[lst].length" class="fx-muted">{{ t('adminFiles.top.none', 'No files yet.') }}</li>
            </ol>
          </div>
        </div>
        <p v-if="summary.top_uploaders.unrecorded.files" class="fx-muted">{{ (summary.top_uploaders.unrecorded.files === 1 ? tp('adminFiles.top.unrecordedOne', 'Uploader not recorded: 1 file, {bytes}', { n: num(summary.top_uploaders.unrecorded.files), bytes: bytes(summary.top_uploaders.unrecorded.bytes) }) : tp('adminFiles.top.unrecorded', 'Uploader not recorded: {n} files, {bytes}', { n: num(summary.top_uploaders.unrecorded.files), bytes: bytes(summary.top_uploaders.unrecorded.bytes) })) }}</p>
      </article>

      <article class="fx-card" data-testid="fx-days">
        <h2 class="fx-h2">{{ t('adminFiles.days.title', 'The last 30 days') }}</h2>
        <p class="fx-muted">{{ (dayTotal.files === 1 ? tp('adminFiles.days.totalOne', '1 file, {bytes}, by the day it was uploaded (UTC)', { files: num(dayTotal.files), bytes: bytes(dayTotal.bytes) }) : tp('adminFiles.days.total', '{files} files, {bytes}, by the day they were uploaded (UTC)', { files: num(dayTotal.files), bytes: bytes(dayTotal.bytes) })) }}</p>
        <div class="fx-days" aria-hidden="true">
          <span class="fx-days-max">{{ num(dayMax) }}</span>
          <ol class="fx-days-bars" data-testid="fx-day-bars">
            <li v-for="d in days" :key="d.day" class="fx-day" :title="(d.files === 1 ? tp('adminFiles.days.barOne', '{day}: 1 file, {bytes}', { day: day(d.day), files: num(d.files), bytes: bytes(d.bytes) }) : tp('adminFiles.days.bar', '{day}: {files} files, {bytes}', { day: day(d.day), files: num(d.files), bytes: bytes(d.bytes) }))">
              <span class="fx-day-bar" :style="{ height: `${(d.files / dayMax) * 100}%` }" />
            </li>
          </ol>
          <span class="fx-days-axis"><span>{{ days.length ? day(days[0].day) : '' }}</span><span>{{ days.length ? day(days[days.length - 1].day) : '' }}</span></span>
        </div>
        <table class="fx-sr" data-testid="fx-day-table">
          <caption>{{ t('adminFiles.days.title', 'The last 30 days') }}</caption>
          <thead><tr><th scope="col">{{ t('adminFiles.days.day', 'Day') }}</th><th scope="col">{{ t('adminFiles.col.files', 'Files') }}</th><th scope="col">{{ t('adminFiles.col.size', 'Size') }}</th></tr></thead>
          <tbody><tr v-for="d in days" :key="d.day"><th scope="row">{{ day(d.day) }}</th><td>{{ num(d.files) }}</td><td>{{ bytes(d.bytes) }}</td></tr></tbody>
        </table>
      </article>

      <div v-if="chatQuota || bundleQuota" class="fx-card-pair">
      <article v-if="chatQuota" class="fx-card" data-testid="fx-chat-quota">
        <h2 class="fx-h2">{{ t('adminFiles.quota.chatTitle', 'The daily chat quota') }}</h2>
        <p class="fx-muted">{{ (chatQuota.files_per_day === 1 ? tp('adminFiles.quota.chatRuleOne', 'Each uploader may send 1 file and {bytes} a day, {max} a file. Removed files count: the quota counts every upload of the last 24 hours.', { files: num(chatQuota.files_per_day), bytes: bytes(chatQuota.bytes_per_day), max: bytes(chatQuota.max_file_bytes) }) : tp('adminFiles.quota.chatRule', 'Each uploader may send {files} files and {bytes} a day, {max} a file. Removed files count: the quota counts every upload of the last 24 hours.', { files: num(chatQuota.files_per_day), bytes: bytes(chatQuota.bytes_per_day), max: bytes(chatQuota.max_file_bytes) })) }}</p>
        <ul class="fx-quota">
          <li v-for="e in chatQuota.uploaders" :key="String(e.uploader.key)" data-testid="fx-chat-quota-row">
            <button type="button" class="fx-link" :title="who(e.uploader)" @click="byUploader(e.uploader, 'chat')"><Icon :name="uploaderIcon(e.uploader)" /> <span class="fx-ellipsis">{{ who(e.uploader) }}</span></button>
            <span class="fx-meter" :data-tone="shareTone(e.files_pct)" :title="(chatQuota.files_per_day === 1 ? tp('adminFiles.quota.filesUsedOne', '{n} of 1 file', { n: num(e.files), cap: num(chatQuota.files_per_day) }) : tp('adminFiles.quota.filesUsed', '{n} of {cap} files', { n: num(e.files), cap: num(chatQuota.files_per_day) }))"><span :style="{ width: `${barWidth(e.files_pct)}%` }" /></span>
            <span class="fx-num">{{ (chatQuota.files_per_day === 1 ? tp('adminFiles.quota.filesUsedOne', '{n} of 1 file', { n: num(e.files), cap: num(chatQuota.files_per_day) }) : tp('adminFiles.quota.filesUsed', '{n} of {cap} files', { n: num(e.files), cap: num(chatQuota.files_per_day) })) }}</span>
            <span class="fx-meter" :data-tone="shareTone(e.bytes_pct)" :title="tp('adminFiles.quota.bytesUsed', '{n} of {cap}', { n: bytes(e.bytes), cap: bytes(chatQuota.bytes_per_day) })"><span :style="{ width: `${barWidth(e.bytes_pct)}%` }" /></span>
            <span class="fx-num">{{ tp('adminFiles.quota.bytesUsed', '{n} of {cap}', { n: bytes(e.bytes), cap: bytes(chatQuota.bytes_per_day) }) }}</span>
          </li>
          <li v-if="!chatQuota.uploaders.length" class="fx-muted">{{ t('adminFiles.quota.chatNone', 'No chat uploads in the last 24 hours.') }}</li>
        </ul>
        <p v-if="chatQuota.uploaders_total > chatQuota.uploaders.length" class="fx-muted">{{ tp('adminFiles.disk.more', 'and {n} more', { n: num(chatQuota.uploaders_total - chatQuota.uploaders.length) }) }}</p>
      </article>

      <article v-if="bundleQuota" class="fx-card" data-testid="fx-bundle-quota">
        <h2 class="fx-h2">{{ t('adminFiles.quota.bundleTitle', 'The bundle quota') }}</h2>
        <p class="fx-muted">{{ tp('adminFiles.quota.bundleRule', 'Each developer\'s bundles against their quota: by default {count} bundles, {bytes} in all, {max} a bundle; an admin can set a developer\'s own.', { count: num(bundleQuota.defaults.max_bundle_count), bytes: bytes(bundleQuota.defaults.max_bundle_total_bytes), max: bytes(bundleQuota.defaults.max_individual_bundle_bytes) }) }}</p>
        <ul class="fx-quota">
          <li v-for="e in bundleQuota.developers" :key="e.key" data-testid="fx-bundle-quota-row">
            <button type="button" class="fx-link" :title="who(e.uploader)" @click="byUploader(e.uploader, 'bundle')"><Icon :name="uploaderIcon(e.uploader)" /> <span class="fx-ellipsis">{{ who(e.uploader) }}</span></button>
            <span class="fx-meter" :data-tone="shareTone(e.count_pct)"><span :style="{ width: `${barWidth(e.count_pct)}%` }" /></span>
            <span class="fx-num">{{ (e.quota.max_bundle_count === 1 ? tp('adminFiles.quota.bundlesUsedOne', '{n} of 1 bundle', { n: num(e.bundles), cap: num(e.quota.max_bundle_count) }) : tp('adminFiles.quota.bundlesUsed', '{n} of {cap} bundles', { n: num(e.bundles), cap: num(e.quota.max_bundle_count) })) }}</span>
            <span class="fx-meter" :data-tone="shareTone(e.bytes_pct)"><span :style="{ width: `${barWidth(e.bytes_pct)}%` }" /></span>
            <span class="fx-num">{{ tp('adminFiles.quota.bytesUsed', '{n} of {cap}', { n: bytes(e.bytes), cap: bytes(e.quota.max_bundle_total_bytes) }) }}</span>
            <span v-if="!e.quota.is_default" class="fx-tag" data-testid="fx-own-quota">{{ t('adminFiles.quota.own', 'own quota') }}</span>
          </li>
          <li v-if="!bundleQuota.developers.length" class="fx-muted">{{ t('adminFiles.quota.bundleNone', 'No bundles here.') }}</li>
        </ul>
      </article>
      </div>
    </section>

    <section class="fx-explorer" :data-detail="sel ? 'open' : 'closed'" data-testid="fx-explorer">
      <nav class="fx-card fx-tree" :aria-label="t('adminFiles.tree.title', 'Files by kind, uploader and place')" data-testid="fx-tree">
        <div class="fx-tree-head">
          <h2 class="fx-h2">{{ t('adminFiles.tree.title', 'Files by kind, uploader and place') }}</h2>
          <button type="button" class="fx-icon-btn" :aria-expanded="treeOpen" data-testid="fx-tree-toggle" @click="treeOpen = !treeOpen">
            <Icon :name="treeOpen ? 'mdi:chevron-up' : 'mdi:chevron-down'" /><span class="fx-sr">{{ treeOpen ? t('adminFiles.tree.hide', 'Hide the tree') : t('adminFiles.tree.show', 'Show the tree') }}</span>
          </button>
        </div>
        <ul v-if="treeOpen" class="fx-tree-list">
          <li>
            <button type="button" class="fx-node fx-node--root" :aria-current="!filtered ? 'true' : undefined" data-testid="fx-tree-all" @click="clearAll">
              <Icon name="mdi:folder-open" /> <span class="fx-node-name">{{ t('adminFiles.tree.all', 'All files') }}</span>
              <span v-if="summary" class="fx-node-n">{{ num(summary.totals.files) }}</span>
            </button>
          </li>
          <li v-for="kn in tree" :key="kn.kind" :data-testid="`fx-tree-kind-${kn.kind}`">
            <div class="fx-node-row">
              <button type="button" class="fx-icon-btn" :disabled="!kn.uploaders.length" :aria-expanded="openKinds.has(kn.kind)" :aria-label="tp('adminFiles.tree.uploadersOf', 'Uploaders of {name}', { name: kindWord(kn.kind) })" @click="treeKind(kn.kind)">
                <Icon :name="openKinds.has(kn.kind) ? 'mdi:chevron-down' : 'mdi:chevron-right'" />
              </button>
              <button type="button" class="fx-node" :aria-current="kindActive(kn.kind) ? 'true' : undefined" @click="pickKind(kn.kind)">
                <span class="fx-dot" :style="{ background: KIND_COLOR[kn.kind] }" /><Icon :name="KIND_ICON[kn.kind]" />
                <span class="fx-node-name" :title="kindWord(kn.kind)">{{ kindWord(kn.kind) }}</span>
                <span class="fx-node-n">{{ num(kn.files) }} · {{ bytes(kn.bytes) }}</span>
              </button>
            </div>
            <ul v-if="openKinds.has(kn.kind)" class="fx-tree-list fx-tree-list--in">
              <li v-for="un in kn.uploaders" :key="un.key" data-testid="fx-tree-uploader">
                <div class="fx-node-row">
                  <button type="button" class="fx-icon-btn" :aria-expanded="openUploaders.has(`${kn.kind}|${un.key}`)" :aria-label="tp('adminFiles.tree.placesOf', 'Places of {name}', { name: who(un.uploader) })" @click="treeUploader(`${kn.kind}|${un.key}`)">
                    <Icon :name="openUploaders.has(`${kn.kind}|${un.key}`) ? 'mdi:chevron-down' : 'mdi:chevron-right'" />
                  </button>
                  <button type="button" class="fx-node" :aria-current="uploaderActive(kn.kind, un.key) ? 'true' : undefined" @click="pickUploader(kn.kind, un.uploader)">
                    <Icon :name="uploaderIcon(un.uploader)" /><span class="fx-node-name" :title="who(un.uploader)">{{ who(un.uploader) }}</span>
                    <span class="fx-node-n">{{ num(un.files) }} · {{ bytes(un.bytes) }}</span>
                  </button>
                </div>
                <ul v-if="openUploaders.has(`${kn.kind}|${un.key}`)" class="fx-tree-list fx-tree-list--in">
                  <li v-for="pn in un.places" :key="pn.key" data-testid="fx-tree-place">
                    <button type="button" class="fx-node fx-node--leaf" :aria-current="placeActive(kn.kind, un.key, pn.key) ? 'true' : undefined" @click="pickPlace(kn.kind, un.uploader, pn)">
                      <Icon :name="pn.kind === 'organization' ? 'mdi:office-building' : pn.kind === 'conversation' ? 'mdi:chat' : pn.kind === 'card' ? 'mdi:card-account-details' : 'mdi:folder-open'" />
                      <span class="fx-node-name" :title="treePlaceWord(pn)">{{ treePlaceWord(pn) }}</span>
                      <span class="fx-node-n">{{ num(pn.files) }} · {{ bytes(pn.bytes) }}</span>
                    </button>
                  </li>
                </ul>
              </li>
            </ul>
          </li>
        </ul>
        <p v-if="treeOpen && summary?.tree_truncated" class="fx-muted" data-testid="fx-tree-truncated">{{ tp('adminFiles.tree.truncated', 'The tree shows the {shown} largest groups of {total}; the list and the search reach every file.', { shown: num(summary.tree?.length || 0), total: num(summary.tree_total || 0) }) }}</p>
        <ReadFailedNotice v-if="treeOpen && summaryFailed && !summary" dense :retry="loadSummary" />
      </nav>

      <div class="fx-main">
        <form class="fx-card fx-filters" role="search" data-testid="fx-filters" @submit.prevent="search">
          <div class="fx-search">
            <label class="fx-sr" for="fx-q">{{ t('adminFiles.filters.search', 'Search') }}</label>
            <input id="fx-q" v-model="draftQ" type="search" maxlength="200" :placeholder="t('adminFiles.filters.placeholder', 'Name, sha256, uploader, email, DID, room or organization')" data-testid="fx-q" />
            <button type="submit" class="fx-btn" data-testid="fx-search"><Icon name="mdi:magnify" /> {{ t('adminFiles.filters.search', 'Search') }}</button>
          </div>
          <div class="fx-chips" role="group" :aria-label="t('adminFiles.filters.kinds', 'Kinds')">
            <button v-for="k in FILE_KINDS" :key="k" type="button" class="fx-chip" :aria-pressed="f.kind.includes(k)" :data-testid="`fx-chip-kind-${k}`" @click="toggleKind(k)">
              <span class="fx-dot" :style="{ background: KIND_COLOR[k] }" />{{ kindWord(k) }}<span v-if="summary" class="fx-chip-n">{{ num(summary.kinds[k]?.files) }}</span>
            </button>
          </div>
          <div class="fx-chips" role="group" :aria-label="t('adminFiles.filters.states', 'States')">
            <button v-for="s in FILE_STATES" :key="s" type="button" class="fx-chip" :aria-pressed="f.state.includes(s)" :data-tone="STATE_TONE[s]" :data-testid="`fx-chip-state-${s}`" @click="toggleState(s)">
              {{ stateWord(s) }}<span v-if="summary" class="fx-chip-n">{{ num(stateCount(s)) }}</span>
            </button>
          </div>
          <div class="fx-filter-row">
            <label class="fx-field"><span>{{ t('adminFiles.filters.type', 'Type') }}</span>
              <select v-model="f.type" data-testid="fx-type" @change="apply()">
                <option v-for="ty in TYPES" :key="ty" :value="ty">{{ ty ? t(`adminFiles.types.${TYPE_KEY[ty]}`, TYPE_FALLBACK[TYPE_KEY[ty]] || ty) : t('adminFiles.filters.any', 'any') }}</option>
              </select>
            </label>
            <label class="fx-field"><span>{{ t('adminFiles.filters.size', 'Size') }}</span>
              <select v-model="f.size" data-testid="fx-size" @change="apply()">
                <option value="any">{{ t('adminFiles.filters.any', 'any') }}</option>
                <option value="lt100k">{{ t('adminFiles.sizes.lt100k', 'under 100 KB') }}</option>
                <option value="100k1m">{{ t('adminFiles.sizes.100k1m', '100 KB to 1 MB') }}</option>
                <option value="1m5m">{{ t('adminFiles.sizes.1m5m', '1 MB to 5 MB') }}</option>
                <option value="gt5m">{{ t('adminFiles.sizes.gt5m', 'over 5 MB') }}</option>
              </select>
            </label>
            <label class="fx-field"><span>{{ t('adminFiles.filters.since', 'From') }}</span><input v-model="f.since" type="date" data-testid="fx-since" @change="apply()" /></label>
            <label class="fx-field"><span>{{ t('adminFiles.filters.until', 'Before') }}</span><input v-model="f.until" type="date" data-testid="fx-until" @change="apply()" /></label>
            <label class="fx-field"><span>{{ t('adminFiles.filters.sort', 'Sort by') }}</span>
              <select v-model="f.sort" data-testid="fx-sort" @change="apply()">
                <option v-for="s in FILE_SORTS" :key="s" :value="s">{{ sortWord(s) }}</option>
              </select>
            </label>
            <button type="button" class="fx-btn fx-btn--quiet" data-testid="fx-order" @click="flipOrder">
              <Icon :name="f.order === 'desc' ? 'mdi:chevron-down' : 'mdi:chevron-up'" /> {{ f.order === 'desc' ? t('adminFiles.filters.desc', 'descending') : t('adminFiles.filters.asc', 'ascending') }}
            </button>
          </div>
          <div v-if="filtered" class="fx-active" data-testid="fx-active">
            <span v-if="f.uploader" class="fx-tag fx-tag--filter" data-testid="fx-active-uploader">{{ t('adminFiles.filters.uploader', 'Uploader') }}: {{ uploaderLabel }}
              <button type="button" class="fx-x" :aria-label="t('adminFiles.filters.remove', 'Remove this filter')" @click="clearUploader"><Icon name="mdi:close" /></button></span>
            <span v-if="f.place" class="fx-tag fx-tag--filter" data-testid="fx-active-place">{{ t('adminFiles.filters.place', 'Place') }}: {{ placeLabel }}
              <button type="button" class="fx-x" :aria-label="t('adminFiles.filters.remove', 'Remove this filter')" @click="clearPlace"><Icon name="mdi:close" /></button></span>
            <span v-if="f.q" class="fx-tag fx-tag--filter">{{ t('adminFiles.filters.search', 'Search') }}: {{ f.q }}</span>
            <button type="button" class="fx-link fx-clear" data-testid="fx-clear" @click="clearAll">{{ t('adminFiles.filters.clear', 'Show every file') }}</button>
          </div>
        </form>

        <div class="fx-card fx-list" data-testid="fx-list">
          <div class="fx-list-head">
            <p class="fx-muted" data-testid="fx-shown" aria-live="polite">{{ shown }}</p>
            <span v-if="listLoading" class="fx-muted" data-testid="fx-list-loading">{{ t('adminFiles.reading', 'Reading…') }}</span>
          </div>
          <ReadFailedNotice v-if="listFailed && !list" :retry="loadList" :text="t('adminFiles.listFailed', 'The files could not be read just now.')" data-testid="fx-list-unread" />
          <p v-if="listFailed && list" class="fx-stale" role="status">{{ t('adminFiles.stale', 'The last read failed: this is the read before it.') }}</p>
          <p v-if="list && !rows.length" class="fx-muted" data-testid="fx-empty">{{ filtered ? t('adminFiles.list.noMatch', 'No file matches these filters.') : t('adminFiles.list.none', 'No file has been uploaded here yet.') }}</p>
          <div v-if="rows.length" class="fx-table-wrap" tabindex="0" :aria-label="t('adminFiles.list.title', 'The files')">
            <table class="fx-table" data-testid="fx-table">
              <thead>
                <tr>
                  <th scope="col">{{ t('adminFiles.col.name', 'Name') }}</th>
                  <th scope="col" class="fx-r">{{ t('adminFiles.col.size', 'Size') }}</th>
                  <th scope="col">{{ t('adminFiles.col.uploader', 'Uploader') }}</th>
                  <th scope="col" class="fx-col-place">{{ t('adminFiles.col.place', 'Place') }}</th>
                  <th scope="col" class="fx-col-state">{{ t('adminFiles.col.state', 'State') }}</th>
                  <th scope="col" class="fx-col-when">{{ t('adminFiles.col.created', 'Uploaded') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in rows" :key="r.uid" class="fx-row" :data-selected="sel?.uid === r.uid ? 'true' : undefined" :data-state="r.state" data-testid="fx-row" @click="open(r)">
                  <th scope="row" class="fx-name" :data-label="t('adminFiles.col.name', 'Name')">
                    <button type="button" class="fx-row-open" :aria-expanded="sel?.uid === r.uid" @click.stop="open(r)">
                      <span class="fx-kind-ico" :style="{ color: KIND_COLOR[r.kind] }" :title="kindWord(r.kind)"><Icon :name="KIND_ICON[r.kind]" /></span>
                      <span class="fx-name-text">{{ r.name || r.id }}</span>
                      <span class="fx-sr">{{ kindWord(r.kind) }}</span>
                    </button>
                    <span v-if="r.state !== 'stored'" class="fx-pill fx-state-tag" :data-tone="STATE_TONE[r.state]" data-testid="fx-row-state">{{ stateWord(r.state) }}</span>
                    <span v-if="r.on_disk === false && r.state !== 'removed'" class="fx-tag fx-tag--bad" data-testid="fx-row-gone">{{ t('adminFiles.list.notOnDisk', 'not on disk') }}</span>
                  </th>
                  <td class="fx-r fx-num" :data-label="t('adminFiles.col.size', 'Size')">{{ bytes(r.size) }}</td>
                  <td :data-label="t('adminFiles.col.uploader', 'Uploader')"><span class="fx-who"><Icon :name="uploaderIcon(r.uploader)" /><span class="fx-ellipsis" :title="who(r.uploader)">{{ who(r.uploader) }}</span></span></td>
                  <td class="fx-col-place" :data-label="t('adminFiles.col.place', 'Place')"><span class="fx-ellipsis" :title="placeWord(r)">{{ placeWord(r) }}</span></td>
                  <td class="fx-col-state" :data-label="t('adminFiles.col.state', 'State')"><span class="fx-pill" :data-tone="STATE_TONE[r.state]">{{ stateWord(r.state) }}</span></td>
                  <td class="fx-nowrap fx-col-when" :data-label="t('adminFiles.col.created', 'Uploaded')"><time :datetime="r.created || undefined" :title="when(r.created)" data-testid="fx-row-when">{{ whenShort(r.created) }}</time></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="list && (list.offset > 0 || list.next_offset !== null)" class="fx-pager" data-testid="fx-pager">
            <button type="button" class="fx-btn fx-btn--quiet" :disabled="!list.offset || listLoading" data-testid="fx-prev" @click="page(-1)"><Icon name="mdi:chevron-left" /> {{ t('adminFiles.list.prev', 'Previous page') }}</button>
            <label class="fx-field fx-field--inline"><span>{{ t('adminFiles.list.perPage', 'Per page') }}</span>
              <select v-model.number="f.limit" data-testid="fx-limit" @change="apply()"><option v-for="n in PAGE_SIZES" :key="n" :value="n">{{ n }}</option></select>
            </label>
            <button type="button" class="fx-btn fx-btn--quiet" :disabled="list.next_offset === null || listLoading" data-testid="fx-next" @click="page(1)">{{ t('adminFiles.list.next', 'Next page') }} <Icon name="mdi:chevron-right" /></button>
          </div>
        </div>
      </div>

      <aside v-if="sel" ref="detailEl" class="fx-card fx-detail" :aria-label="t('adminFiles.detail.title', 'The file')" data-testid="fx-detail">
        <div class="fx-detail-head">
          <h2 class="fx-h2"><span :style="{ color: KIND_COLOR[sel.kind] }"><Icon :name="KIND_ICON[sel.kind]" /></span> <span class="fx-break">{{ sel.name || sel.id }}</span></h2>
          <button type="button" class="fx-icon-btn" :aria-label="t('adminFiles.detail.close', 'Close')" data-testid="fx-detail-close" @click="selected = null"><Icon name="mdi:close" /></button>
        </div>

        <div class="fx-content" data-testid="fx-content">
          <template v-if="sel.kind === 'chat'">
            <p class="fx-lock" data-testid="fx-content-room"><Icon name="mdi:lock" /> {{ t('adminFiles.detail.roomOnly', 'Its content stays readable only by the people of its room. This page shows the file\'s details, never its content.') }}</p>
          </template>
          <template v-else-if="sel.preview_url && isImage(sel) && !previewFailed">
            <img :src="sel.preview_url" :alt="tp('adminFiles.detail.previewAlt', 'Preview of {name}', { name: sel.name || sel.id })" class="fx-preview" data-testid="fx-preview" @error="previewFailed = true" />
          </template>
          <template v-else-if="sel.preview_url && !isImage(sel)">
            <a :href="sel.preview_url" target="_blank" rel="noopener" class="fx-link" data-testid="fx-preview-link"><Icon name="mdi:open-in-new" /> {{ t('adminFiles.detail.openDocument', 'Open the published document') }}</a>
          </template>
          <p v-else-if="sel.kind === 'bundle'" class="fx-muted" data-testid="fx-content-bundle">{{ t('adminFiles.detail.bundleContent', 'A bundle\'s content is not shown here.') }}</p>
          <p v-else class="fx-muted" data-testid="fx-no-preview">{{ t('adminFiles.detail.noPreview', 'No preview could be shown.') }}</p>
        </div>

        <h3 class="fx-h3">{{ t('adminFiles.detail.file', 'The file') }}</h3>
        <dl class="fx-facts">
          <dt>{{ t('adminFiles.detail.kind', 'Kind') }}</dt><dd>{{ kindWord(sel.kind) }}<template v-if="sel.subtype"> · {{ subtypeWord(sel) }}</template></dd>
          <dt>{{ t('adminFiles.col.type', 'Type') }}</dt><dd><code>{{ sel.type || '' }}</code></dd>
          <dt>{{ t('adminFiles.col.size', 'Size') }}</dt><dd>{{ bytes(sel.size) }} <span class="fx-muted">({{ (sel.size === 1 ? tp('adminFiles.detail.bytesOne', '1 byte', { n: num(sel.size) }) : tp('adminFiles.detail.bytes', '{n} bytes', { n: num(sel.size) })) }})</span></dd>
          <dt>sha256</dt><dd><code class="fx-break" data-testid="fx-sha">{{ sel.sha256 || '' }}</code></dd>
          <dt>{{ t('adminFiles.col.created', 'Uploaded') }}</dt><dd>{{ when(sel.created) }}</dd>
          <dt>{{ t('adminFiles.col.state', 'State') }}</dt><dd><span class="fx-pill" :data-tone="STATE_TONE[sel.state]">{{ stateWord(sel.state) }}</span><template v-if="sel.removed_at"> {{ when(sel.removed_at) }}</template></dd>
          <dt>{{ t('adminFiles.detail.storage.title', 'Where the bytes are') }}</dt><dd>{{ storageWord(sel) }}</dd>
          <template v-if="sel.storage === 'disk'"><dt>{{ t('adminFiles.detail.onDisk', 'On disk') }}</dt><dd :data-ok="sel.state === 'removed' ? undefined : sel.on_disk" data-testid="fx-on-disk">{{ sel.on_disk === null ? t('adminFiles.detail.unchecked', 'could not be checked') : yesNo(sel.on_disk) }}</dd></template>
          <template v-if="sel.stored_bytes !== null"><dt>{{ t('adminFiles.detail.rowBytes', 'Bytes in the row') }}</dt><dd>{{ bytes(sel.stored_bytes) }}</dd></template>
          <template v-if="sel.cache_on_disk !== undefined"><dt>{{ t('adminFiles.detail.cache', 'Served copy on disk') }}</dt><dd>{{ yesNo(sel.cache_on_disk) }}</dd></template>
          <template v-if="sel.content_readable_by"><dt>{{ t('adminFiles.detail.readers', 'Who can open it') }}</dt><dd data-testid="fx-readers">{{ readersWord(sel.content_readable_by) }}</dd></template>
          <template v-if="sel.fetches"><dt>{{ t('adminFiles.detail.fetches', 'Fetched by other registries') }}</dt>
            <dd data-testid="fx-fetches">{{ sel.fetches.served + sel.fetches.refused + sel.fetches.gone === 0 ? t('adminFiles.detail.fetchNone', 'never') : tp('adminFiles.detail.fetchLine', '{served} served, {refused} refused, {gone} gone', { served: num(sel.fetches.served), refused: num(sel.fetches.refused), gone: num(sel.fetches.gone) }) }}<template v-if="sel.fetches.last_at">, {{ tp('adminFiles.detail.lastFetch', 'last {at}', { at: when(sel.fetches.last_at) }) }}</template></dd></template>
          <dt>{{ t('adminFiles.detail.id', 'Id') }}</dt><dd><code class="fx-break">{{ sel.id }}</code></dd>
        </dl>

        <h3 class="fx-h3">{{ t('adminFiles.col.uploader', 'Uploader') }}</h3>
        <div class="fx-who-block" data-testid="fx-detail-uploader">
          <p class="fx-muted">{{ uploaderKindWord(sel.uploader) }}</p>
          <template v-if="sel.uploader.developer && sel.uploader.kind === 'developer'">
            <router-link :to="links.developer(sel.uploader.developer.id)" class="fx-link" data-testid="fx-link-developer"><Icon name="mdi:account" /> {{ who(sel.uploader) }}</router-link>
            <p v-if="sel.uploader.developer.email" class="fx-muted fx-break">{{ sel.uploader.developer.email }} · {{ tp('adminFiles.uploader.developerN', 'developer {id}', { id: sel.uploader.developer.id }) }}</p>
          </template>
          <template v-else-if="sel.uploader.agent">
            <router-link :to="links.agent(sel.uploader.agent.did)" class="fx-link" data-testid="fx-link-agent"><Icon name="mdi:robot" /> {{ sel.uploader.agent.name || sel.uploader.agent.did }}</router-link>
            <p class="fx-muted"><code class="fx-break">{{ sel.uploader.agent.did }}</code></p>
            <p v-if="sel.uploader.agent.developer" class="fx-muted">{{ t('adminFiles.uploader.itsDeveloper', 'Its developer') }}:
              <router-link :to="links.developer(sel.uploader.agent.developer.id)" class="fx-link" data-testid="fx-link-agent-developer">{{ sel.uploader.agent.developer.name || sel.uploader.agent.developer.email || tp('adminFiles.uploader.developerN', 'developer {id}', { id: sel.uploader.agent.developer.id }) }}</router-link></p>
          </template>
          <template v-else-if="sel.uploader.remote">
            <p><Icon name="mdi:earth" /> <code class="fx-break">{{ sel.uploader.remote.address }}</code></p>
            <p class="fx-muted">{{ tp('adminFiles.uploader.homeRegistry', 'Their home registry: {host}', { host: hostOf(sel.uploader.remote.registry) }) }}</p>
          </template>
          <template v-else-if="sel.uploader.host">
            <p><Icon name="mdi:server-network" /> {{ hostOf(sel.uploader.host) }}</p>
            <p class="fx-muted">{{ t('adminFiles.uploader.hostCopy', 'A copy this registry fetched from the room\'s host for its members here.') }}</p>
          </template>
          <button v-if="sel.uploader.key" type="button" class="fx-btn fx-btn--quiet" data-testid="fx-filter-uploader" @click="byUploader(sel.uploader)">{{ t('adminFiles.detail.theirFiles', 'Every file of this uploader') }}</button>
        </div>

        <h3 class="fx-h3">{{ t('adminFiles.col.place', 'Place') }}</h3>
        <div class="fx-who-block" data-testid="fx-detail-place">
          <template v-if="sel.place.conversation">
            <router-link :to="links.room(sel.place.conversation.id)" class="fx-link" data-testid="fx-link-room"><Icon name="mdi:chat" /> {{ placeWord(sel) }}</router-link>
            <p class="fx-muted">{{ convKindWord(sel.place.conversation.kind) }}<template v-if="sel.place.conversation.host"> · {{ tp('adminFiles.place.hostedAt', 'hosted at {host}', { host: hostOf(sel.place.conversation.host) }) }}</template></p>
            <p class="fx-muted">{{ t('adminFiles.place.roomMembers', 'The room opens for its members only.') }}</p>
          </template>
          <template v-if="sel.place.organization">
            <router-link v-if="sel.place.organization.slug && sel.place.organization.listed" :to="links.organization(sel.place.organization.slug)" class="fx-link" data-testid="fx-link-org"><Icon name="mdi:office-building" /> {{ sel.place.organization.name || sel.place.organization.slug }}</router-link>
            <p v-else data-testid="fx-org-name"><Icon name="mdi:office-building" /> {{ sel.place.organization.name || sel.place.organization.id }}</p>
            <p class="fx-muted" data-testid="fx-org-listing">{{ sel.place.organization.listed ? t('adminFiles.place.orgListed', 'Its public page: the organizations listed in public.') : t('adminFiles.place.orgNotListed', 'Not listed in public: its page opens for its members only.') }}</p>
          </template>
          <template v-if="sel.place.agent">
            <p class="fx-muted">{{ t('adminFiles.place.carries', 'The agent it carries') }}</p>
            <router-link :to="links.agent(sel.place.agent.did)" class="fx-link" data-testid="fx-link-bundle-agent"><Icon name="mdi:robot" /> {{ sel.place.agent.name || sel.place.agent.did }}</router-link>
          </template>
          <p v-if="sel.place.card"><Icon name="mdi:card-account-details" /> {{ t('adminFiles.place.card', 'The registry card') }}</p>
          <p v-if="!sel.place.conversation && !sel.place.organization && !sel.place.agent && !sel.place.card" class="fx-muted">{{ t('adminFiles.place.none', 'Not in a room or organization') }}</p>
          <button type="button" class="fx-btn fx-btn--quiet" data-testid="fx-filter-place" @click="byPlace(placeKey(sel), placeWord(sel))">{{ t('adminFiles.detail.filesHere', 'Every file here') }}</button>
        </div>
      </aside>
    </section>
  </div>
</template>

<style scoped>
.fx-page { padding: 24px; max-width: 1480px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.fx-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.fx-head-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.fx-title { font-size: 1.4rem; font-weight: 600; display: flex; align-items: center; gap: 8px; margin: 0; }
.fx-sub { margin: 4px 0 0; opacity: 0.75; max-width: 90ch; }
.fx-h2 { font-size: 1.05rem; font-weight: 600; margin: 0 0 8px; display: flex; align-items: center; gap: 6px; min-width: 0; }
.fx-h3 { font-size: 0.92rem; font-weight: 600; margin: 12px 0 6px; }
.fx-btn { display: inline-flex; align-items: center; gap: 6px; padding: 7px 13px; border-radius: 8px; border: 1px solid rgba(56, 189, 248, 0.5); background: rgba(56, 189, 248, 0.12); color: inherit; cursor: pointer; font: inherit; white-space: nowrap; }
.fx-btn:disabled { opacity: 0.5; cursor: default; }
.fx-btn--quiet { border-color: rgba(148, 163, 184, 0.35); background: transparent; }
.fx-icon-btn { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; flex: none; border-radius: 6px; border: 0; background: transparent; color: inherit; cursor: pointer; }
.fx-icon-btn:disabled { opacity: 0.3; cursor: default; }
.fx-icon-btn:hover:not(:disabled), .fx-btn:hover:not(:disabled) { background: rgba(56, 189, 248, 0.18); }
.fx-muted { font-size: 0.82rem; opacity: 0.72; margin: 4px 0 0; }
.fx-stale, .fx-warn { color: #fbbf24; margin: 4px 0 0; font-size: 0.86rem; }
.fx-bad { color: #fca5a5; font-size: 0.86rem; }
.fx-ok { color: #6ee7b7; margin: 4px 0 0; font-size: 0.86rem; display: flex; align-items: center; gap: 6px; }
.fx-card { min-width: 0; border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 10px; padding: 14px 16px; background: rgba(15, 23, 42, 0.35); }
.fx-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(340px, 100%), 1fr)); gap: 12px; align-items: start; }
.fx-card--wide { grid-column: 1 / -1; }
/* the two quota cards share a row of their own, each wide enough for one line per uploader */
.fx-card-pair { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(420px, 100%), 1fr)); gap: 12px; align-items: start; min-width: 0; }
.fx-big { font-size: 1.25rem; font-weight: 600; margin: 0 0 8px; font-variant-numeric: tabular-nums; }
/* the storage by kind: one bar, a 2px gap of the surface between its segments, each segment named in the legend beside it */
.fx-stack { display: flex; gap: 2px; height: 14px; border-radius: 7px; overflow: hidden; background: rgba(148, 163, 184, 0.15); }
.fx-stack-seg { flex-basis: 0; min-width: 3px; }
.fx-legend { list-style: none; margin: 10px 0 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); gap: 6px 16px; font-size: 0.84rem; }
.fx-legend li { display: flex; align-items: center; gap: 4px 6px; flex-wrap: wrap; min-width: 0; }
.fx-legend-name { flex-basis: 100%; display: flex; align-items: center; gap: 6px; min-width: 0; }
.fx-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; flex: none; }
.fx-pill { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.74rem; white-space: nowrap; border: 1px solid transparent; }
.fx-pill[data-tone="ok"] { background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.45); color: #6ee7b7; }
.fx-pill[data-tone="off"] { background: rgba(100, 116, 139, 0.12); border-color: rgba(100, 116, 139, 0.35); color: #cbd5e1; }
.fx-pill[data-tone="info"] { background: rgba(56, 189, 248, 0.12); border-color: rgba(56, 189, 248, 0.45); color: #7dd3fc; }
.fx-pill[data-tone="peer"] { background: rgba(167, 139, 250, 0.14); border-color: rgba(167, 139, 250, 0.5); color: #c4b5fd; }
.fx-store + .fx-store { margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(148, 163, 184, 0.15); }
.fx-store .fx-h3 { margin-top: 0; }
.fx-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 5px 14px; margin: 4px 0; font-size: 0.84rem; }
.fx-facts dt { opacity: 0.7; }
.fx-facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.fx-facts dd[data-ok="false"] { color: #fca5a5; font-weight: 600; }
.fx-details { margin: 6px 0 0; }
.fx-details summary { cursor: pointer; }
.fx-paths { margin: 6px 0 0; padding-left: 18px; font-size: 0.78rem; max-height: 220px; overflow: auto; }
.fx-paths code { overflow-wrap: anywhere; }
.fx-top-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr)); gap: 8px 16px; }
.fx-top-grid .fx-h3 { margin-top: 0; }
.fx-rank { margin: 0; padding-left: 20px; display: flex; flex-direction: column; gap: 3px; font-size: 0.84rem; }
.fx-rank li { display: flex; justify-content: space-between; align-items: center; gap: 8px; min-width: 0; }
.fx-num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.fx-link { display: inline-flex; align-items: center; gap: 5px; background: none; border: 0; padding: 0; color: #7dd3fc; cursor: pointer; font: inherit; text-align: left; min-width: 0; text-decoration: none; }
.fx-link:hover { text-decoration: underline; }
.fx-ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.fx-days { display: grid; grid-template-columns: auto minmax(0, 1fr); grid-template-rows: 90px auto; gap: 2px 6px; margin-top: 8px; }
.fx-days-max { font-size: 0.72rem; opacity: 0.6; align-self: start; }
.fx-days-bars { list-style: none; margin: 0; padding: 0; display: flex; align-items: flex-end; gap: 2px; height: 90px; border-bottom: 1px solid rgba(148, 163, 184, 0.3); }
.fx-day { flex: 1 1 0; height: 100%; display: flex; align-items: flex-end; min-width: 0; }
.fx-day:hover .fx-day-bar { background: #7cb6f5; }
.fx-day-bar { display: block; width: 100%; min-height: 1px; background: #338ced; border-radius: 2px 2px 0 0; }
.fx-days-axis { grid-column: 2; display: flex; justify-content: space-between; font-size: 0.72rem; opacity: 0.6; }
.fx-quota { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 0.82rem; }
.fx-quota li { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(40px, 0.6fr) auto minmax(40px, 0.6fr) auto; align-items: center; gap: 4px 8px; }
.fx-quota li > .fx-tag { grid-column: 1 / -1; justify-self: start; }
.fx-quota { container: fxquota / inline-size; }
/* a card too narrow for one line per uploader: the uploader on a line of its own, then each meter with its words */
@container fxquota (max-width: 30rem) {
  .fx-quota li { grid-template-columns: minmax(0, 1fr) auto; }
  .fx-quota li > .fx-link { grid-column: 1 / -1; }
}
.fx-meter { display: block; height: 6px; border-radius: 3px; background: rgba(148, 163, 184, 0.18); overflow: hidden; }
.fx-meter > span { display: block; height: 100%; background: #10b981; }
.fx-meter[data-tone="warn"] > span { background: #f59e0b; }
.fx-meter[data-tone="bad"] > span { background: #ef4444; }
.fx-tag { display: inline-flex; align-items: center; gap: 4px; font-size: 0.7rem; padding: 1px 7px; border-radius: 999px; border: 1px solid rgba(34, 211, 238, 0.6); color: #67e8f9; white-space: nowrap; }
.fx-tag--bad { border-color: rgba(239, 68, 68, 0.6); color: #fca5a5; }
.fx-tag--filter { font-size: 0.78rem; padding: 2px 4px 2px 9px; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
.fx-x { display: inline-flex; background: none; border: 0; color: inherit; cursor: pointer; padding: 2px; }
/* the explorer: the tree, the list and the file's detail side by side on a wide screen, one above the other below it */
.fx-explorer { display: grid; grid-template-columns: minmax(220px, 280px) minmax(0, 1fr); gap: 12px; align-items: start; }
.fx-explorer[data-detail="open"] { grid-template-columns: minmax(220px, 280px) minmax(0, 1fr) minmax(300px, 380px); }
/* a file open beside the list on a laptop: the tree and the detail give the list room */
@media (min-width: 1101px) and (max-width: 1400px) {
  .fx-explorer[data-detail="open"] { grid-template-columns: minmax(180px, 220px) minmax(0, 1fr) minmax(280px, 320px); }
}
.fx-main { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.fx-tree { position: sticky; top: 12px; max-height: calc(100vh - 24px); overflow-x: hidden; overflow-y: auto; }
.fx-tree-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.fx-tree-head .fx-h2 { margin: 0; }
.fx-tree-list { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 1px; font-size: 0.84rem; }
.fx-tree-list--in { margin: 0 0 0 14px; padding-left: 6px; border-left: 1px solid rgba(148, 163, 184, 0.2); }
.fx-node-row { display: flex; align-items: center; gap: 2px; min-width: 0; }
.fx-node { flex: 1 1 auto; display: flex; align-items: center; gap: 6px; min-width: 0; padding: 4px 6px; border-radius: 6px; border: 0; background: transparent; color: inherit; cursor: pointer; font: inherit; text-align: left; }
.fx-node:hover { background: rgba(56, 189, 248, 0.1); }
.fx-node[aria-current="true"] { background: rgba(56, 189, 248, 0.2); box-shadow: inset 2px 0 0 #38bdf8; }
.fx-node--leaf { margin-left: 30px; width: calc(100% - 30px); box-sizing: border-box; }
.fx-node-name { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fx-node-n { flex: none; font-size: 0.72rem; opacity: 0.7; font-variant-numeric: tabular-nums; white-space: nowrap; }
.fx-filters { display: flex; flex-direction: column; gap: 10px; }
.fx-search { display: flex; gap: 8px; }
.fx-search input { flex: 1 1 auto; min-width: 0; padding: 7px 10px; border-radius: 8px; border: 1px solid rgba(148, 163, 184, 0.35); background: rgba(2, 6, 23, 0.5); color: inherit; font: inherit; }
.fx-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.fx-chip { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px; border: 1px solid rgba(148, 163, 184, 0.35); background: transparent; color: inherit; cursor: pointer; font: inherit; font-size: 0.82rem; }
.fx-chip[aria-pressed="true"] { background: rgba(56, 189, 248, 0.18); border-color: rgba(56, 189, 248, 0.7); }
.fx-chip-n { font-variant-numeric: tabular-nums; opacity: 0.75; }
.fx-filter-row { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px; }
.fx-field { display: flex; flex-direction: column; gap: 3px; font-size: 0.78rem; }
.fx-field > span { opacity: 0.72; }
.fx-field input, .fx-field select { padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(148, 163, 184, 0.35); background: rgba(2, 6, 23, 0.5); color: inherit; font: inherit; font-size: 0.84rem; }
.fx-field--inline { flex-direction: row; align-items: center; gap: 6px; }
.fx-active { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.fx-list-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.fx-list-head .fx-muted { margin: 0 0 6px; }
.fx-table-wrap { overflow-x: auto; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 10px; container: fxlist / inline-size; }
.fx-table-wrap:focus-visible { outline: 2px solid rgba(56, 189, 248, 0.8); outline-offset: 2px; }
/* a table is never narrower than its words: below this width its box scrolls sideways inside the page, never the page */
.fx-table { width: 100%; min-width: 40rem; border-collapse: collapse; font-size: 0.82rem; }
.fx-table thead th { background: rgba(15, 23, 42, 0.95); text-align: left; font-weight: 600; padding: 8px; border-bottom: 1px solid rgba(148, 163, 184, 0.25); white-space: nowrap; }
.fx-table td, .fx-table tbody th { padding: 6px 8px; border-bottom: 1px solid rgba(148, 163, 184, 0.1); vertical-align: middle; text-align: left; font-weight: 400; max-width: 13rem; }
.fx-table tbody th { max-width: 18rem; }
.fx-table .fx-r { text-align: right; }
.fx-table td > .fx-ellipsis { display: block; }
.fx-state-tag { display: none; margin-left: 6px; }
/* the columns give way by the room the list has (its own box, not the screen; a file open beside it takes room too): the
   state first, and a file not stored then says so beside its name; then the place, then the time. The name, the size and
   the uploader always stay; the detail holds every field */
@container fxlist (max-width: 60rem) {
  .fx-col-state { display: none; }
  .fx-state-tag { display: inline-block; }
}
@container fxlist (max-width: 48rem) {
  .fx-col-place { display: none; }
  .fx-table { min-width: 30rem; }
}
@container fxlist (max-width: 36rem) {
  .fx-col-when { display: none; }
  .fx-table { min-width: 22rem; }
}
.fx-row { cursor: pointer; }
.fx-row:hover { background: rgba(56, 189, 248, 0.06); }
.fx-row[data-selected="true"] { background: rgba(56, 189, 248, 0.14); }
.fx-row[data-state="removed"] { opacity: 0.6; }
.fx-name { min-width: 12rem; }
.fx-row-open { display: inline-flex; align-items: center; gap: 6px; background: none; border: 0; padding: 0; color: inherit; cursor: pointer; font: inherit; text-align: left; min-width: 0; max-width: 100%; }
.fx-name-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.fx-kind-ico { flex: none; display: inline-flex; }
.fx-who { display: inline-flex; align-items: center; gap: 5px; min-width: 0; max-width: 100%; }
.fx-nowrap { white-space: nowrap; }
.fx-pager { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.fx-detail { position: sticky; top: 12px; max-height: calc(100vh - 24px); overflow: auto; }
.fx-detail-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.fx-break { overflow-wrap: anywhere; min-width: 0; }
.fx-content { margin: 4px 0 8px; }
.fx-lock { display: flex; align-items: flex-start; gap: 8px; margin: 0; padding: 8px 10px; border-radius: 8px; background: rgba(2, 6, 23, 0.45); border: 1px solid rgba(148, 163, 184, 0.25); font-size: 0.84rem; }
.fx-preview { display: block; max-width: 100%; max-height: 220px; object-fit: contain; border-radius: 8px; background: repeating-conic-gradient(rgba(148, 163, 184, 0.18) 0 25%, transparent 0 50%) 0 0 / 16px 16px; }
.fx-who-block { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; font-size: 0.86rem; }
.fx-who-block p { margin: 0; }
.fx-who-block .fx-btn { margin-top: 4px; }
.fx-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
/* below a wide screen the file's detail moves under the list, full width */
@media (max-width: 1100px) {
  .fx-explorer, .fx-explorer[data-detail="open"] { grid-template-columns: minmax(200px, 260px) minmax(0, 1fr); }
  .fx-detail { grid-column: 1 / -1; position: static; max-height: none; }
}
@media (max-width: 900px) {
  .fx-explorer, .fx-explorer[data-detail="open"] { grid-template-columns: minmax(0, 1fr); }
  .fx-tree { position: static; max-height: none; }
}
@media (max-width: 640px) {
  .fx-page { padding: 14px; }
  .fx-cards { grid-template-columns: minmax(0, 1fr); }
  .fx-search { flex-direction: column; }
  .fx-filter-row { flex-direction: column; align-items: stretch; }
  .fx-field input, .fx-field select { width: 100%; min-width: 0; }
  /* on a phone each file is a block of its own: no table wider than the screen, every field named */
  .fx-table-wrap { overflow-x: visible; border: 0; container-type: normal; }
  .fx-table { min-width: 0; }
  .fx-state-tag { display: none; }
  .fx-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .fx-table, .fx-table tbody, .fx-table tr, .fx-table td, .fx-table tbody th { display: block; width: auto; max-width: none; }
  .fx-row { border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 10px; padding: 6px 10px; margin-bottom: 8px; }
  .fx-table td, .fx-table tbody th { border: 0; padding: 3px 0; text-align: left; }
  .fx-table td::before { content: attr(data-label); display: inline-block; min-width: 6.5rem; opacity: 0.6; font-size: 0.74rem; }
  .fx-table .fx-r { text-align: left; }
  .fx-name { min-width: 0; }
}
/* on paper: the page as read, without its controls; the filters that made the list stay named above it */
@media print {
  .fx-head-actions, .fx-search, .fx-chips, .fx-filter-row, .fx-x, .fx-pager, .fx-icon-btn, .fx-who-block .fx-btn, .fx-clear { display: none; }
  .fx-explorer, .fx-explorer[data-detail="open"] { grid-template-columns: minmax(0, 1fr); }
  .fx-tree, .fx-detail { position: static; max-height: none; overflow: visible; }
  .fx-table-wrap { overflow: visible; border: 0; container-type: normal; }
  .fx-state-tag { display: none; }
  .fx-table { min-width: 0; }
  .fx-table td, .fx-table tbody th { max-width: none; white-space: normal; overflow-wrap: anywhere; }
  .fx-name-text, .fx-ellipsis { white-space: normal; overflow: visible; }
  .fx-card { break-inside: avoid; }
}
</style>
