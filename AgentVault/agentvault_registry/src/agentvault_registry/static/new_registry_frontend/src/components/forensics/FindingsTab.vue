<template>
  <div class="lff">
    <div class="lff-bar">
      <div class="lff-tabs">
        <button class="lff-t" :class="{ 'lff-t--on': filter === 'open' }" @click="setFilter('open')">Open</button>
        <button class="lff-t" :class="{ 'lff-t--on': filter === 'acked' }" @click="setFilter('acked')">Acknowledged</button>
        <button class="lff-t" :class="{ 'lff-t--on': filter === 'resolved' }" @click="setFilter('resolved')">Resolved</button>
        <button class="lff-t" :class="{ 'lff-t--on': filter === 'dismissed' }" @click="setFilter('dismissed')">Dismissed</button>
        <button class="lff-t" :class="{ 'lff-t--on': filter === '' }" @click="setFilter('')">All</button>
      </div>
      <span class="lff-spacer"></span>
      <button class="lff-btn" @click="reload" :disabled="store.loadingFindings">
        <Icon name="refresh-cw" class="lff-btn-ico" /> {{ store.loadingFindings ? '…' : 'Refresh' }}
      </button>
    </div>

    <!-- V0682 82-S3 (F8): a scanner that runs but could not read everything it checks says so; its empty inbox is not a clean one -->
    <div v-if="store.findingsFailing && !store.findingsInactive && !store.findingsFailed" class="lff-failing" data-testid="lff-failing">
      <Icon name="mdi:alert" class="lff-failing-ico" />
      <div>
        <strong>Scanner failing.</strong> Its last cycle failed: {{ store.findingsScanner?.last_error || 'no reason recorded' }}.
        A source it cannot read can hide a finding.
        Last complete cycle: {{ store.findingsScanner?.last_success_at ? fromNow(store.findingsScanner.last_success_at) : 'none recorded' }}.
      </div>
    </div>

    <!-- V0683 83-SW: the swarm scanner's own notices: it runs in shadow, or its last cycle could not read everything -->
    <div v-if="swarmOn && store.swarmFailing && !store.findingsFailed" class="lff-failing" data-testid="lff-swarm-failing">
      <Icon name="mdi:alert" class="lff-failing-ico" />
      <div>
        <strong>Swarm scanner failing.</strong> Its last cycle failed: {{ store.swarm?.last_error || 'no reason recorded' }}.
        A pattern in what it could not read is not listed.
        Last complete cycle: {{ store.swarm?.last_success_at ? fromNow(store.swarm.last_success_at) : 'none recorded' }}.
      </div>
    </div>
    <div v-else-if="swarmOn && !store.findingsFailed" class="lff-swarm-on" data-testid="lff-swarm-on">
      Swarm scanner in shadow: it records patterns across many accounts for this frame's admins and acts on no account.
    </div>

    <div v-if="store.findingsInactive" class="lff-inactive">
      <Icon name="mdi:information" class="lff-inactive-ico" />
      <div>
        <strong>Scanner inactive.</strong> The continuous Open-Findings worker is shipped but <code>FORENSIC_SCANNER_ENABLED=false</code>
        (default). Enable it per-frame to populate this inbox (it runs the registry-rail inventory + EventStore detector scan on a
        leader-elected interval and tracks first-seen/last-seen/ack). Until then, use the <b>Stuck Funds</b> board + <b>Query</b> for on-demand checks.
      </div>
    </div>

    <ReadFailedNotice v-if="store.findingsFailed" :retry="reload" data-testid="lff-unread" />
    <div v-else-if="store.openFindings.length" class="lff-list">
      <div v-for="fd in store.openFindings" :key="fd.finding_key" class="lff-card" :class="`lff-card--${fd.severity}`"
           :data-finding="fd.finding_key">
        <div class="lff-card-bar"></div>
        <div class="lff-card-body">
          <div class="lff-card-top">
            <span class="lff-sev" :class="`lff-sev--${fd.severity}`">{{ fd.severity }}</span>
            <span class="lff-title">{{ fd.title }}</span>
            <span class="lff-src">{{ fd.detector || fd.source }}</span>
            <span v-if="fd.status !== 'open'" class="lff-acked" :class="`lff-state--${fd.status}`">{{ fd.status }}</span>
            <span class="lff-spacer"></span>
            <span v-if="fd.count != null" class="lff-count">{{ fd.count }}</span>
            <button v-if="hasDrawer(fd)" class="lff-act" data-testid="lff-details" @click="toggle(fd.finding_key)">
              {{ openKey === fd.finding_key ? 'close' : 'details' }}
            </button>
            <button v-if="fd.status === 'open'" class="lff-ack" @click="ack(fd.finding_key)">ack</button>
            <button v-if="fd.status === 'open' || fd.status === 'acked'" class="lff-act" data-testid="lff-resolve"
                    :disabled="busyKey === fd.finding_key" @click="decide(fd, 'resolved')">resolve</button>
            <button v-if="fd.status === 'open' || fd.status === 'acked'" class="lff-act" data-testid="lff-dismiss"
                    :disabled="busyKey === fd.finding_key" @click="decide(fd, 'dismissed')">dismiss</button>
            <button v-if="fd.status === 'resolved' || fd.status === 'dismissed'" class="lff-act" data-testid="lff-reopen"
                    :disabled="busyKey === fd.finding_key" @click="decide(fd, 'open')">open again</button>
          </div>
          <div class="lff-detail">{{ fd.detail }}</div>
          <div v-if="decideError[fd.finding_key]" class="lff-error" data-testid="lff-decide-error">{{ decideError[fd.finding_key] }}</div>
          <div class="lff-meta">
            <span v-if="fd.amount != null">{{ fmt(fd.amount) }} {{ fd.currency || '' }}</span>
            <span v-if="fd.frame">{{ fd.frame }}</span>
            <span v-if="fd.first_seen">first {{ fromNow(fd.first_seen) }}</span>
            <span v-if="fd.last_seen">last {{ fromNow(fd.last_seen) }}</span>
            <code class="lff-key">{{ fd.finding_key }}</code>
          </div>

          <!-- V0683 83-SW: the evidence drawer: what the scanner saw, the account, and a person's decision -->
          <div v-if="openKey === fd.finding_key" class="lff-drawer" data-testid="lff-drawer">
            <div v-if="fd.subject" class="lff-drawer-row">
              <span class="lff-k">Account</span><code class="lff-key">{{ fd.subject }}</code>
              <a v-if="fd.subject.startsWith('did:')" class="lff-link" data-testid="lff-hold-link"
                 :href="`#/admin/enforcement?did=${encodeURIComponent(fd.subject)}`">Open in Enforcement (hold its funds)</a>
            </div>
            <div v-if="fd.window_seconds" class="lff-drawer-row">
              <span class="lff-k">Window</span>
              <span>{{ windowText(fd.window_seconds) }}<template v-if="fd.first_payment_at">, first payment counted {{ fromNow(fd.first_payment_at) }}</template></span>
              <span v-if="fd.detector_version" class="lff-muted">detector version {{ fd.detector_version }}</span>
            </div>
            <template v-if="fd.evidence">
              <div class="lff-drawer-row lff-facts">
                <span v-for="[k, v] in facts(fd.evidence)" :key="k" class="lff-fact"><span class="lff-k">{{ label(k) }}</span> {{ v }}</span>
              </div>
              <div v-if="fd.evidence.search_cut_short" class="lff-error">The chain search stopped at its budget: a longer chain may exist.</div>
              <table v-if="Array.isArray(fd.evidence.payers_sample) && fd.evidence.payers_sample.length" class="lff-table" data-testid="lff-payers">
                <thead><tr><th>Payer</th><th>Owner</th><th>Amount</th><th>First payment</th><th>Counted as</th></tr></thead>
                <tbody>
                  <tr v-for="p in fd.evidence.payers_sample" :key="p.payer">
                    <td><code>{{ p.payer }}</code></td><td>{{ p.owner ?? '—' }}</td><td>{{ p.amount }}</td>
                    <td>{{ p.first_at ? fromNow(p.first_at) : '—' }}</td><td>{{ p.new || 'not new' }}</td>
                  </tr>
                </tbody>
              </table>
              <table v-if="Array.isArray(fd.evidence.chain) && fd.evidence.chain.length" class="lff-table" data-testid="lff-chain">
                <thead><tr><th>Hop</th><th>From</th><th>To</th><th>Amount</th><th>At</th><th>FX</th></tr></thead>
                <tbody>
                  <tr v-for="(c, n) in fd.evidence.chain" :key="n">
                    <td>{{ n + 1 }}</td><td><code>{{ c.payer }}</code></td><td><code>{{ c.payee }}</code></td><td>{{ c.amount }}</td>
                    <td>{{ c.at ? fromNow(c.at) : '—' }}</td>
                    <td>{{ c.fx_swap ? `${c.amount_out} ${c.unit_out || ''}` : '' }}</td>
                  </tr>
                </tbody>
              </table>
            </template>
            <div v-if="fd.acked_by || fd.resolved_by" class="lff-drawer-row lff-muted">
              <span v-if="fd.acked_by">acked by {{ fd.acked_by }} {{ fd.acked_at ? fromNow(fd.acked_at) : '' }}</span>
              <span v-if="fd.resolved_by">{{ fd.status === 'dismissed' ? 'dismissed' : 'resolved' }} by {{ fd.resolved_by }} {{ fd.resolved_at ? fromNow(fd.resolved_at) : '' }}</span>
            </div>
            <div v-if="fd.note" class="lff-drawer-row"><span class="lff-k">Note</span><span>{{ fd.note }}</span></div>
            <div class="lff-drawer-row">
              <textarea v-model="notes[fd.finding_key]" class="lff-note" aria-label="A note kept with your decision" maxlength="2000" rows="2"
                        placeholder="A note kept with your decision (optional)" data-testid="lff-note"></textarea>
            </div>
          </div>
        </div>
      </div>
    </div>
    <div v-else-if="!store.loadingFindings && (!store.findingsInactive || swarmOn)" class="lff-empty">
      <template v-if="store.findingsFailing || (swarmOn && store.swarmFailing)">No {{ filter || '' }} findings in what the scanner could read.</template>
      <template v-else><Icon name="check" class="lff-empty-ico" /> No {{ filter || '' }} findings.</template>
    </div>

    <!-- V0683 83-SW: the accounts the swarm scanner leaves out (read when opened) -->
    <div v-if="swarmOn" class="lff-ex">
      <button class="lff-act" data-testid="lff-ex-toggle" @click="toggleExclusions">
        {{ exOpen ? 'Hide' : 'Show' }} the accounts the swarm scanner leaves out
      </button>
      <div v-if="exOpen" class="lff-ex-body" data-testid="lff-ex">
        <div class="lff-muted">Always left out: the frame's system accounts and canary agents. An agent here is left out by its DID; a developer by its id (every agent of theirs).</div>
        <div v-if="exError" class="lff-error" data-testid="lff-ex-error">{{ exError }}</div>
        <div v-for="x in exclusions" :key="x.id" class="lff-ex-row">
          <span class="lff-src">{{ x.kind }}</span><code class="lff-key">{{ x.value }}</code>
          <span class="lff-muted">{{ x.reason }}<template v-if="x.created_by"> ({{ x.created_by }})</template></span>
          <span class="lff-spacer"></span>
          <button class="lff-act" :disabled="exBusy" @click="removeExclusion(x.id)">count again</button>
        </div>
        <div v-if="!exclusions.length && !exError" class="lff-muted">None.</div>
        <div class="lff-ex-add">
          <select v-model="exKind" class="lff-in" aria-label="What to leave out" data-testid="lff-ex-kind">
            <option value="agent">agent (DID)</option><option value="developer">developer (id)</option>
          </select>
          <input v-model="exValue" class="lff-in lff-in--wide" aria-label="The agent's DID or the developer's id" :placeholder="exKind === 'agent' ? 'did:…' : 'developer id'" data-testid="lff-ex-value" />
          <input v-model="exReason" class="lff-in lff-in--wide" aria-label="Why it is left out" maxlength="500" placeholder="why it is left out" data-testid="lff-ex-reason" />
          <button class="lff-act" :disabled="exBusy || !exValue.trim() || !exReason.trim()" data-testid="lff-ex-add" @click="addExclusion">leave out</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
import { computed, onMounted, reactive, ref } from 'vue'
import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'
import Icon from '@/components/Icon.vue'
import { useForensicsStore } from '@/stores/forensics'
import { forensicsApi, type FindingStatus, type OpenFinding, type SwarmExclusion } from '@/services/api/forensics'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
dayjs.extend(relativeTime)
const store = useForensicsStore()
const filter = ref<FindingStatus | ''>('open')
const swarmOn = computed(() => !!store.swarm?.enabled)

function setFilter(v: FindingStatus | '') { filter.value = v; reload() }
function reload() { store.loadFindings(filter.value || undefined) }
function ack(key: string) { store.ackFinding(key) }
function fmt(n: number) { return n.toLocaleString(appLocale(), { maximumFractionDigits: 4 }) }
function fromNow(ts?: string) { return ts ? dayjs(ts).fromNow() : '—' }

// V0683 83-SW: the drawer, and a person's decision with its note
const openKey = ref<string | null>(null)
const busyKey = ref<string | null>(null)
const notes = reactive<Record<string, string>>({})
const decideError = reactive<Record<string, string>>({})
function hasDrawer(fd: OpenFinding) { return !!(fd.evidence || fd.subject || fd.note || fd.window_seconds) }
function toggle(key: string) { openKey.value = openKey.value === key ? null : key }
async function decide(fd: OpenFinding, state: FindingStatus) {
  busyKey.value = fd.finding_key
  decideError[fd.finding_key] = ''
  try {
    decideError[fd.finding_key] = await store.setFindingState(fd.finding_key, state, notes[fd.finding_key])
    if (!decideError[fd.finding_key]) notes[fd.finding_key] = ''
  } finally {
    busyKey.value = null
  }
}
const SKIP = new Set(['payers_sample', 'chain', 'search_cut_short', 'window_start', 'window_end', 'window_seconds'])
const LABELS: Record<string, string> = {
  payers: 'payers', owners: 'owners', new_payers: 'new payers', new_share: 'new share', payments: 'payments',
  middle_amount: 'middle payment', small_amount: 'small here', total: 'total', hops: 'hops', seconds: 'seconds',
  first_amount: 'first hop', last_amount: 'last hop',
}
function facts(ev: Record<string, any>): [string, string][] {
  return Object.entries(ev).filter(([k, v]) => !SKIP.has(k) && (typeof v !== 'object' || v === null))
    .map(([k, v]) => [k, v === null ? '—' : String(v)])
}
function label(k: string) { return LABELS[k] || k.replace(/_/g, ' ') }
function windowText(sec: number) { return sec >= 3600 ? `${sec / 3600} h` : sec >= 60 ? `${sec / 60} min` : `${sec} s` }

// V0683 83-SW: exclusions, read when the panel opens
const exOpen = ref(false)
const exclusions = ref<SwarmExclusion[]>([])
const exError = ref('')
const exBusy = ref(false)
const exKind = ref<'agent' | 'developer'>('agent')
const exValue = ref('')
const exReason = ref('')
function refusal(e: any, fallback: string) {
  const d = e?.response?.data?.detail
  return typeof d === 'string' && d ? d : fallback
}
async function loadExclusions() {
  exError.value = ''
  try { exclusions.value = await forensicsApi.swarmExclusions() } catch (e) { exError.value = refusal(e, 'The exclusions could not be read.') }
}
function toggleExclusions() { exOpen.value = !exOpen.value; if (exOpen.value) void loadExclusions() }
async function addExclusion() {
  exBusy.value = true
  exError.value = ''
  try {
    await forensicsApi.addSwarmExclusion({ kind: exKind.value, value: exValue.value.trim(), reason: exReason.value.trim() })
    exValue.value = ''; exReason.value = ''
    await loadExclusions()
  } catch (e) {
    exError.value = refusal(e, 'Nothing was left out.')
  } finally {
    exBusy.value = false
  }
}
async function removeExclusion(id: number) {
  exBusy.value = true
  exError.value = ''
  try {
    await forensicsApi.removeSwarmExclusion(id)
    await loadExclusions()
  } catch (e) {
    exError.value = refusal(e, 'The exclusion was not removed.')
  } finally {
    exBusy.value = false
  }
}
onMounted(() => reload())
</script>

<style scoped>
.lff { --cyan:var(--nc-primary,#00d2d2); --cyan-rgb:var(--nc-primary-rgb,0,210,210); --muted:#6b7785;
  --border:rgba(var(--cyan-rgb),0.18); --mono:'IBM Plex Mono',monospace; --red:#ff3366; --amber:#ff9500; --green:#00ff88; color:#e8eaed; }
.lff-bar { display:flex; align-items:center; margin-bottom:14px; }
.lff-tabs { display:flex; gap:4px; }
.lff-t { background:transparent; border:1px solid var(--border); color:var(--muted); border-radius:6px; padding:5px 12px; font-size:12px; cursor:pointer; }
.lff-t--on { background:rgba(var(--cyan-rgb),0.12); color:var(--cyan); border-color:rgba(var(--cyan-rgb),0.4); }
.lff-spacer { flex:1; }
.lff-btn { display:inline-flex; align-items:center; gap:6px; background:rgba(var(--cyan-rgb),0.12); color:var(--cyan); border:1px solid rgba(var(--cyan-rgb),0.35); border-radius:4px; padding:6px 12px; font-size:12px; cursor:pointer; }
.lff-btn-ico { width:14px; height:14px; }
.lff-inactive { display:flex; gap:10px; align-items:flex-start; padding:14px; border:1px dashed var(--border); border-radius:8px; color:var(--muted); font-size:12px; line-height:1.55; }
.lff-inactive-ico { width:18px; height:18px; color:var(--cyan); flex-shrink:0; margin-top:1px; }
.lff-failing { display:flex; gap:10px; align-items:flex-start; padding:14px; margin-bottom:14px; border:1px solid rgba(255,149,0,0.45); border-radius:8px; font-size:12px; line-height:1.55; }
.lff-failing-ico { width:18px; height:18px; color:var(--amber); flex-shrink:0; margin-top:1px; }
.lff-inactive code { background:rgba(255,255,255,0.05); padding:1px 5px; border-radius:3px; font-family:var(--mono); }
.lff-list { display:flex; flex-direction:column; gap:8px; }
.lff-card { display:flex; background:rgba(var(--cyan-rgb),0.025); border:1px solid var(--border); border-radius:8px; overflow:hidden; }
.lff-card-bar { width:4px; flex-shrink:0; }
.lff-card--high .lff-card-bar, .lff-card--critical .lff-card-bar { background:var(--red); }
.lff-card--warn .lff-card-bar { background:var(--amber); }
.lff-card--info .lff-card-bar { background:#9ad6ff; }
.lff-card-body { padding:10px 14px; flex:1; min-width:0; }
.lff-card-top { display:flex; align-items:center; gap:9px; flex-wrap:wrap; }
.lff-title { font-size:13px; font-weight:700; }
.lff-src { font-size:9px; text-transform:uppercase; letter-spacing:0.06em; color:var(--muted); border:1px solid var(--border); border-radius:6px; padding:1px 6px; }
.lff-acked { font-size:9px; color:var(--green); }
.lff-sev { font-size:9px; font-weight:800; text-transform:uppercase; padding:2px 8px; border-radius:8px; }
.lff-sev--high, .lff-sev--critical { background:rgba(255,51,102,0.2); color:#ff6b8a; }
.lff-sev--warn { background:rgba(255,149,0,0.2); color:var(--amber); }
.lff-sev--info { background:rgba(154,214,255,0.16); color:#9ad6ff; }
.lff-count { font-family:var(--mono); font-weight:700; color:#d6e2ee; }
.lff-ack { background:transparent; border:1px solid var(--border); color:var(--muted); border-radius:4px; padding:3px 10px; font-size:11px; cursor:pointer; }
.lff-ack:hover { color:var(--green); border-color:rgba(0,255,136,0.4); }
.lff-detail { font-size:12px; color:var(--muted); margin-top:5px; line-height:1.5; }
.lff-meta { display:flex; gap:14px; flex-wrap:wrap; margin-top:7px; font-size:10px; color:var(--muted); font-family:var(--mono); align-items:center; }
.lff-key { background:rgba(255,255,255,0.04); padding:1px 6px; border-radius:3px; }
.lff-empty { text-align:center; padding:30px; color:var(--green); font-size:13px; display:flex; gap:8px; align-items:center; justify-content:center; }
.lff-empty-ico { width:18px; height:18px; }
.lff-act { background:transparent; border:1px solid var(--border); color:var(--muted); border-radius:4px; padding:3px 10px; font-size:11px; cursor:pointer; }
.lff-act:hover:not(:disabled) { color:var(--cyan); border-color:rgba(var(--cyan-rgb),0.4); }
.lff-act:disabled { opacity:0.5; cursor:default; }
.lff-state--resolved { color:var(--cyan); }
.lff-state--dismissed { color:var(--muted); }
.lff-swarm-on { padding:8px 12px; margin-bottom:12px; border:1px dashed var(--border); border-radius:8px; color:var(--muted); font-size:11px; }
.lff-error { color:#ff6b8a; font-size:11px; margin-top:5px; }
.lff-muted { color:var(--muted); font-size:11px; }
.lff-drawer { margin-top:10px; padding:10px 12px; border-top:1px dashed var(--border); display:flex; flex-direction:column; gap:8px; font-size:12px; }
.lff-drawer-row { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
.lff-k { font-size:10px; text-transform:uppercase; letter-spacing:0.06em; color:var(--muted); }
.lff-facts { gap:14px; }
.lff-fact { font-family:var(--mono); font-size:11px; }
.lff-link { color:var(--cyan); font-size:11px; text-decoration:underline; }
.lff-table { width:100%; border-collapse:collapse; font-size:11px; }
.lff-table th { text-align:left; color:var(--muted); font-weight:600; padding:3px 6px; border-bottom:1px solid var(--border); }
.lff-table td { padding:3px 6px; border-bottom:1px solid rgba(255,255,255,0.04); word-break:break-all; }
.lff-note { width:100%; background:rgba(255,255,255,0.03); border:1px solid var(--border); border-radius:4px; color:#e8eaed; font-size:12px; padding:6px 8px; resize:vertical; }
.lff-ex { margin-top:18px; }
.lff-ex-body { margin-top:10px; display:flex; flex-direction:column; gap:8px; padding:10px 12px; border:1px solid var(--border); border-radius:8px; }
.lff-ex-row { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
.lff-ex-add { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
.lff-in { background:rgba(255,255,255,0.03); border:1px solid var(--border); border-radius:4px; color:#e8eaed; font-size:12px; padding:5px 8px; }
.lff-in--wide { flex:1; min-width:180px; }
</style>
