<script setup lang="ts">
// The switch tree page (V0682 82-ST). One read, GET /admin/switches (services/api/switches.ts): what each switch reads
// on this registry and whether what it turns on works. ON, OFF, observing, BLOCKED (switched on, something it needs is
// missing) or "cannot tell", which is never drawn as on. Three worked examples show every input a feature needs; the
// rows any one admin can change are shown as they stand; every switch is listed with what this registry states
// publicly beside it; the other registries' public statements follow. Reads only: nothing here changes a setting.
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { switchesApi, type SwitchNode, type SwitchState, type SwitchView, type TreeInput } from '@/services/api/switches'
import {
  INPUT_FALLBACK, STATES, STATE_FALLBACK, inputStatus, knownState, matches, ordered, slashState, stateCounts, statedGap,
  statedRows, tone, valueText, type InputStatus, type Scope,
} from '@/services/switchTreeView'

const { t, tp } = useI18n()
const view = ref<SwitchView | null>(null)
const loading = ref(false)
const failed = ref(false)
const stateFilter = ref<SwitchState | 'any'>('any')
const scope = ref<Scope>('described')
const query = ref('')
const expanded = ref<string | null>(null)

async function load() {
  loading.value = true
  try {
    view.value = await switchesApi.view(true)
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)

const num = (n: number | null | undefined) => new Intl.NumberFormat(appLocale()).format(n ?? 0)
const fmtTime = (iso?: string | null) => {
  if (!iso) return ''
  const d = new Date(iso)
  // a time the browser cannot read is shown as it came, never as "Invalid Date"
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'medium' })
}

const nodes = computed<SwitchNode[]>(() => view.value?.switches || [])
const inScope = computed(() => nodes.value.filter((n) => matches(n, { state: 'any', scope: scope.value, query: query.value })))
const rows = computed(() => ordered(inScope.value.filter((n) => stateFilter.value === 'any' || knownState(n.state) === stateFilter.value)))
const scopeCounts = computed(() => stateCounts(inScope.value))
const allCounts = computed(() => stateCounts(nodes.value))
const stated = computed(() => (view.value ? statedRows(view.value) : { rows: [], peers: [], unread: [] }))
const slashPeers = computed(() => view.value?.rows.auto_slash.peers || [])
const policy = computed(() => view.value?.rows.enforcement_policy)

const shortWord = (s: string | null | undefined) => {
  const k = knownState(s)
  return k === 'ON' ? t('switchTree.short.ON', 'on')
    : k === 'OFF' ? t('switchTree.short.OFF', 'off')
    : k === 'SHADOW' ? t('switchTree.short.SHADOW', 'observing')
    : k === 'BLOCKED' ? t('switchTree.short.BLOCKED', 'blocked')
    : t('switchTree.short.UNKNOWN', 'cannot tell')
}
const stateWord = (s: string | null | undefined) => {
  const k = knownState(s)
  return t(`switchTree.state.${k}`, STATE_FALLBACK[k])
}
const stripLabel = computed(() => STATES.map((s) => `${shortWord(s)}: ${allCounts.value[s]}`).join(', '))
const layerWord = (l: string) =>
  l === 'db' ? t('switchTree.layer.db', 'database row')
  : l === 'teg' ? t('switchTree.layer.teg', 'the TEG')
  : l === 'probe' ? t('switchTree.layer.probe', 'a check')
  : t('switchTree.layer.env', 'env file')
const inputWord = (s: InputStatus) => t(`switchTree.input.${s}`, INPUT_FALLBACK[s])
const inputIcon = (s: InputStatus) =>
  s === 'holds' ? 'mdi:check' : s === 'missing' ? 'mdi:close' : s === 'unknown' ? 'mdi:help-circle-outline' : s === 'beside' ? 'mdi:eye-outline' : 'mdi:dots-horizontal'
function valueCell(n: Pick<SwitchNode, 'type' | 'source' | 'value' | 'state'>) {
  const v = valueText(n)
  if (v.key === 'asSet') return v.value || ''
  const word = t(`switchTree.value.${v.key}`, v.text)
  return v.value && v.key !== 'perRow' ? `${v.value} · ${word}` : (v.key === 'perRow' ? (v.value || word) : word)
}
const inputReason = (i: TreeInput) => i.reason || valueCell({ type: i.type, source: i.source || '', value: i.value ?? null, state: i.state })
const treeTitle = (id: string, title: string) => t(`switchTree.tree.${id}`, title)
const yesNo = (v: boolean | null | undefined) => (v ? t('switchTree.yes', 'yes') : t('switchTree.no', 'no'))
const peerTypeWord = (p?: string | null) =>
  p === 'frame' ? t('switchTree.peer.frame', 'frame') : p === 'cloud_operator' ? t('switchTree.peer.operator', 'cloud operator') : (p || '')
const policySource = computed(() => {
  const p = policy.value
  if (!p || p.read !== 'ok') return ''
  return p.source === 'factory_default'
    ? t('switchTree.policy.shipped', 'the shipped default: no admin has saved a policy here')
    : tp('switchTree.policy.saved', 'saved by an admin: version {v}', { v: String(p.version ?? '') })
})
function toggle(name: string) { expanded.value = expanded.value === name ? null : name }
</script>

<template>
  <div class="sw-page" data-testid="sw-root">
    <header class="sw-head">
      <div>
        <h1 class="sw-title"><Icon name="mdi:tune-variant" /> {{ t('switchTree.title', 'Switches') }}</h1>
        <p class="sw-sub">{{ t('switchTree.subtitle', 'What each switch reads on this registry, and whether what it turns on works. Nothing on this page changes a setting: the switches live in the env files, and the rows below are changed on their own pages.') }}</p>
      </div>
      <div class="sw-head-actions">
        <span v-if="view?.generated_at" class="sw-muted" data-testid="sw-generated">{{ t('switchTree.readAt', 'Read') }} {{ fmtTime(view.generated_at) }}</span>
        <button class="sw-btn" type="button" :disabled="loading" data-testid="sw-refresh" @click="load">
          <Icon name="mdi:refresh" /> {{ loading ? t('switchTree.reading', 'Reading…') : t('switchTree.readAgain', 'Read again') }}
        </button>
      </div>
    </header>

    <ReadFailedNotice v-if="failed && !view" :retry="load" data-testid="sw-unread" />
    <p v-else-if="loading && !view" class="sw-muted" data-testid="sw-loading">{{ t('switchTree.loading', 'Reading the switches…') }}</p>
    <p v-if="failed && view" class="sw-stale" role="status" data-testid="sw-stale">{{ t('switchTree.stale', 'The last read failed: this is the read before it.') }}</p>

    <template v-if="view">
      <section class="sw-card sw-summary" data-testid="sw-summary">
        <p class="sw-role" data-testid="sw-role">{{ view.role === 'operator' ? t('switchTree.role.operator', 'This registry is a cloud operator: it creates no units.') : t('switchTree.role.frame', 'This registry is a frame.') }}</p>
        <div class="sw-bar" role="img" :aria-label="stripLabel">
          <span v-for="s in STATES" :key="s" class="sw-bar-seg" :data-tone="tone(s)" :style="{ flexGrow: allCounts[s] }" />
        </div>
        <ul class="sw-legend">
          <li v-for="s in STATES" :key="s" :data-testid="`sw-state-${s}`"><span class="sw-dot" :data-tone="tone(s)" /><b>{{ shortWord(s) }}</b> {{ num(allCounts[s]) }} <span class="sw-muted">{{ stateWord(s) }}</span></li>
        </ul>
        <p class="sw-muted">{{ tp('switchTree.totals', '{env} switches in env files, {db} in database rows, {described} of them described by hand; {config} plain settings are not switches and are never read here.', { env: num(view.summary.switches), db: num(view.summary.database), described: num(view.summary.described), config: num(view.summary.config) }) }}</p>
      </section>

      <section :aria-label="t('switchTree.treesTitle', 'Three worked examples')">
        <h2 class="sw-h2">{{ t('switchTree.treesTitle', 'Three worked examples') }}</h2>
        <div class="sw-tree-grid">
          <article v-for="tr in view.trees" :key="tr.id" class="sw-card sw-tree" :data-state="knownState(tr.state)" :data-testid="`sw-tree-${tr.id}`">
            <div class="sw-tree-head">
              <h3 class="sw-h3">{{ treeTitle(tr.id, tr.title) }}</h3>
              <span class="sw-pill" :data-tone="tone(tr.state)" data-testid="sw-tree-state">{{ shortWord(tr.state) }}</span>
            </div>
            <p class="sw-muted"><code class="sw-code">{{ tr.switch }}</code> {{ tr.head.word !== null ? tp('switchTree.reads', 'reads {word}', { word: tr.head.word }) : t('switchTree.readsNothing', 'reads nothing this registry can tell') }}: {{ stateWord(tr.state) }}</p>
            <ul v-if="tr.missing.length" class="sw-list sw-list--bad" data-testid="sw-tree-missing"><li v-for="m in tr.missing" :key="m">{{ m }}</li></ul>
            <ul v-if="tr.warnings.length" class="sw-list sw-list--warn"><li v-for="w in tr.warnings" :key="w">{{ w }}</li></ul>
            <ol class="sw-inputs" :aria-label="t('switchTree.inputs', 'What it needs')">
              <li v-for="i in tr.inputs" :key="i.name" class="sw-input" :data-status="inputStatus(i)" :data-testid="`sw-input-${tr.id}-${i.name}`">
                <span class="sw-mark" :data-status="inputStatus(i)"><Icon :name="inputIcon(inputStatus(i))" /></span>
                <div class="sw-input-body">
                  <div><code class="sw-code">{{ i.name }}</code> <span class="sw-layer">{{ layerWord(i.layer) }}</span> <b class="sw-status">{{ inputWord(inputStatus(i)) }}</b></div>
                  <div v-if="inputStatus(i) === 'notNow' && i.when?.length" class="sw-muted">{{ tp('switchTree.neededWhen', 'needed when it reads {words}', { words: i.when.join(', ') }) }}</div>
                  <div class="sw-muted" data-testid="sw-input-reason">{{ inputReason(i) }}</div>
                </div>
              </li>
            </ol>
          </article>
        </div>
      </section>

      <section class="sw-rows" :aria-label="t('switchTree.rowsTitle', 'Rows any one admin can change, with no proposal')">
        <h2 class="sw-h2">{{ t('switchTree.rowsTitle', 'Rows any one admin can change, with no proposal') }}</h2>
        <article class="sw-card" data-testid="sw-autoslash">
          <h3 class="sw-h3">{{ t('switchTree.autoSlash', 'Automatic slash, per peer') }}</h3>
          <p v-if="view.rows.auto_slash.read !== 'ok'" class="sw-unread" data-testid="sw-autoslash-unread"><Icon name="mdi:alert" /> {{ tp('switchTree.notReadWhy', 'not read: {why}', { why: view.rows.auto_slash.read }) }}</p>
          <template v-else>
            <p v-if="!slashPeers.length" class="sw-muted">{{ t('switchTree.noSlashPeers', 'No active peer, and none with it on.') }}</p>
            <div v-else class="sw-table-wrap" role="region" tabindex="0" :aria-label="t('switchTree.autoSlash', 'Automatic slash, per peer')">
              <table class="sw-table">
                <thead><tr>
                  <th scope="col">{{ t('switchTree.col.peer', 'Peer') }}</th>
                  <th scope="col">{{ t('switchTree.col.state', 'State') }}</th>
                  <th scope="col">{{ t('switchTree.col.ceiling', 'Ceiling per request') }}</th>
                  <th scope="col">{{ t('switchTree.col.dailyCap', 'Daily cap') }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="p in slashPeers" :key="p.peer" :data-testid="`sw-slash-${p.peer}`">
                    <th scope="row"><b>{{ p.peer }}</b> <span class="sw-muted">{{ peerTypeWord(p.peer_type) }}</span></th>
                    <td><span class="sw-pill" :data-tone="tone(slashState(p))">{{ shortWord(slashState(p)) }}</span></td>
                    <td>{{ p.max_per_request }}<span v-if="p.max_means" class="sw-muted"> · {{ p.max_means }}</span></td>
                    <td>{{ p.daily_cap ?? '' }}<span v-if="p.daily_cap_means" class="sw-muted">{{ p.daily_cap !== null ? ' · ' : '' }}{{ p.daily_cap_means }}</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-if="view.rows.auto_slash.who_changes" class="sw-muted">{{ view.rows.auto_slash.who_changes }}</p>
          </template>
        </article>
        <article class="sw-card" data-testid="sw-policy">
          <h3 class="sw-h3">{{ t('switchTree.policyTitle', 'The enforcement policy') }}</h3>
          <p v-if="policy && policy.read !== 'ok'" class="sw-unread" data-testid="sw-policy-unread"><Icon name="mdi:alert" /> {{ tp('switchTree.notReadWhy', 'not read: {why}', { why: policy.read }) }}</p>
          <template v-else-if="policy">
            <p class="sw-muted" data-testid="sw-policy-source">{{ policySource }}<span v-if="policy.modified_at"> · {{ fmtTime(policy.modified_at) }}</span></p>
            <div v-if="policy.levels?.length" class="sw-table-wrap" role="region" tabindex="0" :aria-label="t('switchTree.policyTitle', 'The enforcement policy')">
              <table class="sw-table">
                <thead><tr>
                  <th scope="col">{{ t('switchTree.col.level', 'Level') }}</th>
                  <th scope="col">{{ t('switchTree.col.slash', 'Slash') }}</th>
                  <th scope="col">{{ t('switchTree.col.actions', 'Actions') }}</th>
                  <th scope="col">{{ t('switchTree.col.pause', 'Pause (days)') }}</th>
                  <th scope="col">{{ t('switchTree.col.review', 'Waits for an admin\'s review') }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="l in policy.levels" :key="l.level" :data-testid="`sw-level-${l.level}`">
                    <th scope="row">{{ l.level }}</th>
                    <td>{{ l.slash_percent ?? '' }}<span v-if="l.slash_percent !== null && l.slash_percent !== undefined">%</span></td>
                    <td><code v-for="a in l.action_types" :key="a" class="sw-code">{{ a }}</code></td>
                    <td>{{ l.pause_days ?? '' }}</td>
                    <td :data-review="l.admin_review_required ? 'yes' : 'no'">{{ yesNo(l.admin_review_required) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="sw-muted" data-testid="sw-policy-proposal">{{ tp('switchTree.policy.proposal', 'The policy says a change needs a proposal: {value}. {read}.', { value: yesNo(policy.policy_change_requires_proposal), read: policy.policy_change_requires_proposal_read || '' }) }}</p>
            <p v-if="policy.who_changes" class="sw-muted">{{ policy.who_changes }}</p>
          </template>
        </article>
      </section>

      <section :aria-label="t('switchTree.allTitle', 'Every switch')">
        <h2 class="sw-h2">{{ t('switchTree.allTitle', 'Every switch') }}</h2>
        <div class="sw-chips" role="group" :aria-label="t('switchTree.filterBy', 'Show')">
          <button type="button" class="sw-chip" :aria-pressed="stateFilter === 'any'" data-testid="sw-filter-any" @click="stateFilter = 'any'">
            {{ t('switchTree.anyState', 'Every state') }} <span class="sw-chip-n">{{ num(inScope.length) }}</span>
          </button>
          <button v-for="s in STATES" :key="s" type="button" class="sw-chip" :data-tone="tone(s)" :aria-pressed="stateFilter === s" :data-testid="`sw-filter-${s}`" @click="stateFilter = s">
            {{ shortWord(s) }} <span class="sw-chip-n">{{ num(scopeCounts[s]) }}</span>
          </button>
        </div>
        <div class="sw-filter-row">
          <label class="sw-field">
            <span class="sw-sr">{{ t('switchTree.scopeLabel', 'Which switches') }}</span>
            <select v-model="scope" data-testid="sw-scope">
              <option value="described">{{ t('switchTree.scope.described', 'Described by hand') }}</option>
              <option value="all">{{ t('switchTree.scope.all', 'Every switch') }}</option>
              <option value="env_only">{{ t('switchTree.scope.envOnly', 'Set only in the env file') }}</option>
              <option value="database">{{ t('switchTree.scope.database', 'Database rows') }}</option>
              <option value="teg">{{ t('switchTree.scope.teg', 'Read by the TEG') }}</option>
              <option value="warnings">{{ t('switchTree.scope.warnings', 'With a warning') }}</option>
            </select>
          </label>
          <label class="sw-field">
            <span class="sw-sr">{{ t('switchTree.search', 'Switch name or what it does') }}</span>
            <input v-model="query" type="search" :placeholder="t('switchTree.search', 'Switch name or what it does')" data-testid="sw-search" />
          </label>
          <span class="sw-muted" data-testid="sw-shown">{{ tp('switchTree.shown', '{n} of {total} shown', { n: num(rows.length), total: num(nodes.length) }) }}</span>
        </div>
        <div class="sw-table-wrap" role="region" tabindex="0" :aria-label="t('switchTree.allTitle', 'Every switch')">
          <table class="sw-table sw-table--all" data-testid="sw-table">
            <thead><tr>
              <th scope="col">{{ t('switchTree.col.switch', 'Switch') }}</th>
              <th scope="col">{{ t('switchTree.col.state', 'State') }}</th>
              <th scope="col">{{ t('switchTree.col.value', 'Value here') }}</th>
              <th scope="col">{{ t('switchTree.col.stated', 'Stated publicly') }}</th>
              <th scope="col">{{ t('switchTree.col.why', 'Why') }}</th>
            </tr></thead>
            <tbody>
              <template v-for="n in rows" :key="n.name">
                <tr class="sw-row" :data-tone="tone(n.state)" :data-testid="`sw-row-${n.name}`">
                  <th scope="row" class="sw-name">
                    <button type="button" class="sw-expand" :aria-expanded="expanded === n.name" @click="toggle(n.name)">
                      <Icon :name="expanded === n.name ? 'mdi:chevron-down' : 'mdi:chevron-right'" /><code>{{ n.name }}</code>
                    </button>
                    <span v-if="n.env_only" class="sw-tag" data-testid="sw-tag-env-only">{{ t('switchTree.tag.envOnly', 'env file only') }}</span>
                    <span v-if="n.layer !== 'env'" class="sw-tag sw-tag--layer">{{ layerWord(n.layer) }}</span>
                    <span v-if="n.backfilled" class="sw-tag sw-tag--undescribed">{{ t('switchTree.tag.undescribed', 'not described yet') }}</span>
                  </th>
                  <td><span class="sw-pill" :data-tone="tone(n.state)" data-testid="sw-cell-state">{{ shortWord(n.state) }}</span></td>
                  <td data-testid="sw-cell-value">{{ valueCell(n) }}</td>
                  <td data-testid="sw-cell-stated">
                    <template v-if="n.stated !== undefined">
                      <span>{{ n.stated ?? t('switchTree.statedNothing', 'nothing') }}</span>
                      <span class="sw-muted"> · {{ n.stated_on_card ? t('switchTree.onCard', 'on the registry card') : t('switchTree.inConfig', 'in the public registry configuration') }}</span>
                      <span v-if="statedGap(n)" class="sw-gap" data-testid="sw-stated-gap"> · {{ t('switchTree.statedGap', 'stated as set; it does not work here') }}</span>
                    </template>
                  </td>
                  <td class="sw-why">
                    <span v-if="n.missing.length">{{ n.missing.join('; ') }}</span>
                    <span v-else-if="n.warnings.length" class="sw-muted">{{ n.warnings[0] }}</span>
                  </td>
                </tr>
                <tr v-if="expanded === n.name" class="sw-detail" :data-testid="`sw-detail-${n.name}`">
                  <td colspan="5">
                    <div class="sw-detail-body">
                    <dl class="sw-facts">
                      <template v-if="n.note"><dt>{{ t('switchTree.detail.what', 'What it does') }}</dt><dd>{{ n.note }}</dd></template>
                      <template v-if="n.refusal"><dt>{{ t('switchTree.detail.refusal', 'While it is off') }}</dt><dd>{{ n.refusal }}</dd></template>
                      <template v-if="n.env_only"><dt>{{ t('switchTree.detail.envOnly', 'Set only in the env file') }}</dt><dd>{{ n.env_only_reason || '' }}</dd></template>
                      <dt>{{ t('switchTree.detail.decidedBy', 'Decided by') }}</dt><dd><code class="sw-code">{{ n.decided_by }}</code> · {{ stateWord(n.state) }}</dd>
                      <template v-if="n.needs.length">
                        <dt>{{ t('switchTree.detail.needs', 'What it needs') }}</dt>
                        <dd><ul class="sw-list"><li v-for="c in n.needs" :key="c.need" :data-ok="c.ok === null ? 'unknown' : String(c.ok)"><code class="sw-code">{{ c.need }}</code> {{ c.reason }}</li></ul></dd>
                      </template>
                      <template v-if="n.warnings.length">
                        <dt>{{ t('switchTree.detail.warnings', 'Warnings') }}</dt>
                        <dd><ul class="sw-list sw-list--warn"><li v-for="w in n.warnings" :key="w">{{ w }}</li></ul></dd>
                      </template>
                      <template v-if="n.pair"><dt>{{ t('switchTree.detail.pair', 'Moves together with') }}</dt><dd><code class="sw-code">{{ n.pair }}</code></dd></template>
                      <template v-if="n.scope"><dt>{{ t('switchTree.detail.scope', 'Set per') }}</dt><dd>{{ n.scope }}</dd></template>
                    </dl>
                    </div>
                  </td>
                </tr>
              </template>
              <tr v-if="!rows.length"><td colspan="5" class="sw-muted" data-testid="sw-none">{{ t('switchTree.noneMatch', 'No switch matches.') }}</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="view.peers" class="sw-peers" data-testid="sw-peers">
        <h2 class="sw-h2">{{ t('switchTree.peersTitle', 'What the other registries state') }}</h2>
        <p class="sw-muted">{{ t('switchTree.peersSub', 'Each peer\'s public registry configuration and env catalog beside this registry\'s: what is set, not whether it works there.') }}</p>
        <p v-if="!view.peers.length" class="sw-muted" data-testid="sw-peers-none">{{ t('switchTree.noPeers', 'This registry names no peer to compare with.') }}</p>
        <ul v-if="stated.unread.length" class="sw-list">
          <li v-for="u in stated.unread" :key="u.peer" class="sw-unread" :data-testid="`sw-peer-unread-${u.peer}`"><Icon name="mdi:alert" /> <b>{{ u.peer }}</b> {{ tp('switchTree.notReadWhy', 'not read: {why}', { why: u.why }) }}</li>
        </ul>
        <div v-if="stated.peers.length" class="sw-table-wrap" role="region" tabindex="0" :aria-label="t('switchTree.peersTitle', 'What the other registries state')">
          <table class="sw-table">
            <thead><tr>
              <th scope="col">{{ t('switchTree.col.switch', 'Switch') }}</th>
              <th scope="col">{{ t('switchTree.here', 'here') }}</th>
              <th v-for="p in stated.peers" :key="p" scope="col">{{ p }}</th>
            </tr></thead>
            <tbody>
              <tr v-for="r in stated.rows" :key="r.name" :data-differs="r.differs" :data-testid="`sw-stated-${r.name}`">
                <th scope="row"><code>{{ r.name }}</code><span v-if="r.differs" class="sw-tag sw-tag--differs">{{ t('switchTree.differs', 'differs') }}</span></th>
                <td>{{ r.here ?? '' }}</td>
                <td v-for="p in stated.peers" :key="p">{{ r.peers[p] ?? '' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.sw-page { padding: 24px; max-width: 1400px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.sw-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.sw-head-actions { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.sw-title { font-size: 1.4rem; font-weight: 600; display: flex; align-items: center; gap: 8px; margin: 0; }
.sw-sub { margin: 4px 0 0; opacity: 0.75; max-width: 80ch; }
.sw-h2 { font-size: 1.1rem; font-weight: 600; margin: 0 0 8px; }
.sw-h3 { font-size: 1rem; font-weight: 600; margin: 0; }
.sw-btn { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border-radius: 8px; border: 1px solid rgba(56, 189, 248, 0.5); background: rgba(56, 189, 248, 0.12); color: inherit; cursor: pointer; }
.sw-btn:disabled { opacity: 0.5; cursor: default; }
.sw-muted { font-size: 0.82rem; opacity: 0.72; margin: 4px 0 0; }
.sw-stale { color: #fbbf24; margin: 0; }
.sw-card { min-width: 0; border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 10px; padding: 14px 16px; background: rgba(15, 23, 42, 0.35); }
.sw-summary { display: flex; flex-direction: column; gap: 8px; }
.sw-role { margin: 0; font-weight: 600; }
.sw-bar { display: flex; height: 14px; border-radius: 7px; overflow: hidden; background: rgba(148, 163, 184, 0.15); }
.sw-bar-seg { flex-basis: 0; min-width: 0; }
.sw-bar-seg[data-tone="bad"], .sw-dot[data-tone="bad"] { background: #ef4444; }
.sw-bar-seg[data-tone="unknown"], .sw-dot[data-tone="unknown"] { background: #a78bfa; }
.sw-bar-seg[data-tone="shadow"], .sw-dot[data-tone="shadow"] { background: #f59e0b; }
.sw-bar-seg[data-tone="ok"], .sw-dot[data-tone="ok"] { background: #10b981; }
.sw-bar-seg[data-tone="off"], .sw-dot[data-tone="off"] { background: #64748b; }
.sw-legend { display: flex; flex-direction: column; gap: 4px; list-style: none; margin: 0; padding: 0; font-size: 0.84rem; }
.sw-legend li { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.sw-legend .sw-muted { margin: 0; }
.sw-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.sw-tree-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.sw-tree { display: flex; flex-direction: column; gap: 6px; }
.sw-tree[data-state="BLOCKED"] { border-color: rgba(239, 68, 68, 0.55); }
.sw-tree[data-state="UNKNOWN"] { border-color: rgba(167, 139, 250, 0.55); }
.sw-tree-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.sw-pill { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 0.76rem; white-space: nowrap; border: 1px solid transparent; }
.sw-pill[data-tone="ok"] { background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.45); color: #6ee7b7; }
.sw-pill[data-tone="off"] { background: rgba(100, 116, 139, 0.12); border-color: rgba(100, 116, 139, 0.35); color: #cbd5e1; }
.sw-pill[data-tone="shadow"] { background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.5); color: #fcd34d; }
.sw-pill[data-tone="bad"] { background: rgba(239, 68, 68, 0.18); border-color: rgba(239, 68, 68, 0.6); color: #fca5a5; font-weight: 600; }
.sw-pill[data-tone="unknown"] { background: rgba(167, 139, 250, 0.14); border-color: rgba(167, 139, 250, 0.5); color: #ddd6fe; }
.sw-list { margin: 4px 0 0; padding-left: 18px; font-size: 0.84rem; }
.sw-list--bad li { color: #fca5a5; }
.sw-list--warn li { color: #fcd34d; }
.sw-list li[data-ok="false"] { color: #fca5a5; }
.sw-list li[data-ok="unknown"] { color: #ddd6fe; }
.sw-inputs { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.sw-input { display: flex; gap: 8px; align-items: flex-start; padding: 6px 8px; border-radius: 8px; background: rgba(2, 6, 23, 0.35); font-size: 0.84rem; }
.sw-input-body { min-width: 0; overflow-wrap: anywhere; }
.sw-input-body .sw-muted { margin: 2px 0 0; }
.sw-mark { flex: none; display: inline-flex; width: 20px; height: 20px; align-items: center; justify-content: center; border-radius: 50%; border: 1px solid rgba(148, 163, 184, 0.4); }
.sw-mark[data-status="holds"] { color: #6ee7b7; border-color: rgba(16, 185, 129, 0.6); }
.sw-mark[data-status="missing"] { color: #fca5a5; border-color: rgba(239, 68, 68, 0.6); }
.sw-mark[data-status="unknown"] { color: #ddd6fe; border-color: rgba(167, 139, 250, 0.6); }
.sw-status { font-weight: 600; }
.sw-input[data-status="missing"] .sw-status { color: #fca5a5; }
.sw-input[data-status="unknown"] .sw-status { color: #ddd6fe; }
.sw-layer { font-size: 0.72rem; padding: 1px 6px; border-radius: 5px; border: 1px solid rgba(148, 163, 184, 0.35); }
.sw-code { display: inline-block; font-size: 0.76rem; padding: 1px 6px; margin: 1px 4px 1px 0; border-radius: 5px; background: rgba(2, 6, 23, 0.55); border: 1px solid rgba(148, 163, 184, 0.2); overflow-wrap: anywhere; }
/* a name in a table cell is never cut: an auto-layout table may squeeze a column down to the narrowest piece its text can break into, and with
   overflow-wrap: anywhere that piece is ONE LETTER. A chip that is the cell's own content keeps its name whole; the table scrolls instead. */
.sw-table td > .sw-code { white-space: nowrap; overflow-wrap: normal; }
.sw-rows { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(420px, 100%), 1fr)); gap: 12px; align-items: start; }
.sw-rows > .sw-h2 { grid-column: 1 / -1; }
.sw-unread { color: #fbbf24; display: flex; align-items: center; gap: 6px; margin: 4px 0 0; font-size: 0.86rem; }
.sw-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.sw-chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 999px; border: 1px solid rgba(148, 163, 184, 0.35); background: transparent; color: inherit; cursor: pointer; font-size: 0.82rem; }
.sw-chip[aria-pressed="true"] { background: rgba(56, 189, 248, 0.18); border-color: rgba(56, 189, 248, 0.7); }
.sw-chip[data-tone="bad"] { border-color: rgba(239, 68, 68, 0.6); }
.sw-chip[data-tone="unknown"] { border-color: rgba(167, 139, 250, 0.6); }
.sw-chip-n { font-variant-numeric: tabular-nums; opacity: 0.8; }
.sw-filter-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 10px 0; }
.sw-field input, .sw-field select { padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(148, 163, 184, 0.35); background: rgba(2, 6, 23, 0.5); color: inherit; min-width: 220px; }
.sw-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.sw-table-wrap { overflow-x: auto; container-type: inline-size; border: 1px solid rgba(148, 163, 184, 0.2); border-radius: 10px; margin-top: 6px; }
.sw-table-wrap:focus-visible { outline: 2px solid rgba(56, 189, 248, 0.8); outline-offset: 2px; }
/* a table is never narrower than its words: below this width its box scrolls sideways inside the page, never the page, never the columns */
.sw-table { width: 100%; min-width: 28rem; border-collapse: collapse; font-size: 0.8rem; }
.sw-table--all { min-width: 46rem; }
.sw-table thead th { background: rgba(15, 23, 42, 0.95); text-align: left; font-weight: 600; padding: 8px; border-bottom: 1px solid rgba(148, 163, 184, 0.25); }
.sw-table td, .sw-table tbody th { padding: 6px 8px; border-bottom: 1px solid rgba(148, 163, 184, 0.1); vertical-align: middle; text-align: left; font-weight: 400; }
.sw-row[data-tone="bad"] { background: rgba(239, 68, 68, 0.07); }
.sw-row[data-tone="unknown"] { background: rgba(167, 139, 250, 0.05); }
.sw-name { min-width: 260px; }
.sw-expand { display: inline-flex; align-items: center; gap: 4px; background: none; border: 0; color: inherit; cursor: pointer; padding: 0; font: inherit; }
.sw-expand code { font-size: 0.8rem; overflow-wrap: anywhere; }
.sw-tag { display: inline-block; font-size: 0.68rem; padding: 1px 6px; border-radius: 999px; margin-left: 6px; border: 1px solid rgba(34, 211, 238, 0.6); color: #67e8f9; }
.sw-tag--layer { border-color: rgba(148, 163, 184, 0.5); color: #cbd5e1; }
.sw-tag--undescribed { border-color: rgba(167, 139, 250, 0.6); color: #ddd6fe; }
.sw-tag--differs { border-color: rgba(245, 158, 11, 0.6); color: #fcd34d; }
.sw-gap { color: #fca5a5; font-weight: 600; }
.sw-why { max-width: 420px; font-size: 0.78rem; }
.sw-detail td { background: rgba(2, 6, 23, 0.45); padding: 0; }
/* the detail runs the whole width of the table; on a narrow screen the part a reader can see is the box's width, so the text keeps to that part and follows it */
.sw-detail-body { position: sticky; left: 0; box-sizing: border-box; width: 100cqw; padding: 6px 8px; }
.sw-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 14px; margin: 4px 0; font-size: 0.84rem; }
.sw-facts dt { opacity: 0.7; }
.sw-facts dd { margin: 0; }
.sw-peers { display: flex; flex-direction: column; gap: 8px; }
tr[data-differs="true"] { background: rgba(245, 158, 11, 0.05); }
@media (max-width: 640px) {
  .sw-page { padding: 16px; }
  .sw-rows { grid-template-columns: minmax(0, 1fr); }
  .sw-field input, .sw-field select { min-width: 0; width: 100%; }
  .sw-filter-row { flex-direction: column; align-items: stretch; }
}
/* on paper nothing scrolls and nothing is cut: the boxes show their whole table, the columns take the page's width, the controls that do nothing on paper go */
@media print {
  .sw-page { padding: 0; max-width: none; }
  .sw-table-wrap { overflow: visible; container-type: normal; }
  .sw-table, .sw-table--all { min-width: 0; }
  .sw-detail-body { position: static; width: auto; }
  /* the table of every switch shares the page's width by columns, its words wrap inside them: on paper a table that is wider than the page is cut by the page */
  .sw-table--all { table-layout: fixed; }
  .sw-table--all thead th:nth-child(1) { width: 30%; }
  .sw-table--all thead th:nth-child(2) { width: 10%; }
  .sw-table--all thead th:nth-child(3) { width: 20%; }
  .sw-table--all thead th:nth-child(4) { width: 18%; }
  .sw-table--all td, .sw-table--all th { overflow-wrap: anywhere; }
  .sw-name { min-width: 0; }
  .sw-why { max-width: none; }
  .sw-field, .sw-btn { display: none; }
  .sw-card, .sw-tree, .sw-table tr { break-inside: avoid; }
}
</style>
