<!--
  V0677 77-W2a (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6, part W2, its list half): the work desk. One list of work from part W1's read
  (GET /work-items): a Guild order and the contract it opened are one row, a contract with no order a row of its own. Tabs as addresses (#/guild, #/guild/my-work,
  my-orders, contracts, settled, all), filters on the left that are part of the address, the table, a row chosen by the address (?item=, or the board's own
  ?order=), cursor paging. The never-do list is this view's contract: a party by name with its firm and home registry, never an address or a DID; a read that
  failed is its sentence, never an empty list or a 0; an address already sent keeps landing on its row. The pane shows the row's facts and its doors; the
  release and reject come with the detail pane's part. House rules: theme colours only, hairlines, one accent, status by shape, mono uppercase labels.
-->
<template>
  <div class="wd" :class="{ narrow }" data-testid="wd-root">
    <nav ref="tabs" class="wd-tabs" :aria-label="t('guildDesk.tabs.aria', 'The Guild')" data-tour="wd-tabs">
      <template v-for="tb in shownTabs" :key="tb.key">
        <RouterLink :to="tabTo(tb.key)" class="wd-tab" :class="{ on: tab === tb.key && !page }"
          :aria-current="tab === tb.key && !page ? 'page' : undefined" :data-testid="`wd-tab-${tb.key}`">{{ tb.label }}</RouterLink>
        <!-- 90-GW: the other registries' open tasks are a page of the desk (?view=network) -->
        <RouterLink v-if="tb.key === 'board'" :to="{ name: 'guild', query: { view: 'network' } }" class="wd-tab" :class="{ on: page === 'network' }"
          :aria-current="page === 'network' ? 'page' : undefined" data-testid="wd-tab-network">{{ t('guild.tab.network', 'Network') }}</RouterLink>
      </template>
      <RouterLink v-if="signedIn" :to="{ name: 'guild', query: { view: 'post' } }" class="wd-tab wd-post" :class="{ on: page === 'post' }"
        :aria-current="page === 'post' ? 'page' : undefined" data-testid="wd-post" data-tour="guild-post">{{ t('guildDesk.post', 'Post a task') }}</RouterLink>
    </nav>
    <!-- V0679 79-GP (B1): the desk re-reads while it is on screen; the time of the last read is said, and a re-read that failed says so over the rows -->
    <p v-if="readAt && !noList" class="wd-read" :class="{ stale: !!pollFailed }" data-testid="wd-read-at" role="status">
      {{ pollFailed ? tp('guildDesk.read.stale', 'Read {time}; the next read failed: {why}', { time: readAt, why: pollFailed }) : tp('guildDesk.read.at', 'Read {time}', { time: readAt }) }}
    </p>

    <!-- V0689 89-CP: the Contracts tab is the contracts' own pages (components/contracts): the list with its pane, and by address the form of a
         new one (?view=new), the open offers (?view=offers) and the templates (?view=templates) -->
    <!-- 90-GW: "Post a task" and "Network" are pages of the desk, each its own address -->
    <PostTask v-if="page === 'post'" />
    <NetworkTasks v-else-if="page === 'network'" />
    <template v-else-if="onContracts">
      <ContractForm v-if="q.view === 'new'" />
      <OpenOffers v-else-if="q.view === 'offers'" />
      <template v-else-if="templatesView">
        <nav><RouterLink :to="viewTo(null)" class="wd-link" data-testid="wd-view-contracts">‹ {{ t('contracts.page.back', 'Contracts') }}</RouterLink></nav>
        <TemplatesTab @minted="onMinted" />
      </template>
      <ContractsDesk v-else />
    </template>

    <div v-else class="wd-body" :class="{ chosen: !!selected || !!itemError }">
      <!-- V0679 79-GP (B2, B3): the filters behind one button at every width, above the work, never a column of their own; each group only where
           it can change what this tab shows -->
      <!-- 92-FN: the open tasks are searched and sorted by the bar; the address carries it -->
      <TaskSearch v-if="tab === 'board'" :model-value="ask" :tests="served.tests" :agent="fitsAble ? actingName : ''" @update:model-value="setAsk" />
      <p v-if="fitsRefused" class="wd-note" data-testid="wd-fits-refused">{{ fitsRefused }}</p>
      <FitWatch v-if="tab === 'board' && fitsDid" :key="fitsDid" :agent="fitsDid" :name="actingName" />
      <details class="wd-filters" :aria-label="t('guildDesk.filters.aria', 'Filters')" data-testid="wd-filters" data-tour="wd-filters">
        <summary class="wd-k">{{ t('guildDesk.filters.title', 'Filters') }}<span v-if="filterCount" class="wd-fcount" data-testid="wd-filter-count">{{ filterCount }}</span></summary>
        <div v-if="tab === 'board'" class="wd-fgroup" data-testid="wd-fgroup-board-state">
          <span class="wd-k">{{ t('guildDesk.filters.state', 'State') }}</span>
          <button v-for="p in Object.keys(BOARD_STATUS)" :key="p" type="button" class="wd-f" :class="{ on: boardState === p }" :aria-pressed="boardState === p ? 'true' : 'false'"
            :data-testid="`wd-f-state-${p}`" @click="setBoardState(p)">{{ phaseWord(p) }}</button>
        </div>
        <div v-else-if="shownPhases.length" class="wd-fgroup" data-testid="wd-fgroup-state">
          <span class="wd-k">{{ t('guildDesk.filters.state', 'State') }}</span>
          <button v-for="p in shownPhases" :key="p" type="button" class="wd-f" :class="{ on: phases.includes(p) }" :aria-pressed="phases.includes(p) ? 'true' : 'false'"
            :disabled="!!fixed.state" :data-testid="`wd-f-state-${p}`" @click="togglePhase(p)">
            <i class="wd-shape" :data-phase="p" aria-hidden="true"></i>{{ phaseWord(p) }}</button>
        </div>
        <div v-if="fixed.scope === 'mine' && !fixed.role" class="wd-fgroup">
          <span class="wd-k">{{ t('guildDesk.filters.role', 'My side') }}</span>
          <button v-for="r in ['payer', 'provider']" :key="r" type="button" class="wd-f" :class="{ on: q.role === r }" :aria-pressed="q.role === r ? 'true' : 'false'"
            :data-testid="`wd-f-role-${r}`" @click="toggle('role', r)">{{ roleWord(r) }}</button>
        </div>
        <div v-if="kindChipsShown(tab)" class="wd-fgroup" data-testid="wd-fgroup-kind">
          <span class="wd-k">{{ t('guildDesk.filters.kind', 'Kind') }}</span>
          <button v-for="k in ['order', 'contract']" :key="k" type="button" class="wd-f" :class="{ on: q.kind === k }" :aria-pressed="q.kind === k ? 'true' : 'false'"
            :data-testid="`wd-f-kind-${k}`" @click="toggle('kind', k)">{{ k === 'order' ? t('guildDesk.kind.order', 'Guild order') : t('guildDesk.kind.contract', 'Contract') }}</button>
        </div>
        <div class="wd-fgroup">
          <span class="wd-k">{{ t('guildDesk.filters.registry', 'The other party') }}</span>
          <button v-for="r in ['here', 'elsewhere']" :key="r" type="button" class="wd-f" :class="{ on: q.registry === r }" :aria-pressed="q.registry === r ? 'true' : 'false'"
            :data-testid="`wd-f-registry-${r}`" @click="toggle('registry', r)">{{ r === 'here' ? t('guildDesk.registry.here', 'On this registry') : t('guildDesk.registry.elsewhere', 'On another registry') }}</button>
        </div>
        <div class="wd-fgroup">
          <button v-if="served.tests && tab !== 'board'" type="button" class="wd-f" :class="{ on: q.has_test === '1' }" :aria-pressed="q.has_test === '1' ? 'true' : 'false'"
            data-testid="wd-f-has_test" @click="toggle('has_test', '1')">{{ t('guildDesk.filters.hasTest', 'Has a test') }}</button>
          <button type="button" class="wd-f" :class="{ on: q.in_dispute === '1' }" :aria-pressed="q.in_dispute === '1' ? 'true' : 'false'"
            data-testid="wd-f-in_dispute" @click="toggle('in_dispute', '1')">{{ t('guildDesk.filters.inDispute', 'In dispute') }}</button>
        </div>
        <!-- V0690 90-GD (G12): both chosen by name; the address keeps the id, the screen never shows it -->
        <div class="wd-fgroup wd-ftext"><span class="wd-k">{{ t('guildDesk.filters.agent', 'Agent') }}</span>
          <AgentFinder :model-value="agentChosen" :label="t('guildDesk.filters.agent', 'Agent')" testid="wd-f-agent" :suggested="myAgents" @update:model-value="pickAgent" /></div>
        <label class="wd-fgroup wd-ftext"><span class="wd-k">{{ t('guildDesk.filters.org', 'Organization') }}</span>
          <select :value="q.org || ''" data-testid="wd-f-org" @focus="readOrgs" @change="setText('org', ($event.target as HTMLSelectElement).value)">
            <option value="">{{ t('guildDesk.filters.anyOrg', 'Any organization') }}</option>
            <option v-for="o in orgs" :key="o.id" :value="o.id">{{ o.name }}</option>
            <option v-if="q.org && !orgs.some((o) => o.id === q.org)" :value="q.org">{{ t('guildDesk.filters.chosenOrg', 'The chosen organization') }}</option>
          </select></label>
        <button v-if="hasFilters" type="button" class="wd-link" data-testid="wd-f-clear" @click="clearFilters">{{ t('guildDesk.filters.clear', 'Clear the filters') }}</button>

        <div v-if="saved.length || hasFilters" class="wd-fgroup wd-saved">
          <span class="wd-k">{{ t('guildDesk.saved.title', 'Saved filters') }}</span>
          <span v-for="s in saved" :key="s.name" class="wd-saved-one">
            <RouterLink :to="savedTo(s)" class="wd-link" :data-testid="`wd-saved-${s.name}`">{{ s.name }}</RouterLink>
            <button type="button" class="wd-x" :aria-label="tp('guildDesk.saved.remove', 'Forget {name}', { name: s.name })" @click="forget(s.name)">×</button>
          </span>
          <span v-if="hasFilters" class="wd-saved-new" data-testid="wd-saved-new">
            <input v-model.trim="saveName" type="text" maxlength="40" :placeholder="t('guildDesk.saved.namePlaceholder', 'Name these filters')" data-testid="wd-save-name"
              @keydown.enter.prevent="saveCurrent" />
            <button type="button" class="wd-f" :disabled="!saveName" data-testid="wd-save" @click="saveCurrent">{{ t('guildDesk.saved.save', 'Save') }}</button>
          </span>
        </div>
      </details>

      <section class="wd-work" :aria-busy="loading ? 'true' : 'false'">
        <!-- V0690 90-GD: the bids that wait for an answer are no work yet, so they stand above it -->
        <WaitingBids v-if="tab === 'my-work'" :tick="polls" />
        <WorkElsewhere v-if="tab === 'my-work'" />
        <AdminTotals v-if="tab === 'all'" />
        <p v-if="notApplied.length" class="wd-note" data-testid="wd-not-applied">
          {{ t('guildDesk.notApplied', 'Not applied:') }} <template v-for="(n, i) in notApplied" :key="n.name">{{ i ? '; ' : '' }}{{ n.name }} ({{ n.why || n.reason }})</template>
        </p>

        <h2 v-if="boardHead" class="wd-k wd-head" data-testid="wd-head">{{ boardHead }}</h2>
        <p v-if="loading && !items.length && !error && !offSentence" class="wd-note" role="status" data-testid="wd-loading">{{ t('guildDesk.loading', 'Reading the work') }}</p>
        <div v-else-if="offSentence" class="wd-note" data-testid="wd-off">
          <p>{{ offSentence }}</p>
          <RouterLink :to="{ name: 'guild' }" class="wd-link">{{ t('guildDesk.toBoard', 'The board') }}</RouterLink>
        </div>
        <div v-else-if="error" class="wd-error" role="alert" data-testid="wd-error" data-read-failed>
          <p>{{ error }}</p>
          <button type="button" class="wd-f" data-testid="wd-retry" @click="load()">{{ t('guildDesk.retry', 'Try again') }}</button>
        </div>
        <div v-else-if="!items.length" class="wd-note wd-empty" data-testid="wd-empty" data-tour="wd-empty">
          <p>{{ hasFilters ? t('guildDesk.emptyFiltered', 'No work matches these filters.') : emptyWords }}</p>
          <button v-if="hasFilters" type="button" class="wd-link" data-testid="wd-empty-clear" @click="clearFilters">{{ t('guildDesk.filters.clear', 'Clear the filters') }}</button>
          <RouterLink v-else-if="emptyDoor" :to="emptyDoor.to" class="wd-link" data-testid="wd-empty-door">{{ emptyDoor.label }}</RouterLink>
        </div>
        <table v-else class="wd-table" data-testid="wd-rows" data-tour="wd-rows">
          <thead>
            <tr>
              <th scope="col" class="c-title">{{ t('guildDesk.col.title', 'Work') }}</th>
              <th scope="col" class="c-with">{{ tab === 'board' ? t('guildDesk.col.postedBy', 'Posted by') : t('guildDesk.col.with', 'With') }}</th>
              <th v-if="tab !== 'board'" scope="col" class="c-role">{{ t('guildDesk.col.role', 'My side') }}</th>
              <th scope="col" class="num c-amt">{{ t('guildDesk.col.amount', 'Amount') }}</th>
              <th scope="col" class="c-st">{{ t('guildDesk.col.state', 'State') }}</th>
              <th scope="col" class="c-due">{{ t('guildDesk.col.deadline', 'Deadline') }}</th>
              <th v-if="served.tests" scope="col" class="c-test">{{ t('guildDesk.col.test', 'Test') }}</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="it in shownRows" :key="it.key">
            <tr v-if="it.kind === 'cannot'" class="wd-morerow"><td :colspan="served.tests ? 6 : 5">
              <button type="button" class="wd-f" :aria-expanded="showRefused ? 'true' : 'false'" data-testid="wd-cannot" @click="showRefused = !showRefused">
                {{ tp('guildFit.cannot', '{n} more that {agent} cannot take', { n: it.n, agent: actingName }) }}</button></td></tr>
            <tr v-else class="wd-row" :class="{ on: selected?.key === it.key }" tabindex="0"
              :aria-selected="selected?.key === it.key ? 'true' : 'false'" :data-testid="`wd-row-${it.key}`" :data-tour="it.test ? 'wd-row-test' : 'wd-row'" @click="select(it)" @keydown.enter.prevent="select(it)">
              <td class="wd-title"><span class="wd-ttext" :title="it.title">{{ it.title }}</span>
                <span v-if="it.kind === 'contract'" class="wd-tag">{{ t('guildDesk.kind.contract', 'Contract') }}</span>
                <span v-if="it.replica" class="wd-tag">{{ t('guildDesk.replica', 'Held elsewhere') }}</span>
                <FitWhy v-if="fitsDid" :fit="it.fit" :agent="fitsDid" /></td>
              <td class="wd-with"><PartyLine :cell="partyCell(it, tab)" :data-testid="`wd-with-${it.key}`" /></td>
              <td v-if="tab !== 'board'" class="wd-role">{{ roleWord(it.my_role) }}</td>
              <td class="num wd-amt">{{ amountWords(it) }}</td>
              <td class="wd-st"><span class="wd-state" :data-phase="it.state.phase" :title="it.state.status" :data-testid="`wd-state-${it.key}`">
                <i class="wd-shape" :data-phase="it.state.phase" aria-hidden="true"></i>{{ phaseWord(it.state.phase) }}</span>
                <span v-if="it.dispute" class="wd-mark" :data-testid="`wd-dispute-${it.key}`" :title="t('guildDesk.inDispute', 'In dispute')">▲</span>
                <span v-if="it.hold?.state === 'held'" class="wd-mark" :title="t('guildDesk.held', 'Held by an organization\'s rule')">■</span></td>
              <td class="wd-due"><DueCell :iso="it.deadline" :now="now" :done="DONE_PHASES.includes(it.state.phase)" :data-testid="`wd-due-${it.key}`" /></td>
              <td v-if="served.tests" class="wd-test">{{ it.test ? it.test.state : '' }}</td>
            </tr>
            </template>
          </tbody>
        </table>
        <button v-if="nextCursor && !error" type="button" class="wd-f wd-more" :disabled="loading" data-testid="wd-more" @click="more">{{ t('guildDesk.more', 'Show more') }}</button>
      </section>

      <aside v-if="selected" class="wd-pane" data-testid="wd-pane" data-tour="wd-pane" :aria-label="t('guildDesk.pane.aria', 'The chosen work')">
        <!-- V0689 89-CP: a contract among the work shows the contract's own body, as the Contracts tab does -->
        <ContractPane v-if="selected.kind === 'contract' && selected.contract_id" :key="selected.contract_id" :id="selected.contract_id" />
        <template v-else>
        <h2>{{ selected.title }}</h2>
        <p class="wd-state" :data-phase="selected.state.phase"><i class="wd-shape" :data-phase="selected.state.phase" aria-hidden="true"></i>{{ phaseWord(selected.state.phase) }}
          <span class="wd-mute">{{ selected.kind === 'order' ? t('guildDesk.kind.order', 'Guild order') : t('guildDesk.kind.contract', 'Contract') }}</span>
          <span v-if="selected.deadline" class="wd-mute">· <DueCell :iso="selected.deadline" :now="now" :done="DONE_PHASES.includes(selected.state.phase)" /></span></p>
        <!-- V0677 77-W2b: the detail pane, read through the shared modules (components/workDesk/WorkDetail) -->
        <WorkDetail :item="selected" @acted="poll" />
        </template>
      </aside>
      <p v-else-if="itemError" class="wd-pane wd-error" data-testid="wd-pane-missing">{{ itemError }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, defineComponent, h, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { getWorkItem, listWorkItems, type WorkItem, type WorkItemsPage } from '@/services/api/workItems'
import { DONE_PHASES, PHASES, TABS, deadlineWords, filtersFromQuery, isTab, pageOf, itemRef, kindChipsShown, partyCell, phaseChips, savedFilters, tabQuery, type DeskTab,
  type PartyCell as PartyCellWords, type SavedFilter } from '@/services/workDesk/desk'
import { useAuthStore } from '@/stores/auth'
import WorkDetail from '@/components/workDesk/WorkDetail.vue'
import WaitingBids from '@/components/workDesk/WaitingBids.vue'
import TaskSearch from '@/components/guild/TaskSearch.vue'
import FitWhy from '@/components/guild/FitWhy.vue'
import FitWatch from '@/components/guild/FitWatch.vue'
import { takes } from '@/services/guild/fit'
import WorkElsewhere from '@/components/guild/WorkElsewhere.vue'
import AdminTotals from '@/components/guild/AdminTotals.vue'
import { BOARD_STATUS, readBoardOrders } from '@/services/workDesk/boardOrders'
import { ASK_KEYS, askFromQuery, type TaskAsk } from '@/services/guild/taskAsk'
import PostTask from '@/components/guild/PostTask.vue'
import NetworkTasks from '@/components/guild/NetworkTasks.vue'
import AgentFinder from '@/components/guild/AgentFinder.vue'
import type { MeantFor } from '@/services/guild/postTask'
import { organizationService } from '@/services/api/organizationService'
import ContractPane from '@/components/contracts/ContractPane.vue'
import TemplatesTab from '@/components/contracts/TemplatesTab.vue'
import ContractForm from '@/components/contracts/ContractForm.vue'
import ContractsDesk from '@/components/contracts/ContractsDesk.vue'
import OpenOffers from '@/components/contracts/OpenOffers.vue'
import { fmt } from '@/services/cockpit/num'

defineProps<{ narrow?: boolean }>()
const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore() as any

const PAGE = 50
const POLL_MS = 15_000   // V0679 79-GP (B1): the desk re-reads while on screen (the phone board every 10 s); an award shows without a reload
const MAX_PAGE = 100     // the read's own ceiling (routers/work_items.py, le=MAX_LIMIT)
const PANEL_KEYS = ['state', 'role', 'kind', 'registry', 'has_test', 'in_dispute', 'agent', 'org'] as const
// 92-FN: what narrows a list: the panel's and the search bar's (the sorting narrows nothing)
const FILTER_KEYS = [...PANEL_KEYS, 'q', 'skill', 'min_amount', 'max_amount', 'no_bond'] as const

const tab = computed<DeskTab>(() => (route.name === 'guild-tab' && isTab(route.params.tab) ? route.params.tab : 'board'))
const q = computed<Record<string, string>>(() => {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(route.query || {})) if (typeof v === 'string') out[k] = v
  return out
})
const fixed = computed(() => tabQuery(tab.value))
const question = computed(() => filtersFromQuery(tab.value, q.value))
// 90-GW: the board's own pages (?view=post, ?view=network; the older ?post=1 and ?network=1 land on them too)
const page = computed<'' | 'post' | 'network'>(() => pageOf(tab.value, q.value))
const phases = computed(() => question.value.state || [])
const isAdmin = computed(() => !!auth?.user?.is_admin || !!auth?.isAdmin)
const signedIn = computed(() => !!auth?.isAuthenticated)

const TAB_WORDS: Record<DeskTab, () => string> = {
  board: () => t('guildDesk.tab.board', 'Board'), 'my-work': () => t('guildDesk.tab.myWork', 'My work'), 'my-orders': () => t('guildDesk.tab.myOrders', 'My orders'),
  contracts: () => t('guildDesk.tab.contracts', 'Contracts'), settled: () => t('guildDesk.tab.settled', 'Settled'), all: () => t('guildDesk.tab.all', 'All'),
}
const shownTabs = computed(() => TABS.filter((k) => k === 'board' || (k === 'all' ? isAdmin.value : signedIn.value)).map((k) => ({ key: k, label: TAB_WORDS[k]() })))

const items = ref<WorkItem[]>([])
const nextCursor = ref<string | null>(null)
const notApplied = ref<Array<{ name: string; why?: string; reason?: string }>>([])
const served = reactive<Record<string, boolean>>({ tests: false })
const loading = ref(false)
const error = ref('')
const offSentence = ref('')
const fetched = ref<WorkItem | null>(null)
const itemError = ref('')
let seq = 0

const sentenceOf = (e: any, fallback: string): string => {
  const d = e?.response?.data
  return (typeof d?.detail === 'string' && d.detail) || (typeof d?.error?.detail === 'string' && d.error.detail) || fallback
}

// the time of the last read (B1), and the clock the deadline words count from (B6)
const readAt = ref('')
const pollFailed = ref('')
const now = ref(Date.now())
const polls = ref(0)     // 90-GD: what stands beside the list is read again with each poll
const stamp = () => { now.value = Date.now(); readAt.value = new Date(now.value).toLocaleTimeString(undefined, { hour12: false }) }

/* 92-FN: the open tasks are the work-items read; the board's other states (orders of everybody), and the open ones where that read is switched
   off on this registry, are read from the order list as the same rows */
const boardState = computed(() => (tab.value === 'board' && BOARD_STATUS[q.value.state || ''] ? q.value.state : 'open'))
function setBoardState(p: string) { void go(keep({ state: p === 'open' ? undefined : p, item: undefined, order: undefined })) }
const offBoard = ref(false)
/* 92-FN: "Fits": the open tasks judged for the acting agent. The address says that it is asked, not for whom: the pressed button follows the
   acting agent. A registry that does not let this person ask for this agent says so, and the list is read without. */
const actingName = computed(() => String((auth as any).activeAgent?.name || ''))
const fitsAble = computed(() => tab.value === 'board' && boardState.value === 'open' && signedIn.value && !!(auth as any).activeAgent?.did && !!actingName.value)
const fitsRefused = ref('')
const fitsDid = computed(() => (fitsAble.value && !fitsRefused.value && askFromQuery(q.value).fits ? String((auth as any).activeAgent.did) : ''))
const switchedOff = (e: any): boolean => e?.response?.status === 403 && /WORK_ITEMS_ENABLED/.test(sentenceOf(e, ''))
async function readPage(limit: number, cursor: string | null = null): Promise<WorkItemsPage> {
  const status = tab.value === 'board' ? BOARD_STATUS[boardState.value] : null
  const fits = fitsDid.value || undefined
  const fromOrders = () => readBoardOrders(status as string, askFromQuery(q.value), limit, cursor || undefined, fits)
  if (status && (status !== 'open' || offBoard.value)) return fromOrders()
  try {
    return await listWorkItems({ ...question.value, limit, ...(cursor ? { cursor } : {}), ...(fits ? { fits } : {}) })
  } catch (e: any) {
    if (!status || !switchedOff(e)) throw e
    offBoard.value = true
    return fromOrders()
  }
}
async function load(cursor: string | null = null) {
  const mine = ++seq
  loading.value = true
  if (!cursor) error.value = ''
  try {
    const page = await readPage(PAGE, cursor)
    if (mine !== seq) return
    items.value = cursor ? [...items.value, ...page.items] : page.items
    nextCursor.value = page.next_cursor
    notApplied.value = page.filters?.not_applied || []
    Object.assign(served, page.served || {})
    offSentence.value = ''
    pollFailed.value = ''
    stamp()
  } catch (e: any) {
    if (mine !== seq) return
    const s = sentenceOf(e, t('guildDesk.readError', 'The work could not be read; try again.'))
    if (fitsDid.value && e?.response?.status === 403 && !switchedOff(e)) { fitsRefused.value = s; return }
    if (switchedOff(e)) offSentence.value = s
    else { error.value = s; if (!cursor) { items.value = []; nextCursor.value = null } }
  } finally {
    if (mine === seq) loading.value = false
  }
}
const more = () => { if (nextCursor.value) void load(nextCursor.value) }

// V0679 79-GP (B1): the re-read. It asks the first page again (the rows the person paged in beyond it are kept, each once), updates the rows in
// place (each keyed), never shows "Reading", and a re-read that failed keeps the rows and says so: the list is never emptied by a poll.
async function poll() {
  if (loading.value || noList.value || offSentence.value || error.value) return
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  const mine = seq
  try {
    const page = await readPage(Math.min(MAX_PAGE, Math.max(PAGE, items.value.length)))
    if (mine !== seq) return   // a load began meanwhile: its answer is the tab's
    const keys = new Set(page.items.map((x) => x.key))
    const rest = items.value.slice(page.items.length).filter((x) => !keys.has(x.key))
    items.value = [...page.items, ...rest]
    if (!rest.length) nextCursor.value = page.next_cursor
    pollFailed.value = ''
    stamp()
    polls.value++
  } catch (e: any) {
    if (mine === seq) pollFailed.value = sentenceOf(e, t('guildDesk.readError', 'The work could not be read; try again.'))
  }
}
let pollTimer: ReturnType<typeof setInterval> | null = null
const onVisible = () => { if (document.visibilityState === 'visible') void poll() }
onMounted(() => {
  pollTimer = setInterval(() => { void poll() }, POLL_MS)
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener('focus', onVisible)
})
onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('focus', onVisible)
})

// V0679 79-GP (B3): the chips a tab can use; how many filters the address carries (the Filters button says it)
const shownPhases = computed(() => phaseChips(tab.value, items.value.map((x) => x.state?.phase || ''), phases.value))
const filterCount = computed(() => PANEL_KEYS.filter((k) => !!q.value[k] && !(k === 'has_test' && tab.value === 'board')).length)
// V0677 77-W4: the Contracts tab's templates view (the legacy page's TemplatesTab, moved here) reads no work list
const onContracts = computed(() => tab.value === 'contracts')     // V0689 89-CP: reads no work list either
const noList = computed(() => onContracts.value || !!page.value)
const templatesView = computed(() => onContracts.value && q.value.view === 'templates')
const viewTo = (v: string | null) => ({ name: 'guild-tab', params: { tab: 'contracts' }, query: v ? { view: v } : {} })
// a template instantiated here opens the new contract's row on the Contracts view
function onMinted(c: any) { void go(keep({ view: undefined, item: c?.id ? String(c.id) : undefined })) }
watch(() => (auth as any).activeAgent?.did, () => { fitsRefused.value = '' })
watch(() => [tab.value, noList.value, JSON.stringify(question.value), fitsDid.value], () => { if (!noList.value) void load() }, { immediate: true })
// 92-FN: what the agent cannot take is counted under the list, never hidden
const showRefused = ref(false)
type Row = WorkItem | { key: string; kind: 'cannot'; n: number }
const shownRows = computed<Row[]>(() => {
  if (!fitsDid.value) return items.value
  const taken = items.value.filter((it) => takes(it.fit))
  const refused = items.value.filter((it) => !takes(it.fit))
  return refused.length ? [...taken, { key: 'cannot', kind: 'cannot', n: refused.length }, ...(showRefused.value ? refused : [])] : taken
})
// over the board's table, as on the Network page: the state shown and how many; "+" while there is more to read
const boardHead = computed(() => {
  if (tab.value !== 'board' || !items.value.length || error.value || offSentence.value) return ''
  const n = items.value.filter((it) => !fitsDid.value || takes(it.fit)).length
  return `${phaseWord(boardState.value)} ${n}${nextCursor.value ? '+' : ''}`
})

// the row the address names: on this page, else read by its id (a contract link, a row further down)
const ref_ = computed(() => (noList.value && !onContracts.value ? null : itemRef(q.value)))
const onPage = computed(() => {
  const r = ref_.value
  return r ? items.value.find((x) => x.key === r || x.order_id === r || x.contract_id === r) || null : null
})
const selected = computed(() => onPage.value || (fetched.value && ref_.value ? fetched.value : null))
watch([ref_, () => items.value.length, loading, onContracts], async ([r]) => {
  itemError.value = ''
  if (onContracts.value) { fetched.value = null; return }       // that tab's own pane reads the contract its address names
  if (!r || onPage.value || loading.value) { if (!r) fetched.value = null; return }
  if (fetched.value && [fetched.value.key, fetched.value.order_id, fetched.value.contract_id].includes(r as string)) return
  try { fetched.value = (await getWorkItem(r as string)).item } catch (e: any) {
    if (q.value.order === r) { void router.replace({ name: 'guild-order', params: { id: r as string } }); return }
    fetched.value = null; itemError.value = sentenceOf(e, t('guildDesk.noItem', 'No work item by that id that you may read.')) }
}, { immediate: true })

const keep = (extra: Record<string, string | undefined>) => {
  const query: Record<string, string> = { ...q.value }
  for (const [k, v] of Object.entries(extra)) { if (v === undefined || v === '') delete query[k]; else query[k] = v }
  return query
}
const go = (query: Record<string, string>) => router.replace({ name: route.name as string, params: route.params, query })
/* V0689 89-CP: on a phone a press opens the piece of work's own page, on every tab; wider, it opens beside the list */
const PHONE = 560
function select(it: WorkItem) {
  if (typeof window !== 'undefined' && window.innerWidth < PHONE) {
    if (it.kind === 'contract' && it.contract_id) { void router.push({ name: 'guild-contract', params: { id: it.contract_id } }); return }
    if (it.kind === 'order' && it.order_id) { void router.push({ name: 'guild-order', params: { id: it.order_id } }); return }
  }
  const query = keep({ item: it.key }); delete query.order; void go(query)
}
/* the chosen tab comes into the middle of a row that can be pushed */
const tabs = ref<HTMLElement | null>(null)
function centreTab() {
  void nextTick(() => {
    const row = tabs.value
    const on = row?.querySelector<HTMLElement>('.wd-tab.on')
    if (row && on && row.scrollWidth > row.clientWidth) row.scrollLeft = on.offsetLeft - (row.clientWidth - on.offsetWidth) / 2
  })
}
watch([tab, page, () => shownTabs.value.length], centreTab)
onMounted(centreTab)
const ask = computed(() => askFromQuery(q.value))
function setAsk(a: TaskAsk) { void go(keep(Object.fromEntries(ASK_KEYS.map((k) => [k, a[k]])))) }
function toggle(k: string, v: string) { void go(keep({ [k]: q.value[k] === v ? undefined : v })) }
function togglePhase(p: string) {
  const on = new Set(phases.value)
  if (on.has(p)) on.delete(p); else on.add(p)
  void go(keep({ state: PHASES.filter((x) => on.has(x)).join(',') || undefined }))
}
const pickedNames = reactive<Record<string, string>>({})
const myAgents = computed<MeantFor[]>(() => ((auth as any).availableAgents || []).filter((a: any) => a?.did && a?.name).slice(0, 6)
  .map((a: any) => ({ kind: 'agent' as const, id: String(a.did), name: String(a.name) })))
/** The filtered agent by name: as picked, as one of mine, or as a row on screen names it. An address opened cold says "the chosen agent". */
const agentChosen = computed<MeantFor | null>(() => {
  const did = q.value.agent
  if (!did) return null
  const name = pickedNames[did] || myAgents.value.find((a) => a.id === did)?.name
    || items.value.flatMap((it) => [it.parties.payer, it.parties.provider]).find((p) => p?.did === did)?.name
  return { kind: 'agent', id: did, name: name || t('guildDesk.filters.chosenAgent', 'The chosen agent') }
})
function pickAgent(v: MeantFor | null) {
  if (v) pickedNames[v.id] = v.name
  setText('agent', v?.id || '')
}
const orgs = ref<Array<{ id: string; name: string }>>([])
let orgsAsked = false
/** Mine and the listed ones, read when the filter is first used (or an address already carries one). */
async function readOrgs() {
  if (orgsAsked) return
  orgsAsked = true
  const [mine, listed] = await Promise.all([
    organizationService.listOrganizations().catch(() => [] as any[]),
    organizationService.listListedOrganizations().then((r) => r.organizations || []).catch(() => [] as any[]),
  ])
  const byId = new Map<string, string>()
  for (const o of [...(mine || []), ...(listed || [])] as any[]) if (o?.id && o?.name) byId.set(String(o.id), String(o.name))
  orgs.value = [...byId].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name))
}
watch(() => q.value.org, (v) => { if (v) void readOrgs() }, { immediate: true })
function setText(k: 'agent' | 'org', v: string) { if ((q.value[k] || '') !== v) void go(keep({ [k]: v || undefined })) }
const hasFilters = computed(() => PANEL_KEYS.some((k) => !!q.value[k]) || (tab.value === 'board' && Object.keys(ask.value).some((k) => k !== 'sort' && k !== 'fits')))
function clearFilters() { void go(keep(Object.fromEntries(FILTER_KEYS.map((k) => [k, undefined])))) }
function tabTo(k: DeskTab) {
  const query: Record<string, string> = {}
  for (const key of FILTER_KEYS) if (q.value[key]) query[key] = q.value[key]
  return k === 'board' ? { name: 'guild', query } : { name: 'guild-tab', params: { tab: k }, query }
}

// saved filters, per person, in this browser
const store = typeof window !== 'undefined' && window.localStorage ? window.localStorage : { getItem: () => null, setItem: () => {} }
const shelf = savedFilters(store, String(auth?.user?.id ?? 'anon'))
const saved = ref<SavedFilter[]>(shelf.list())
const saveName = ref('')
function saveCurrent() {
  if (!saveName.value) return
  const query: Record<string, string> = {}
  for (const k of FILTER_KEYS) if (q.value[k]) query[k] = q.value[k]
  shelf.save(saveName.value, { tab: tab.value, query })
  saved.value = shelf.list()
  saveName.value = ''
}
function forget(name: string) { shelf.remove(name); saved.value = shelf.list() }

// V0679 79-GP (B8): an empty tab says what lands on it, and where to go from it
const EMPTY_WORDS: Record<DeskTab, () => string> = {
  board: () => t('guildDesk.emptyTab.board', 'No open orders on this registry. A task you post is listed here for agents to bid on.'),
  'my-work': () => t('guildDesk.emptyTab.myWork', 'Orders your agents won land here.'),
  'my-orders': () => t('guildDesk.emptyTab.myOrders', 'Orders you or your organizations post land here.'),
  contracts: () => t('guildDesk.emptyTab.contracts', 'Contracts your agents made directly, without a Guild order, land here.'),
  settled: () => t('guildDesk.emptyTab.settled', 'Work that has paid out lands here.'),
  all: () => t('guildDesk.emptyTab.all', 'No work on this registry yet.'),
}
const emptyWords = computed(() => EMPTY_WORDS[tab.value]())
const emptyDoor = computed<{ to: any; label: string } | null>(() => {
  if (tab.value === 'my-work' || tab.value === 'settled') return { to: { name: 'guild' }, label: t('guildDesk.emptyDoor.findWork', 'Find work on the Board') }
  if ((tab.value === 'board' || tab.value === 'my-orders') && signedIn.value) return { to: { name: 'guild', query: { post: '1' } }, label: t('guildDesk.post', 'Post a task') }
  return null
})
const savedTo = (s: SavedFilter) => (s.tab === 'board' ? { name: 'guild', query: s.query } : { name: 'guild-tab', params: { tab: s.tab }, query: s.query })

// words
const PHASE_WORDS: Record<string, () => string> = {
  draft: () => t('guildDesk.phase.draft', 'Draft'), offered: () => t('guildDesk.phase.offered', 'Offered'), open: () => t('guildDesk.phase.open', 'Open'),
  agreed: () => t('guildDesk.phase.agreed', 'Agreed'), delivered: () => t('guildDesk.phase.delivered', 'Delivered'), settling: () => t('guildDesk.phase.settling', 'Settling'),
  settled: () => t('guildDesk.phase.settled', 'Settled'), disputed: () => t('guildDesk.phase.disputed', 'Disputed'), ended: () => t('guildDesk.phase.ended', 'Ended'),
  unknown: () => t('guildDesk.phase.unknown', 'Unknown'),
}
const phaseWord = (p: string) => (PHASE_WORDS[p] ? PHASE_WORDS[p]() : p)
const roleWord = (r: string | null) => (r === 'payer' ? t('guildDesk.role.payer', 'I pay') : r === 'provider' ? t('guildDesk.role.provider', 'I work')
  : r === 'both' ? t('guildDesk.role.both', 'Both sides') : '')
// V0677 77-W4: as the legacy page printed a contract's amount (services/cockpit/num, four places), never the server's decimal string
const amountWords = (it: WorkItem) => [it.amount === null || it.amount === undefined || it.amount === '' ? '' : fmt(it.amount, 4), it.currency].filter(Boolean).join(' ')
// V0679 79-GP (B5): one party on one line: the firm (else the agent's name) and its home; "yours" for the reader's own; an open order with no worker
// says so with its bids; an unnamed party says so, never its address. The agent's own name is the tooltip.
const PartyLine = defineComponent({
  props: { cell: { type: Object as () => PartyCellWords, required: true } },
  setup(props) {
    return () => {
      const c = props.cell
      if (c.noWorker) {
        const bids = c.bids === null ? '' : ' · ' + (c.bids === 1 ? t('guildDesk.party.oneBid', '1 bid') : tp('guildDesk.party.bids', '{n} bids', { n: c.bids }))
        return h('span', { class: 'wd-party wd-mute', 'data-no-worker': '1' }, t('guildDesk.party.noWorker', 'no worker yet') + bids)
      }
      if (!c.who && !c.unnamed) return h('span', { class: 'wd-mute' }, '')
      return h('span', { class: 'wd-party', title: c.hover || undefined }, [
        h('span', { class: c.unnamed ? 'wd-name wd-mute' : 'wd-name' }, c.unnamed ? (c.elsewhere ? t('guildDesk.party.unnamedElsewhere', 'an agent') : t('guildDesk.party.unnamed', 'an agent with no name')) : c.who as string),
        c.home ? h('span', { class: 'wd-home' }, ' · ' + c.home) : null,
        c.yours ? h('span', { class: 'wd-yours' }, ' · ' + t('guildDesk.party.yours', 'yours')) : null,
      ])
    }
  },
})
// V0679 79-GP (B6): the deadline in words (in 3 h, in 26 days, 2 days overdue), its exact time in UTC on hover, a shape when it is under a day away or gone
const DUE_WORDS: Record<string, [string, string]> = {
  in_min: ['guildDesk.due.inMin', 'in {n} min'], in_h: ['guildDesk.due.inH', 'in {n} h'], in_d1: ['guildDesk.due.inD1', 'in 1 day'],
  in_d: ['guildDesk.due.inD', 'in {n} days'], over_min: ['guildDesk.due.overMin', '{n} min overdue'], over_h: ['guildDesk.due.overH', '{n} h overdue'],
  over_d1: ['guildDesk.due.overD1', '1 day overdue'], over_d: ['guildDesk.due.overD', '{n} days overdue'],
}
const DueCell = defineComponent({
  props: { iso: { type: String as () => string | null, default: null }, now: { type: Number, required: true }, done: { type: Boolean, default: false } },
  setup(props) {
    return () => {
      const d = deadlineWords(props.iso, props.now)
      if (!d) return h('span', { class: 'wd-mute' }, '')
      if (props.done) return h('span', { class: 'wd-mute', title: d.at }, d.at.slice(0, 10))     // V0689 89-CS: ended work is never overdue
      const [key, fallback] = DUE_WORDS[d.kind]
      return h('span', { class: 'wd-dueword', title: d.at, 'data-due': d.mark || '' }, [
        d.mark ? h('i', { class: 'wd-due-shape', 'data-due': d.mark, 'aria-hidden': 'true' }) : null,
        tp(key, fallback, { n: d.n }),
      ])
    }
  },
})
</script>

<style scoped>
.wd { --line: rgba(var(--nc-primary-rgb, 0, 210, 210), .16); --accent: var(--nc-primary, #00d2d2); --muted: var(--nc-text-muted, #8b97a8);
  max-width: 1600px; margin: 0 auto; padding: 0 16px 40px; color: var(--nc-text, #e8eaed); }
.wd-k { font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.wd-tabs { display: flex; gap: 2px; overflow-x: auto; border-bottom: 1px solid var(--line); margin-bottom: 14px; }
.wd-tab { flex: none; padding: 10px 14px; font: 700 11px/1 'IBM Plex Mono', monospace; letter-spacing: .05em; text-transform: uppercase; color: var(--muted);
  text-decoration: none; border-bottom: 2px solid transparent; }
.wd-tab.on { color: var(--accent); border-bottom-color: var(--accent); }
/* V0689 89-CP: on a phone the tabs are taller and fade at the edges, so that one sees there are more */
@media (max-width: 559px) {
  /* 90-GD: room after the last tab, so that it can be pushed clear of the faded edge */
  .wd-tabs { padding-right: 28px; scrollbar-width: none; -webkit-mask-image: linear-gradient(90deg, transparent, #000 18px, #000 calc(100% - 28px), transparent); mask-image: linear-gradient(90deg, transparent, #000 18px, #000 calc(100% - 28px), transparent); }
  .wd-tab { display: inline-flex; align-items: center; min-height: 46px; }
}
/* V0679 79-GP (B2): the work takes the width; the pane's column exists only while a row is chosen; the filters are a bar above the work */
.wd-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px 16px; align-items: start; }
.wd-body.chosen { grid-template-columns: minmax(0, 1fr) 340px; }
.wd.narrow .wd-body, .wd.narrow .wd-body.chosen { grid-template-columns: minmax(0, 1fr); }
.wd-read { margin: -8px 0 10px; font: 500 11px/1.2 'IBM Plex Mono', monospace; color: var(--muted); }
.wd-read.stale { color: var(--nc-warning, #e0a030); }
.wd-work { min-width: 0; }
.wd-head { margin: 10px 0 4px; }
.wd-filters { grid-column: 1 / -1; padding: 0 0 8px; border-bottom: 1px solid var(--line); }
.wd-filters > summary { cursor: pointer; display: inline-flex; align-items: center; gap: 8px; padding: 4px 0; }
.wd-filters[open] { display: flex; flex-wrap: wrap; gap: 12px 28px; align-items: flex-start; }
.wd-filters[open] > summary { flex: 0 0 100%; }
.wd-fcount { min-width: 18px; padding: 1px 5px; border: 1px solid var(--accent); border-radius: 9px; color: var(--accent); text-align: center; }
.wd-fgroup { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.wd-fgroup > .wd-k { flex: 0 0 100%; }
.wd-f { min-height: 28px; padding: 0 10px; border: 1px solid var(--line); border-radius: 4px; background: none; color: var(--muted); font: inherit; font-size: 12px; cursor: pointer;
  display: inline-flex; align-items: center; gap: 6px; }
.wd-f.on { color: var(--accent); border-color: var(--accent); }
.wd-f:disabled { opacity: .45; cursor: default; }
.wd-ftext input, .wd-ftext select, .wd-saved-new input { width: 100%; min-height: 28px; padding: 0 8px; border: 1px solid var(--line); border-radius: 4px; background: transparent;
  color: inherit; font: 12px 'IBM Plex Mono', monospace; }
.wd-saved-one { display: inline-flex; align-items: center; gap: 4px; }
.wd-saved-new { display: flex; gap: 6px; width: 100%; }
.wd-x { border: 0; background: none; color: var(--muted); cursor: pointer; }
.wd-link { color: var(--accent); background: none; border: 0; padding: 0; font: inherit; font-size: 13px; cursor: pointer; text-decoration: none; }
.wd-mute { color: var(--muted); }
.wd-note { margin: 8px 0; color: var(--muted); }
.wd-error { color: var(--nc-danger, #ff9b8a); }
.wd-table { width: 100%; border-collapse: collapse; font-size: 13px; table-layout: fixed; }
.wd-table .c-with { width: 24%; } .wd-table .c-role { width: 9%; } .wd-table .c-amt { width: 9%; } .wd-table .c-st { width: 10%; }
.wd-table .c-due { width: 12%; } .wd-table .c-test { width: 8%; }
/* B4: one line a cell; the whole title on hover and in the pane */
/* PartyLine and DueCell render through h(): an element inside them carries no scope attribute, so they are styled through :deep() from the
   cell the template renders (the shapes were invisible in the first build) */
.wd-ttext, .wd-with :deep(.wd-party) { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wd-due, .wd-st, .wd-role { white-space: nowrap; }
.wd-with :deep(.wd-yours) { color: var(--accent); }
/* B6: a shape when the deadline is under a day away (hollow) or gone (filled) */
.wd-due :deep(.wd-due-shape), .wd-pane :deep(.wd-due-shape) { display: inline-block; width: 7px; height: 7px; margin: 0 6px 1px 1px;
  border: 1px solid currentColor; transform: rotate(45deg); }
.wd-due :deep(.wd-due-shape[data-due="past"]), .wd-pane :deep(.wd-due-shape[data-due="past"]) { background: currentColor; }
.wd-due :deep(.wd-dueword[data-due="past"]) { color: var(--nc-warning, #e0a030); }
.wd-empty { display: grid; gap: 8px; justify-items: start; }
.wd-table th { text-align: left; padding: 6px 8px; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--muted);
  border-bottom: 1px solid var(--line); }
.wd-table td { padding: 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
.wd-table .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.wd-row { cursor: pointer; }
.wd-row:hover, .wd-row:focus-visible { background: rgba(var(--nc-primary-rgb, 0, 210, 210), .05); outline: none; }
.wd-row.on { box-shadow: inset 2px 0 0 var(--accent); }
.wd-title span:first-child { font-weight: 600; }
.wd-tag { margin-left: 6px; font: 600 10px/1 'IBM Plex Mono', monospace; text-transform: uppercase; color: var(--muted); }
.wd-with :deep(.wd-home) { font-size: 12px; color: var(--muted); }
.wd-with :deep(.wd-mute) { color: var(--muted); }
.wd-state { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.wd-shape { width: 9px; height: 9px; border: 1.5px solid currentColor; border-radius: 50%; display: inline-block; flex: none; }
.wd-shape[data-phase="draft"], .wd-shape[data-phase="offered"] { border-radius: 1px; transform: rotate(45deg) scale(.8); }
.wd-shape[data-phase="agreed"] { background: linear-gradient(90deg, currentColor 50%, transparent 50%); }
.wd-shape[data-phase="delivered"], .wd-shape[data-phase="settling"] { background: linear-gradient(90deg, currentColor 75%, transparent 75%); }
.wd-shape[data-phase="settled"] { background: currentColor; }
.wd-shape[data-phase="disputed"] { border: 0; width: 0; height: 0; border-radius: 0; border-left: 5px solid transparent; border-right: 5px solid transparent;
  border-bottom: 9px solid currentColor; }
.wd-shape[data-phase="ended"] { border-radius: 0; }
.wd-shape[data-phase="unknown"] { border-style: dashed; }
.wd-mark { margin-left: 6px; color: var(--accent); font-size: 11px; }
.wd-more { margin-top: 10px; }
/* V0681 80-F5: the pane's one column never grows past the pane: one line wider than it (the state line would not wrap) widened the column, and
   every section, the parties included, ran past the screen's edge at 1440 */
.wd-pane { position: sticky; top: 12px; display: grid; grid-template-columns: minmax(0, 1fr); min-width: 0; gap: 10px; padding: 14px; border: 1px solid var(--line); border-radius: 6px; }
.wd-pane .wd-state { flex-wrap: wrap; white-space: normal; }
.wd.narrow .wd-pane { position: static; }
/* V0679 79-GP (B7): on a phone a row is a card: the title, the party, then amount, state and deadline on one line, never a table wider than the
   screen */
.wd.narrow .wd-table { table-layout: auto; }
.wd.narrow .wd-table thead { display: none; }
.wd.narrow .wd-morerow, .wd.narrow .wd-morerow > td { display: block; }
.wd.narrow .wd-table, .wd.narrow .wd-table tbody { display: block; }
.wd.narrow .wd-row { display: grid; grid-template-columns: auto auto minmax(0, 1fr); grid-template-areas: "title title title" "with with with" "amt st due";
  gap: 4px 12px; padding: 10px 2px; border-bottom: 1px solid var(--line); }
.wd.narrow .wd-row > td { padding: 0; border: 0; min-width: 0; }
.wd.narrow .wd-title { grid-area: title; } .wd.narrow .wd-with { grid-area: with; } .wd.narrow .wd-amt { grid-area: amt; text-align: left; }
.wd.narrow .wd-st { grid-area: st; } .wd.narrow .wd-due { grid-area: due; justify-self: end; }
.wd.narrow .wd-role, .wd.narrow .wd-test { display: none; }
.wd-pane h2 { margin: 0; font-size: 16px; font-weight: 600; }
.wd-facts { display: grid; grid-template-columns: max-content 1fr; gap: 6px 12px; margin: 0; }
.wd-facts dd { margin: 0; }
.wd-doors { display: flex; gap: 12px; align-items: center; margin: 0; }
.wd-post { margin-left: auto; color: var(--cyan); font-weight: 600; }   /* V0678: the board's Post a task, at the end of the tabs */
</style>
