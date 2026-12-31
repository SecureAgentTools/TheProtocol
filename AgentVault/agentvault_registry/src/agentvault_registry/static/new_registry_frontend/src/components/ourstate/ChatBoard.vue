<!--
  V0652 (ac) (order gwo_2ae43c7789db1e808ea1417f): an organization's room's status board. One board, kept fresh by the
  room's owner or the members the owner names (the current release, the open orders, what waits on the owner): in the
  console's side panel on a wide screen, else one small entry in the hosting line that takes no height of its own (a
  sheet from below on a phone, a panel over the thread on a desk; neither stays open by itself). Markdown, rendered and
  sanitized as a message is. Edit (the owner and
  the named), History (every edit, who, when, the text), and for the owner who keeps it with them. An edit made while
  someone else's landed is refused by the registry, and this says so and shows the board as it now is.
-->
<template>
  <div ref="rootEl" class="cbd" :class="{ 'cbd--entry': !!entry, 'cbd--capped': capped }" data-testid="ost-board">
    <!-- outside the side panel: the board is one word in the hosting line. Where the line has no room for the word beside its
         sentence, the word and the caret wrap out of sight and the icon stands alone (a layout rule, so it holds in every language) -->
    <button v-if="entry" ref="entryEl" type="button" class="cbd-entry" aria-haspopup="dialog" :aria-expanded="shown ? 'true' : 'false'"
            :aria-label="entryName" :title="firstLine || title" data-testid="ost-board-open" @click="shown = !shown">
      <span class="cbd-face"><Icon name="mdi:clipboard" class="cbd-icon" aria-hidden="true" /><span class="cbd-word">{{ title }}</span>
        <Icon :name="entry === 'sheet' ? 'mdi:chevron-right' : 'mdi:chevron-down'" class="cbd-caret"
              :class="{ up: entry === 'pop' && shown }" aria-hidden="true" /></span>
    </button>
    <!-- the board itself: in place (the side panel), in a phone's sheet, or in a panel over the thread -->
    <div v-show="!entry || shown" :class="entry === 'sheet' ? 'ost-sheet-veil' : entry === 'pop' ? 'cbd-pop' : 'cbd-host'"
         data-testid="ost-board-host" @click.self="shown = false">
      <div :class="entry === 'sheet' ? 'ost-sheet cbd-sheet' : entry === 'pop' ? 'cbd-pop-box' : 'cbd-host'" :role="entry ? 'dialog' : undefined"
           :aria-modal="entry === 'sheet' ? 'true' : undefined" :aria-label="entry ? title : undefined">
        <h3 v-if="entry === 'sheet'">{{ title }}</h3>
        <div class="cbd-body">
          <div v-if="text" class="cbd-text ost-md" data-testid="ost-board-text" v-html="html" />
          <p v-else class="cbd-muted" data-testid="ost-board-empty">{{ canEdit
            ? t('ourstate.board.emptyEditor', 'Nothing on the board yet: write what the room should see first (the release, the open orders, what waits on the owner).')
            : t('ourstate.board.empty', 'Nothing on the board yet.') }}</p>
          <div class="cbd-meta">
            <span v-if="board?.updated_by" class="cbd-by" data-testid="ost-board-by">{{ tp('ourstate.board.by', 'Updated by {who}, {when}', {
              who: board.updated_by.name || board.updated_by.id, when: when(board.updated_at) }) }}</span>
            <button v-if="canEdit" type="button" class="cbd-btn" data-testid="ost-board-edit" @click="startEdit">
              {{ t('ourstate.board.edit', 'Edit') }}</button>
            <button v-if="(board?.rev || 0) > 0" type="button" class="cbd-btn" data-testid="ost-board-history" @click="openHistory">
              {{ t('ourstate.board.history', 'History') }}</button>
            <button v-if="isOwner" type="button" class="cbd-btn" data-testid="ost-board-editors" @click="openEditors">
              {{ t('ourstate.board.editors', 'Who keeps it') }}</button>
          </div>
        </div>
        <div v-if="entry === 'sheet'" class="ost-sheet-btns">
          <button type="button" class="ost-btn" data-testid="ost-board-close" @click="shown = false">{{ t('common.close', 'Close') }}</button>
        </div>
      </div>
    </div>

    <!-- edit: the whole text, against the revision read -->
    <div v-if="editing" class="ost-sheet-veil" @click.self="editing = false">
      <div class="ost-sheet cbd-sheet" role="dialog" aria-modal="true" :aria-label="t('ourstate.board.editTitle', 'Edit the status board')"
           data-testid="ost-board-editor">
        <h3>{{ t('ourstate.board.editTitle', 'Edit the status board') }}<small>{{ t('ourstate.board.editSub', 'Markdown; the room sees it at once, nobody is notified') }}</small></h3>
        <textarea v-model="draft" class="ost-sheet-input cbd-area" rows="10" maxlength="4000" data-testid="ost-board-draft" />
        <p class="cbd-count">{{ draft.length }} / 4000</p>
        <p v-if="error" class="cbd-err" data-testid="ost-board-err">{{ error }}</p>
        <div class="ost-sheet-btns">
          <button class="ost-btn" data-testid="ost-board-cancel" @click="editing = false">{{ t('common.cancel', 'Cancel') }}</button>
          <button class="ost-btn ost-accept" data-testid="ost-board-save" :disabled="busy || draft.trim() === text" @click="save">
            {{ busy ? '…' : t('ourstate.board.save', 'Save the board') }}</button>
        </div>
      </div>
    </div>

    <!-- history: every edit, oldest first -->
    <div v-if="historyOpen" class="ost-sheet-veil" @click.self="historyOpen = false">
      <div class="ost-sheet cbd-sheet" role="dialog" aria-modal="true" :aria-label="t('ourstate.board.historyTitle', 'History of the status board')"
           data-testid="ost-board-history-sheet">
        <h3>{{ t('ourstate.board.historyTitle', 'History of the status board') }}</h3>
        <ReadFailedNotice v-if="historyFailed" dense :retry="openHistory"
                          :text="t('ourstate.board.historyFailed', 'The board\'s history could not be read just now.')" />
        <p v-else-if="!history" class="cbd-muted">{{ t('common.loading', 'Loading…') }}</p>
        <ol v-else class="cbd-revs">
          <li v-for="r in [...history].reverse()" :key="r.rev" class="cbd-rev" :data-testid="`ost-board-rev-${r.rev}`">
            <span class="cbd-rev-head">{{ tp('ourstate.board.rev', 'Edit {n} · {who} · {when}', {
              n: r.rev, who: r.by?.name || r.by?.id || '', when: when(r.at) }) }}</span>
            <pre class="cbd-rev-text">{{ r.text || t('ourstate.board.cleared', '(cleared)') }}</pre>
          </li>
        </ol>
        <div class="ost-sheet-btns"><button class="ost-btn" @click="historyOpen = false">{{ t('common.close', 'Close') }}</button></div>
      </div>
    </div>

    <!-- the owner names who keeps it with them -->
    <div v-if="editorsOpen" class="ost-sheet-veil" @click.self="editorsOpen = false">
      <div class="ost-sheet cbd-sheet" role="dialog" aria-modal="true" :aria-label="t('ourstate.board.editorsTitle', 'Who keeps the status board')"
           data-testid="ost-board-editors-sheet">
        <h3>{{ t('ourstate.board.editorsTitle', 'Who keeps the status board') }}<small>{{ t('ourstate.board.editorsSub', 'You always do; these keep it with you while they belong to the organization') }}</small></h3>
        <ReadFailedNotice v-if="membersFailed" dense :retry="openEditors" data-testid="ost-board-members-failed"
                          :text="t('ourstate.board.candidatesFailed', 'The organization\'s members could not be read just now.')" />
        <ReadFailedNotice v-if="agentsFailed" dense :retry="openEditors" data-testid="ost-board-agents-failed"
                          :text="t('ourstate.board.agentsFailed', 'The organization\'s agents could not be read just now.')" />
        <p v-if="!candidates && !(membersFailed && agentsFailed)" class="cbd-muted">{{ t('common.loading', 'Loading…') }}</p>
        <div v-else-if="candidates" class="cbd-cands">
          <label v-for="c in candidates" :key="c.key" class="cbd-cand" :data-testid="`ost-board-cand-${c.key}`">
            <input v-model="picked" type="checkbox" :value="c.key" />
            <span class="cbd-cand-name">{{ c.name }}<small>{{ c.kind === 'agent' ? t('ourstate.board.agent', 'agent') : t('ourstate.board.member', 'member') }}</small></span>
          </label>
          <p v-if="!candidates.length && !membersFailed && !agentsFailed" class="cbd-muted">
            {{ t('ourstate.board.noCandidates', 'Nobody else is in the organization yet.') }}</p>
        </div>
        <p v-if="error" class="cbd-err">{{ error }}</p>
        <div class="ost-sheet-btns">
          <button class="ost-btn" @click="editorsOpen = false">{{ t('common.cancel', 'Cancel') }}</button>
          <button class="ost-btn ost-accept" data-testid="ost-board-editors-save" :disabled="busy || !candidates" @click="saveEditors">
            {{ busy ? '…' : t('ourstate.board.editorsSave', 'Save') }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { chatApi } from '@/services/api/chat'
import { organizationService } from '@/services/api/organizationService'
import { appLocale } from '@/services/appLocale'
import { renderMarkdown } from '@/services/chat/messageText'
import { boardFirstLine } from '@/services/chat/sidePanel'
import { useEscapeClose } from '@/composables/useEscapeClose'
import { useI18n } from '@/composables/useI18n'

interface RoomBoard {
  text: string
  rev: number
  updated_at: string | null
  updated_by: { ptype: string; id: string; name: string | null } | null
  can_edit: boolean
  editors?: Array<{ key: string; name: string | null }>
}

const props = withDefaults(defineProps<{
  board: RoomBoard | null
  token: string
  conversationId: string
  orgId?: string
  /** outside the side panel: an entry in the hosting line; the board opens as a sheet (a phone) or over the thread (a desk) */
  entry?: '' | 'sheet' | 'pop'
  /** V0657 (h): in the side panel, the text keeps its own scroll under a height cap, so what follows stays in view */
  capped?: boolean
}>(), { orgId: '', entry: '', capped: false })
const emit = defineEmits<{ (e: 'update', board: RoomBoard): void }>()
const { t, tp } = useI18n()

const text = computed(() => String(props.board?.text || ''))
const canEdit = computed(() => !!props.board?.can_edit)
const isOwner = computed(() => Array.isArray(props.board?.editors))
const html = computed(() => (text.value ? renderMarkdown(text.value) : ''))
const title = computed(() => t('ourstate.board.title', 'Status board'))
/* the entry's hover and its name for a screen reader carry the board's first line (the one rule of the side panel's too) */
const firstLine = computed(() => boardFirstLine(text.value))
const entryName = computed(() => (firstLine.value ? `${title.value}: ${firstLine.value}` : title.value))
/* never kept: nothing stays over the thread by itself, and another room starts closed */
const shown = ref(false)
const rootEl = ref<HTMLElement | null>(null)
const entryEl = ref<HTMLButtonElement | null>(null)
function pressedOutside(e: Event) { if (!rootEl.value?.contains(e.target as Node)) shown.value = false }
watch(shown, (v) => {
  if (v && props.entry === 'pop') document.addEventListener('pointerdown', pressedOutside, true)
  else document.removeEventListener('pointerdown', pressedOutside, true)
})
watch(() => props.conversationId, () => { shown.value = false })
onBeforeUnmount(() => document.removeEventListener('pointerdown', pressedOutside, true))

function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

const busy = ref(false)
const error = ref('')
const editing = ref(false)
const draft = ref('')
function startEdit() { shown.value = false; draft.value = text.value; error.value = ''; editing.value = true }
async function save() {
  busy.value = true
  error.value = ''
  try {
    const r = await chatApi.putBoard(props.token, props.conversationId, draft.value, Number(props.board?.rev || 0))
    if (r?.board) emit('update', r.board)
    editing.value = false
  } catch (e: any) {
    if (e?.status === 409) {
      // someone else's edit landed first: show the board as it now is, keep the draft to merge by hand
      error.value = t('ourstate.board.conflict', 'Someone else changed the board while you edited. It shows their version now; your text is still here to merge.')
      try { const b = await chatApi.getBoard(props.token, props.conversationId); if (b) emit('update', b) } catch { /* the error says enough */ }
    } else error.value = e?.detail || String(e?.message || e)
  } finally { busy.value = false }
}

const historyOpen = ref(false)
const history = ref<any[] | null>(null)
const historyFailed = ref(false)
async function openHistory() {
  shown.value = false
  historyOpen.value = true
  historyFailed.value = false
  history.value = null
  try { history.value = (await chatApi.boardHistory(props.token, props.conversationId))?.revisions || [] }
  catch { historyFailed.value = true }
}

const editorsOpen = ref(false)
const candidates = ref<Array<{ key: string; name: string; kind: 'agent' | 'member' }> | null>(null)
const membersFailed = ref(false)
const agentsFailed = ref(false)
const picked = ref<string[]>([])
async function openEditors() {
  shown.value = false
  editorsOpen.value = true
  membersFailed.value = agentsFailed.value = false
  candidates.value = null
  error.value = ''
  picked.value = (props.board?.editors || []).map((e) => e.key)
  // V0691: the organization's own people, not the room's member sheet: a room that takes members from other registries
  // has no sheet (409). What one read gave is offered when the other failed; a keeper of the missing kind stays ticked.
  const [mem, pres] = await Promise.allSettled([
    props.orgId ? organizationService.listMembers(props.orgId) : Promise.resolve([]),
    props.orgId ? organizationService.getOrgPresence(props.orgId) : Promise.resolve({ agents: [] } as any),
  ])
  membersFailed.value = mem.status === 'rejected'
  agentsFailed.value = pres.status === 'rejected'
  if (membersFailed.value && agentsFailed.value) return
  const out: Array<{ key: string; name: string; kind: 'agent' | 'member' }> = []
  for (const m of (mem.status === 'fulfilled' && mem.value) || []) {
    if (m.role !== 'owner' && m.is_active !== false)
      out.push({ key: `dev:${m.developer_id}`, name: m.developer_name || `dev ${m.developer_id}`, kind: 'member' })
  }
  for (const a of (pres.status === 'fulfilled' && pres.value?.agents) || [])
    out.push({ key: `agt:${String(a.did).toLowerCase()}`, name: a.name || a.did, kind: 'agent' })
  candidates.value = out
}
async function saveEditors() {
  busy.value = true
  error.value = ''
  try {
    const b = await chatApi.putBoardEditors(props.token, props.conversationId, picked.value)
    if (b) emit('update', b)
    editorsOpen.value = false
  } catch (e: any) { error.value = e?.detail || String(e?.message || e) }
  finally { busy.value = false }
}

useEscapeClose(shown, () => { shown.value = false; entryEl.value?.focus() })
useEscapeClose(editing, () => { editing.value = false })
useEscapeClose(historyOpen, () => { historyOpen.value = false })
useEscapeClose(editorsOpen, () => { editorsOpen.value = false })
defineExpose({ startEdit })
</script>

<style scoped>
.cbd { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
/* the entry: one word on the hosting line's own height; it never makes that line taller, and it takes only what the line's
   sentence leaves (flex-basis 0, no wider than its word) */
.cbd--entry { flex: 1 1 0; min-width: 25px; max-width: max-content; flex-direction: row; align-items: center; gap: 0; }
.cbd-entry { position: relative; display: flex; flex: 1 1 auto; min-width: 0; align-items: center; height: 16px; padding: 0 10px 0 2px;
  border: 0; background: none; color: inherit; font: inherit; font-size: .74rem; line-height: 16px; white-space: nowrap; cursor: pointer; }
.cbd-entry::after { content: ''; position: absolute; inset: -7px 0; }
.cbd-face { display: flex; flex: 1 1 auto; flex-wrap: wrap; align-items: center; column-gap: 5px; min-width: 13px; height: 16px; overflow: hidden; }
.cbd-face > * { height: 16px; }
.cbd-icon { flex: none; width: 13px; opacity: .8; }
.cbd-entry:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: 2px; border-radius: 4px; }
.cbd-word { opacity: .85; }
.cbd-host { display: contents; }
/* a desk: the board lies over the thread, under the line its entry stands in (the line is the positioned box) */
.cbd-pop { position: absolute; top: 100%; left: 0; right: 0; z-index: 45; display: flex; justify-content: center; padding: 0 8px; pointer-events: none; }
.cbd-pop-box { pointer-events: auto; width: 100%; max-width: 760px; max-height: max(28vh, 160px); overflow-y: auto; overscroll-behavior: contain;
  display: flex; flex-direction: column; gap: 6px; padding: 10px 14px; text-align: left; background: var(--surface-1, #16181d);
  border: 1px solid var(--border-color, rgba(128, 128, 128, .25)); border-radius: 0 0 12px 12px; box-shadow: 0 18px 40px rgba(0, 0, 0, .45); }
/* V0657 (h): in the side panel a long board scrolls inside itself; its buttons and the sections below stay in view */
.cbd--capped .cbd-text { max-height: min(32vh, 280px); overflow-y: auto; overscroll-behavior: contain; padding-right: 4px; }
.cbd-caret { flex: none; width: 14px; height: 14px; opacity: .55; transition: transform .15s; }
.cbd-caret.up { transform: rotate(180deg); }
.cbd-body { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.cbd-text { font-size: .86rem; line-height: 1.5; overflow-wrap: anywhere; }
.cbd-text :deep(p) { margin: 0 0 6px; }
.cbd-text :deep(ul), .cbd-text :deep(ol) { margin: 0 0 6px; padding-left: 1.2em; }
.cbd-text :deep(h1), .cbd-text :deep(h2), .cbd-text :deep(h3) { margin: 4px 0; font-size: .9rem; }
.cbd-muted { margin: 0; font-size: .8rem; color: #8b96a5; }
.cbd-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; }
.cbd-by { flex: 1 1 auto; min-width: 0; font-size: .7rem; color: #8b96a5; }
.cbd-btn { min-height: 32px; padding: 0 10px; border-radius: 8px; border: 1px solid var(--nc-border-strong, #343a4d); background: none;
  color: inherit; font-size: .74rem; cursor: pointer; }
@media (pointer: coarse) {
  .cbd-btn { min-height: 44px; }
  /* a finger's 44 px reach past the line's edges without taking height */
  .cbd-entry::after { inset: -14px -10px; }
}
/* the chat's sheet, as the thread draws its own (its scoped rules do not reach a child component) */
.ost-sheet-veil { position: fixed; inset: 0; background: rgba(0,0,0,.5); display: flex; align-items: flex-end; justify-content: center; z-index: 60; }
.ost-sheet { width: 100%; max-width: 560px; max-height: 82vh; overflow-y: auto; background: var(--surface-1, #16181d); border-radius: 16px 16px 0 0;
  padding: 16px 16px calc(16px + env(safe-area-inset-bottom)); display: flex; flex-direction: column; gap: 10px; }
@media (min-width: 900px) {
  .ost-sheet-veil { align-items: center; padding: 32px; z-index: 10500; }
  .ost-sheet { max-height: min(80vh, 760px); border-radius: 16px; padding-bottom: 18px;
               border: 1px solid var(--border-color, rgba(128,128,128,.25)); box-shadow: 0 24px 64px rgba(0,0,0,.55); }
}
.ost-sheet-btns { display: flex; gap: 8px; justify-content: flex-end; }
.ost-sheet-input { width: 100%; min-height: 44px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border-color, rgba(128,128,128,.3));
  background: none; color: inherit; font: inherit; font-size: 16px; box-sizing: border-box; }
.ost-btn { min-height: 44px; padding: 0 18px; border-radius: 10px; border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: none;
  color: inherit; font-weight: 600; cursor: pointer; }
.ost-accept { background: var(--primary-color, #4fd8c4); color: #06211d; border-color: transparent; }
.ost-btn:disabled { opacity: .4; cursor: not-allowed; filter: saturate(.4); }
.cbd-sheet h3 { margin: 0; font-weight: 400; }
.cbd-sheet h3 small { display: block; margin-top: 3px; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .6rem;
  letter-spacing: .12em; text-transform: uppercase; color: #8b96a5; }
.cbd-area { min-height: 220px; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 14px; line-height: 1.5; resize: vertical; }
.cbd-count { margin: 0; font-size: .7rem; color: #8b96a5; text-align: right; font-variant-numeric: tabular-nums; }
.cbd-err { margin: 0; font-size: .82rem; color: var(--warning-color, #f59e0b); }
.cbd-revs { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.cbd-rev { padding: 8px 0; border-bottom: 1px solid var(--nc-border-subtle, #232833); }
.cbd-rev:last-child { border-bottom: 0; }
.cbd-rev-head { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .66rem; color: #8b96a5; }
.cbd-rev-text { margin: 4px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: .8rem; color: #c4ccd6; font-family: inherit; }
.cbd-cands { display: flex; flex-direction: column; }
.cbd-cand { display: flex; align-items: center; gap: 10px; min-height: 44px; border-bottom: 1px solid var(--nc-border-subtle, #232833); cursor: pointer; }
.cbd-cand-name { display: flex; flex-direction: column; font-size: .9rem; }
.cbd-cand-name small { font-size: .7rem; color: #8b96a5; }
</style>
