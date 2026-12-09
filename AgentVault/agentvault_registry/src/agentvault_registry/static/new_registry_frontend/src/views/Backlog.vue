<!--
  V0677 77-B3 (sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B3): the Backlog tab, #/code-changes/backlog, a fourth tab beside Changes, Propose and
  Track for a linked, active code host account. It reads part B1's rail (GET /developers/me/backlog): the protocol's backlog and the backlog of every organization the
  person belongs to, with a scope switch, filters with the rail's counts, the items as cards, a raised hand ("I would take this", once per person) and the propose
  form. The page reads the person's code host link FIRST (V0678 Group B): with no link, or a closed account, it is the sentence and the link control as the
  page's state, and the backlog is never asked (the registry answers that read 403 by design, and a refusal on a page is not a failed read); a paused account
  reads and does not act. A registry's own 403 (a link that could not be read here) still shows its sentence. The registry decides every act again; nothing
  here moves a unit.
-->
<template>
  <div class="bl" data-testid="bl-root">
    <CodeChangesTabs current="code-changes-backlog" />

    <header class="bl-hero" data-tour="bl-hero">
      <span class="bl-eyebrow">{{ t('backlog.eyebrow', 'Governed code') }}</span>
      <h1>{{ t('backlog.title', 'Backlog') }}</h1>
      <p class="bl-lede">{{ t('backlog.lede', 'The work the protocol and your organizations want done. An item costs nothing until a decider schedules it; then it becomes a Guild order, with its bounty held and its test attached.') }}</p>
      <GovernedElsewhere v-if="elsewhere" :view="elsewhere" />
    </header>

    <div v-if="loading && !page && !refusal" class="bl-note" role="status" data-testid="bl-loading">{{ t('backlog.loading', 'Reading the backlog') }}</div>

    <section v-else-if="refusal" class="bl-card bl-nolink" data-testid="bl-nolink" data-tour="bl-nolink">
      <p>{{ refusal.sentence }}</p>
      <RepoAccountLink v-if="refusal.code === 'repo_account_required'" :status="repo" @linked="onLinked" />
    </section>

    <div v-else-if="listError" class="bl-error" role="alert" data-testid="bl-error">
      <p>{{ t('backlog.listError', 'The backlog could not be read; try again.') }}</p>
      <button type="button" class="bl-btn" data-testid="bl-retry" @click="load()">{{ t('backlog.retry', 'Try again') }}</button>
    </div>

    <template v-else-if="page">
      <p v-if="!page.can_act && !elsewhere" class="bl-note" data-testid="bl-readonly">{{ readOnlyWords }}</p>

      <div class="bl-scopes" role="group" :aria-label="t('backlog.scope.aria', 'Whose backlog')" data-testid="bl-scopes" data-tour="bl-scopes">
        <button v-for="s in scopes" :key="s.key" type="button" class="bl-scope" :class="{ on: scope === s.key }" :aria-pressed="scope === s.key ? 'true' : 'false'"
          :data-testid="`bl-scope-${s.key}`" @click="setScope(s.key)">
          {{ s.label }}<span v-if="s.count !== undefined" class="bl-count">{{ s.count }}</span>
        </button>
      </div>

      <div class="bl-filters">
        <div v-for="g in facetGroups" :key="g.facet" class="bl-facet" role="group" :aria-label="g.label">
          <span class="bl-facet-k">{{ g.label }}</span>
          <button v-for="v in g.values" :key="v" type="button" class="bl-filter" :class="{ on: chosen[g.facet] === v }"
            :aria-pressed="chosen[g.facet] === v ? 'true' : 'false'" :data-testid="`bl-f-${g.facet}-${v}`" @click="toggle(g.facet, v)">
            {{ g.word(v) }} <span class="bl-count">{{ page.counts?.[g.facet]?.[v] ?? 0 }}</span>
          </button>
        </div>
        <label class="bl-path">
          <span class="bl-facet-k">{{ t('backlog.filters.path', 'Path') }}</span>
          <input v-model.trim="pathDraft" type="text" maxlength="300" spellcheck="false" :placeholder="t('backlog.filters.pathHint', 'views/GuildBoard.vue')"
            data-testid="bl-f-path" @keydown.enter.prevent="applyPath" @blur="applyPath" />
        </label>
      </div>

      <div class="bl-bar">
        <h2>{{ tp('backlog.list.title', '{n} items', { n: page.total }) }}</h2>
        <button v-if="page.can_act && !proposing" type="button" class="bl-btn primary" data-testid="bl-propose-open" @click="proposing = true">
          {{ t('backlog.propose.open', 'Propose an item') }}</button>
      </div>
      <BacklogPropose v-if="proposing" :organizations="page.organizations || []" @done="onProposed" @cancel="proposing = false" />
      <p v-if="proposed" class="bl-note ok" role="status" data-testid="bl-proposed">
        {{ t('backlog.propose.doneNote', 'Proposed. Its deciders accept it, or drop it with a reason.') }}
        <RouterLink :to="{ name: 'code-changes-backlog-item', params: { itemId: proposed.id } }">{{ proposed.title }}</RouterLink>
      </p>
      <p v-if="actError" class="bl-error" role="alert" data-testid="bl-act-error">{{ actError }}</p>

      <p v-if="!page.items.length" class="bl-note" data-testid="bl-none" data-tour="bl-none">{{ t('backlog.list.none', 'No item here.') }}</p>
      <ul v-else class="bl-grid" data-testid="bl-list" data-tour="bl-list">
        <li v-for="it in page.items" :key="it.id" class="bl-card bl-item" :data-testid="`bl-card-${it.id}`">
          <header class="bl-item-h">
            <RouterLink :to="{ name: 'code-changes-backlog-item', params: { itemId: it.id } }" class="bl-item-title">{{ it.title }}</RouterLink>
            <span class="bl-chips">
              <span class="bl-chip" :data-state="it.state" :data-order="orderWord(it) || undefined">{{ orderChip(it, t) || stateWord(it.state) }}</span>
              <span class="bl-chip dim">{{ kindWord(it.kind) }} · {{ sizeWord(it.size) }}</span>
              <span v-if="it.security_sensitive" class="bl-chip warn">{{ t('backlog.sensitive', 'Security-sensitive') }}</span>
            </span>
          </header>
          <p class="bl-where">{{ whose(it) }}</p>
          <p v-if="it.paths.length" class="bl-paths"><code v-for="p in it.paths.slice(0, 3)" :key="p" :title="p">{{ p }}</code>
            <span v-if="it.paths.length > 3" class="bl-more">{{ tp('backlog.morePaths', '+{n} more', { n: it.paths.length - 3 }) }}</span></p>
          <dl class="bl-meta">
            <div v-if="it.suggested_bounty !== null"><dt>{{ t('backlog.suggested', 'Suggested bounty') }}</dt><dd>{{ it.suggested_bounty }}</dd></div>
            <div v-if="it.proposer"><dt>{{ t('backlog.proposer', 'Proposed by') }}</dt><dd>{{ it.proposer }}</dd></div>
            <div><dt>{{ t('backlog.hands', 'Hands') }}</dt><dd :data-testid="`bl-hands-${it.id}`">{{ it.hands }}</dd></div>
          </dl>
          <!-- V0679 79-LO: an order no longer live, in one line with its end time -->
          <p v-if="orderLine(it, t, tp, fmtDateTime)" class="bl-order-line" :data-testid="`bl-order-line-${it.id}`">{{ orderLine(it, t, tp, fmtDateTime) }}</p>
          <div class="bl-acts">
            <button v-if="canRaiseHand(it, !!page.can_act)" type="button" class="bl-btn" :disabled="busy === it.id" :data-testid="`bl-hand-${it.id}`" @click="hand(it)">
              {{ t('backlog.hand', 'I would take this') }}</button>
            <span v-else-if="it.my_hand" class="bl-mine">{{ t('backlog.handRaised', 'Your hand is raised') }}</span>
            <RouterLink v-if="it.links.order_id" :to="{ path: '/guild', query: { order: it.links.order_id } }" class="bl-link">{{ t('backlog.order', 'Its Guild order') }}</RouterLink>
          </div>
        </li>
      </ul>
      <button v-if="page.items.length < page.total" type="button" class="bl-btn" data-testid="bl-more" :disabled="loading" @click="more">
        {{ t('backlog.list.more', 'Show more') }}</button>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import CodeChangesTabs from '@/components/codeChanges/CodeChangesTabs.vue'
import GovernedElsewhere from '@/components/codeChanges/GovernedElsewhere.vue'
import RepoAccountLink from '@/components/codeChanges/RepoAccountLink.vue'
import BacklogPropose from '@/components/backlog/BacklogPropose.vue'
import { useI18n } from '@/composables/useI18n'
import { refreshBacklogTab } from '@/composables/useBacklogTab'
import { myBacklog, raiseHand, refusalOf, type BacklogItem, type BacklogPage } from '@/services/api/backlog'
import { getRepoAccount, type RepoAccountStatus } from '@/services/api/repoAccount'
import { KINDS, SIZES, STATES, canRaiseHand, linkGate, scopeQuery, type LinkGate } from '@/services/backlog/view'
import { orderChip, orderLine, orderWord } from '@/services/backlog/orderLine'   // V0679 79-LO
import { fmtDateTime } from '@/services/cockpit/num'
import { useBacklogWords } from '@/services/backlog/words'

const PAGE = 50
const { t, tp } = useI18n()

const { stateWord, kindWord, sizeWord } = useBacklogWords()

const page = ref<BacklogPage | null>(null)
const loading = ref(true)
const listError = ref(false)
const refusal = ref<{ code: string | null; sentence: string } | null>(null)
const repo = ref<RepoAccountStatus | null>(null)
const scope = ref('all')
const chosen = reactive<Record<'state' | 'kind' | 'size', string | null>>({ state: null, kind: null, size: null })
const pathDraft = ref('')
const path = ref('')
const proposing = ref(false)
const proposed = ref<BacklogItem | null>(null)
const actError = ref('')
const busy = ref<string | null>(null)

const elsewhere = computed(() => {
  const a = page.value?.authority
  return a && a.governing_here === false ? { readOnly: true, sentence: a.sentence || '', link: a.console } : null
})
const readOnlyWords = computed(() => (page.value?.link?.state === 'paused'
  ? t('backlog.readonly.paused', 'Your repository account is paused: you read the backlog, and act on it again once the account is active.')
  : t('backlog.readonly.other', 'You read the backlog here; acting on it needs an active account.')))
const scopes = computed(() => [
  { key: 'all', label: t('backlog.scope.all', 'All'), count: page.value ? (page.value.counts?.scope?.protocol ?? 0) + (page.value.counts?.scope?.organization ?? 0) : undefined },
  { key: 'protocol', label: t('backlog.scope.protocol', 'The protocol'), count: page.value?.counts?.scope?.protocol },
  ...(page.value?.organizations || []).map((o) => ({ key: o.id, label: o.name || o.id, count: undefined as number | undefined })),
])
const facetGroups = computed(() => [
  { facet: 'state' as const, label: t('backlog.filters.state', 'State'), values: STATES as readonly string[], word: stateWord },
  { facet: 'kind' as const, label: t('backlog.filters.kind', 'Kind'), values: KINDS as readonly string[], word: kindWord },
  { facet: 'size' as const, label: t('backlog.filters.size', 'Size'), values: SIZES as readonly string[], word: sizeWord },
])
const whose = (it: BacklogItem) => (it.scope === 'protocol'
  ? t('backlog.scope.protocolItem', 'The protocol')
  : [it.organization?.name || it.organization?.id, it.line?.slug].filter(Boolean).join(' · '))

const query = (offset = 0) => ({ ...scopeQuery(scope.value), state: chosen.state || undefined, kind: chosen.kind || undefined, size: chosen.size || undefined,
  path: path.value || undefined, limit: PAGE, offset })

// V0678 Group B: the sentence for a link that does not let the person read here; the same words as the registry's (services/backlog.py NO_LINK, CLOSED)
function gateWords(g: LinkGate): string {
  if (g.code === 'repo_account_closed') return t('backlog.gate.closed', 'Your repository account is closed: the backlog\'s acts are over for it.')
  const words = t('backlog.gate.noLink', 'The backlog opens once your account is linked to the code host: press Link repository account on the Code changes page.')
  return g.notOpen ? `${words} ${t('backlog.gate.notOpen', 'Repository accounts are not open on this registry, so nothing can be linked here.')}` : words
}

async function load(offset = 0) {
  loading.value = true
  listError.value = false
  actError.value = ''
  if (!offset) {                       // the person's link first: no link, or a closed one, is the page's state and the backlog is not asked
    try { repo.value = await getRepoAccount() } catch { repo.value = null }
    const gate = linkGate(repo.value)
    if (gate) {
      refusal.value = { code: gate.code, sentence: gateWords(gate) }
      page.value = null
      loading.value = false
      return
    }
  }
  try {
    const next = await myBacklog(query(offset))
    refusal.value = null
    page.value = offset && page.value ? { ...next, items: [...page.value.items, ...next.items] } : next
  } catch (e) {
    const r = refusalOf(e)
    if (r.status === 403 || r.status === 404) {
      refusal.value = { code: r.code, sentence: r.sentence }
      if (r.code === 'repo_account_required') { try { repo.value = await getRepoAccount() } catch { repo.value = null } }
    } else listError.value = true
  } finally {
    loading.value = false
  }
}
const more = () => load(page.value?.items.length || 0)
function setScope(k: string) { if (scope.value !== k) { scope.value = k; void load() } }
function toggle(facet: 'state' | 'kind' | 'size', v: string) { chosen[facet] = chosen[facet] === v ? null : v; void load() }
function applyPath() { if (pathDraft.value !== path.value) { path.value = pathDraft.value; void load() } }

async function hand(it: BacklogItem) {
  busy.value = it.id
  actError.value = ''
  try {
    const next = await raiseHand(it.id)
    const fresh = next && next.id ? next : { ...it, hands: it.hands + 1, my_hand: true }
    if (page.value) page.value = { ...page.value, items: page.value.items.map((x) => (x.id === it.id ? fresh : x)) }
  } catch (e) {
    actError.value = refusalOf(e).sentence || t('backlog.actError', 'That did not go through; try again.')
  } finally {
    busy.value = null
  }
}
function onProposed(it: BacklogItem) { proposing.value = false; proposed.value = it; void load() }
function onLinked() { refreshBacklogTab(); void load() }

onMounted(() => { void load() })
</script>

<style scoped>
.bl { --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210); --muted: #8b97a8; max-width: 1180px; margin: 0 auto; padding: 0 16px 48px; color: #e8eaed; }
.bl-hero { padding: 22px 0 8px; }
.bl-eyebrow { font: 600 11px/1 'IBM Plex Mono', monospace; letter-spacing: .08em; text-transform: uppercase; color: var(--cyan); }
.bl-hero h1 { margin: 8px 0 6px; font-size: 28px; font-weight: 600; }
.bl-lede { max-width: 760px; margin: 0; color: var(--muted); line-height: 1.55; }
.bl-card { border: 1px solid rgba(var(--cyan-rgb), .16); border-radius: 10px; background: rgba(255, 255, 255, .02); padding: 14px 16px; }
.bl-nolink { margin-top: 16px; display: grid; gap: 10px; }
.bl-nolink p { margin: 0; line-height: 1.5; }
.bl-note { margin: 12px 0; color: var(--muted); }
.bl-note.ok { color: #9fe8c8; }
.bl-error { margin: 12px 0; color: #ff9b8a; }
.bl-scopes, .bl-facet { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.bl-scopes { margin: 14px 0 10px; }
.bl-filters { display: grid; gap: .55rem; margin-bottom: 12px; }
.bl-facet-k { min-width: 46px; font: 600 11px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }
.bl-scope, .bl-filter { min-height: 32px; padding: 0 12px; border-radius: 999px; border: 1px solid rgba(var(--cyan-rgb), .22); background: none; color: var(--muted); font: inherit; font-size: 13px; cursor: pointer; }
.bl-scope.on, .bl-filter.on { color: #04141a; background: var(--cyan); border-color: transparent; font-weight: 600; }
.bl-count { margin-left: 6px; font-variant-numeric: tabular-nums; opacity: .8; }
.bl-path { display: flex; align-items: center; gap: .4rem; }
.bl-path input { min-height: 32px; min-width: 260px; padding: 0 10px; border-radius: 6px; border: 1px solid rgba(var(--cyan-rgb), .22); background: rgba(0, 0, 0, .25); color: inherit; font: 13px 'IBM Plex Mono', monospace; }
.bl-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin: 16px 0 10px; }
.bl-bar h2 { margin: 0; font-size: 18px; font-weight: 600; }
.bl-btn { min-height: 34px; padding: 0 14px; border-radius: 6px; border: 1px solid rgba(var(--cyan-rgb), .35); background: none; color: var(--cyan); font: inherit; font-weight: 600; cursor: pointer; }
.bl-btn.primary { background: var(--cyan); color: #04141a; border-color: transparent; }
.bl-btn:disabled { opacity: .5; cursor: default; }
.bl-grid { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); }
.bl-item { display: grid; gap: 8px; align-content: start; }
.bl-item-h { display: grid; gap: 6px; }
.bl-item-title { color: #e8eaed; font-weight: 600; text-decoration: none; line-height: 1.35; }
.bl-item-title:hover, .bl-item-title:focus-visible { color: var(--cyan); }
.bl-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.bl-chip { padding: 3px 8px; border-radius: 999px; font: 600 11px/1.2 'IBM Plex Mono', monospace; background: rgba(var(--cyan-rgb), .12); color: var(--cyan); }
.bl-chip.dim { background: rgba(255, 255, 255, .06); color: var(--muted); }
.bl-chip.warn { background: rgba(255, 176, 32, .14); color: #ffc46b; }
.bl-where { margin: 0; color: var(--muted); font-size: 13px; }
.bl-paths { margin: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.bl-paths code { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: #c8d3e0; }
.bl-more { color: var(--muted); font-size: 12px; }
.bl-meta { margin: 0; display: flex; flex-wrap: wrap; gap: 14px; }
.bl-meta div { display: grid; gap: 2px; }
.bl-meta dt { font: 600 10px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }
.bl-meta dd { margin: 0; font-variant-numeric: tabular-nums; }
.bl-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.bl-mine { color: #9fe8c8; font-size: 13px; }
.bl-link { color: var(--cyan); font-size: 13px; }
.bl-order-line { margin: 6px 0 0; font-size: 13px; color: var(--muted); }   /* V0679 79-LO */
</style>
