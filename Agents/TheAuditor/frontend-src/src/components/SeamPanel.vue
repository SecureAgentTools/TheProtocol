<!--
  Between frames (TPSA-SEAM-1.0, V0677 77-S5): conservation across the seam between two frames.

  Each frame's own checks above prove its ledger conserves inside itself. A move between two frames has a leg on each ledger,
  and nothing above compares them. The auditor's network step (77-S3) reads both frames' own stores to a stated position, ties
  each move by its own ids and puts it in one class; this panel shows its newest signed verdict per pair, as published. The
  amounts are the payload's exact strings. Anyone can recompute a verdict from the two stores: check_seam in the SDK
  (theprotocol.seam). The panel hides itself on an auditor without the route.
-->
<template>
  <section v-if="answer" class="au-seam" data-testid="seam-panel">
    <div class="au-seam-head">
      <span class="au-seam-glyph" aria-hidden="true">&#x29C9;</span>
      <span class="au-label">BETWEEN FRAMES</span>
      <InfoDot title="What the seam check proves" testid="info-au-seam-sub">
        A move between two frames leaves a leg on each ledger. The auditor reads both frames&rsquo; own stores to a stated
        position and ties every move by its own ids: <b>matched</b> (both legs agree, in one unit or through the recomputed
        rate), <b>in flight</b> or <b>refunded</b> (healthy), <b>late</b> (one leg past its deadline: a warning),
        <b>unequal</b> or <b>orphan</b> (a breach). What it cannot tie reads <b>not measured</b>, never matched.
        Recompute any verdict yourself with <code>check_seam</code> in the SDK.
      </InfoDot>
      <span class="au-seam-std">{{ answer.standard || 'TPSA-SEAM-1.0' }}</span>
      <span class="au-seam-spacer"></span>
      <span :class="['au-seam-agg', 'v-' + agg]" data-testid="seam-agg">
        <span class="au-seam-agg-dot"></span>{{ verdictLabel(agg) }}
      </span>
    </div>
    <div class="au-seam-mode" data-testid="seam-mode">mode <b>{{ answer.mode }}</b> &middot; {{ modeNote(answer.mode) }}</div>

    <div v-if="!pairs.length" class="au-seam-empty" data-testid="seam-empty">
      No seam verdict for this tier yet.
    </div>

    <div class="au-seam-grid">
      <article v-for="p in pairs" :key="p.row.pair" :class="['au-seam-card', 'v-' + p.payload.verdict]"
               :data-testid="'seam-pair-' + p.row.pair">
        <header class="au-seam-card-head">
          <span class="au-seam-pair">{{ p.names[0] }} <span class="au-seam-tilde">&harr;</span> {{ p.names[1] }}</span>
          <span :class="['au-seam-badge', 'v-' + p.payload.verdict]" data-testid="seam-verdict">{{ verdictLabel(p.payload.verdict) }}</span>
        </header>

        <div class="au-seam-classes">
          <span v-for="c in SEAM_CLASSES" :key="c.key" :class="['au-seam-cls', 't-' + c.tone, { zero: !(p.payload.counts[c.key] > 0) }]"
                :data-testid="'seam-count-' + c.key">
            <b class="au-mono">{{ p.payload.counts[c.key] ?? 0 }}</b> {{ c.label }}
          </span>
        </div>

        <table v-if="sumRows(p.payload).length" class="au-seam-sums">
          <thead><tr><th>path</th><th>unit</th><th>sent</th><th>refunded</th><th>credited</th><th>open</th></tr></thead>
          <tbody>
            <tr v-for="r in sumRows(p.payload)" :key="r.path + r.unit">
              <td>{{ r.path }}</td><td>{{ r.unit }}</td>
              <td class="au-mono">{{ r.sent }}</td><td class="au-mono">{{ r.refunded }}</td>
              <td class="au-mono">{{ r.credited }}</td><td class="au-mono">{{ r.open }}</td>
            </tr>
          </tbody>
        </table>
        <div v-else class="au-seam-quiet">nothing crossed between them in the window read</div>

        <ul class="au-seam-inv">
          <li :class="'w-' + invariantWord(p.payload.invariants.every_credit_has_a_send).replace(/ /g, '-')">
            every credit has a send: <b>{{ invariantWord(p.payload.invariants.every_credit_has_a_send) }}</b></li>
          <li :class="'w-' + invariantWord(p.payload.invariants.one_unit_balances).replace(/ /g, '-')">
            in one unit, sent less refunded is credited plus open: <b>{{ invariantWord(p.payload.invariants.one_unit_balances) }}</b></li>
          <li :class="'w-' + invariantWord(p.payload.invariants.fx_reserves_agree).replace(/ /g, '-')">
            the FX reserves agree at the recomputed rate: <b>{{ invariantWord(p.payload.invariants.fx_reserves_agree) }}</b></li>
          <li v-for="(ok, td) in p.payload.invariants.reserves_match_their_moves" :key="td"
              :class="'w-' + invariantWord(ok).replace(/ /g, '-')">
            {{ nameOf(String(td)) }}&rsquo;s reserve equals its recorded moves: <b>{{ invariantWord(ok) }}</b></li>
        </ul>

        <div v-if="p.payload.findings.length" class="au-seam-findings" data-testid="seam-findings">
          <div class="au-seam-sub">findings</div>
          <div v-for="f in findingsShown(p.payload).shown" :key="f.class + f.path + f.id + f.seq" :class="['au-seam-find', 'c-' + f.class]">
            <span class="au-seam-find-cls">{{ f.class }}</span>
            <span class="au-mono au-seam-find-id" :title="f.id">{{ f.path }} {{ f.id }}</span>
            <span class="au-seam-find-why">{{ f.reason ? f.reason.replace(/_/g, ' ') : '' }} &middot; seq {{ f.seq }}</span>
          </div>
          <div v-if="findingsShown(p.payload).more" class="au-seam-more">
            and {{ findingsShown(p.payload).more }} more in the signed row
          </div>
        </div>

        <div v-if="notMeasured(p.payload).length" class="au-seam-nm">
          not measured: <span v-for="r in notMeasured(p.payload)" :key="r.reason">{{ r.reason }} <b class="au-mono">{{ r.n }}</b></span>
        </div>

        <footer class="au-seam-foot">
          <span v-for="f in p.payload.frames" :key="f.frame" class="au-seam-pos" :title="'read at ' + (f.read_at || 'n/a')">
            {{ nameOf(f.frame) }} to seq <b class="au-mono">{{ f.position }}</b>
          </span>
          <span :class="['au-seam-at', { stale: isStale(p.payload, now) }]">
            computed {{ p.payload.computed_at.slice(11, 19) }}Z<span v-if="isStale(p.payload, now)"> &middot; over 15 min old</span>
          </span>
          <a class="au-seam-link" :href="'/api/auditor/seam/' + encodeURIComponent(p.row.pair)" target="_blank" rel="noopener">
            signed row #{{ p.payload.chain_index }} &middot; key {{ p.row.kid }}
          </a>
        </footer>
      </article>
    </div>

    <div v-if="unpaired.length" class="au-seam-unpaired" data-testid="seam-unpaired">
      not in any pair: <span v-for="u in unpaired" :key="u.id">{{ nameOfId(u.id) }} ({{ u.reason.replace(/_/g, ' ') }})</span>
    </div>
  </section>
</template>

<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import InfoDot from './InfoDot.vue'
import { useAuditorStore } from '@/stores/auditorStore'
import type { SeamAnswer } from '@/types/auditor'
import {
  SEAM_CLASSES, aggregateVerdict, asSeamAnswer, findingsShown, invariantWord, isStale, modeNote, notMeasured,
  pairsForTier, sumRows, unpairedForTier, verdictLabel,
} from '@/composables/seamView'

const store = useAuditorStore()
const { frames, mode } = storeToRefs(store)

const answer = ref<SeamAnswer | null>(null)
const now = ref(Date.now())
const POLL_MS = 60_000   // one verdict per pair per audit cycle (60 s)
let timer: ReturnType<typeof setInterval> | null = null

async function load() {
  try {
    const { data } = await axios.get('/api/auditor/seam')
    answer.value = asSeamAnswer(data)   // null on an auditor that answers this path with its page
  } catch {
    answer.value = null
  }
  now.value = Date.now()
}

const pairs = computed(() => pairsForTier(answer.value, frames.value || []))
const unpaired = computed(() => unpairedForTier(answer.value, mode.value))
const agg = computed(() => aggregateVerdict(pairs.value))

function nameOf(td: string): string {
  const f = (frames.value || []).find((x) => (x.trust_domain || '').toLowerCase() === td.toLowerCase())
  return f ? f.name : td
}
function nameOfId(id: string): string {
  const f = (frames.value || []).find((x) => x.id === id)
  return f ? f.name : id
}

onMounted(() => { load(); timer = setInterval(load, POLL_MS) })
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<style scoped>
.au-seam { margin: 22px 0; }
.au-seam-head { display: flex; align-items: center; gap: 10px; margin-bottom: 4px; }
.au-seam-glyph { color: #9fc7ff; font-size: 16px; }
.au-label { font-family: var(--au-mono, ui-monospace, monospace); font-size: 12px; font-weight: 800; letter-spacing: 0.18em; color: #cfe9e2; }
.au-seam-std { font-family: var(--au-mono, monospace); font-size: 9.5px; letter-spacing: 0.1em; color: #6f8a83; border: 1px solid rgba(159,199,255,0.25); border-radius: 99px; padding: 2px 8px; }
.au-seam-spacer { flex: 1; }
.au-seam-agg { display: inline-flex; align-items: center; gap: 7px; font-family: var(--au-mono, monospace); font-size: 10.5px; font-weight: 800; letter-spacing: 0.1em; padding: 3px 10px; border-radius: 99px; }
.au-seam-agg-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.v-ok { color: #7fe9c8; }
.v-warning { color: #ffcf6b; }
.v-breach { color: #ff9b8a; }
.v-not_measured, .v-none { color: #9fb8b2; }
.au-seam-agg.v-ok, .au-seam-badge.v-ok { background: rgba(127,233,200,0.10); border: 1px solid rgba(127,233,200,0.3); }
.au-seam-agg.v-warning, .au-seam-badge.v-warning { background: rgba(255,207,107,0.10); border: 1px solid rgba(255,207,107,0.35); }
.au-seam-agg.v-breach, .au-seam-badge.v-breach { background: rgba(248,113,113,0.12); border: 1px solid rgba(248,113,113,0.4); }
.au-seam-agg.v-not_measured, .au-seam-agg.v-none, .au-seam-badge.v-not_measured { background: rgba(159,184,178,0.08); border: 1px solid rgba(159,184,178,0.25); }
.au-seam-agg.v-breach .au-seam-agg-dot { animation: seamPulse 1.5s ease-in-out infinite; }
.au-seam-mode { font-size: 11px; color: #8aa39d; margin: 2px 0 12px; }
.au-seam-mode b { color: #cfe9e2; font-family: var(--au-mono, monospace); }
.au-seam-empty, .au-seam-quiet { font-size: 11.5px; color: #6f8a83; margin: 6px 0; }
.au-mono { font-family: var(--au-mono, ui-monospace, monospace); }

.au-seam-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); gap: 14px; }
.au-seam-card { border-radius: 14px; padding: 14px 16px; background: linear-gradient(180deg, rgba(20,32,44,0.40), rgba(12,18,24,0.20)); border: 1px solid rgba(159,199,255,0.18); color: #d6e4ee; }
.au-seam-card.v-breach { border-color: rgba(248,113,113,0.40); background: linear-gradient(180deg, rgba(60,22,20,0.45), rgba(22,12,12,0.25)); }
.au-seam-card.v-warning { border-color: rgba(255,207,107,0.35); }
.au-seam-card-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.au-seam-pair { font-weight: 800; color: #e6f5f0; font-size: 15px; }
.au-seam-tilde { color: #6f8a83; font-weight: 400; margin: 0 4px; }
.au-seam-badge { font-family: var(--au-mono, monospace); font-size: 10px; font-weight: 800; letter-spacing: 0.1em; padding: 2px 9px; border-radius: 99px; }

.au-seam-classes { display: flex; flex-wrap: wrap; gap: 6px 12px; margin-bottom: 10px; font-size: 11px; color: #9fb8b2; }
.au-seam-cls b { font-size: 13px; }
.au-seam-cls.t-ok b { color: #7fe9c8; }
.au-seam-cls.t-warn b { color: #ffcf6b; }
.au-seam-cls.t-bad b { color: #ff9b8a; }
.au-seam-cls.t-dim b { color: #9fb8b2; }
.au-seam-cls.zero { opacity: 0.45; }

.au-seam-sums { width: 100%; border-collapse: collapse; font-size: 11px; margin-bottom: 10px; }
.au-seam-sums th { text-align: left; font-weight: 600; color: #6f8a83; border-bottom: 1px solid rgba(159,199,255,0.15); padding: 3px 6px 3px 0; }
.au-seam-sums td { padding: 3px 6px 3px 0; color: #cfe0ea; font-variant-numeric: tabular-nums; }

.au-seam-inv { list-style: none; padding: 0; margin: 0 0 10px; font-size: 11px; color: #9fb8b2; }
.au-seam-inv li { padding: 1px 0; }
.au-seam-inv .w-holds b { color: #7fe9c8; }
.au-seam-inv .w-fails b { color: #ff9b8a; }
.au-seam-inv .w-nothing-to-check b { color: #6f8a83; font-weight: 500; }

.au-seam-sub { font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; color: #6f8a83; margin-bottom: 4px; }
.au-seam-findings { border-top: 1px dashed rgba(159,199,255,0.15); padding-top: 8px; margin-bottom: 8px; }
.au-seam-find { display: grid; grid-template-columns: 70px 1fr; gap: 0 8px; font-size: 11px; padding: 2px 0; }
.au-seam-find-cls { font-weight: 800; text-transform: uppercase; font-size: 9.5px; letter-spacing: 0.08em; }
.au-seam-find.c-unequal .au-seam-find-cls, .au-seam-find.c-orphan .au-seam-find-cls { color: #ff9b8a; }
.au-seam-find.c-late .au-seam-find-cls { color: #ffcf6b; }
.au-seam-find-id { overflow-wrap: anywhere; color: #cfe0ea; }
.au-seam-find-why { grid-column: 2; color: #8aa39d; }
.au-seam-more { font-size: 10.5px; color: #6f8a83; margin-top: 2px; }
.au-seam-nm { font-size: 10.5px; color: #6f8a83; margin-bottom: 8px; }
.au-seam-nm span { margin-right: 10px; }

.au-seam-foot { display: flex; flex-wrap: wrap; gap: 6px 14px; border-top: 1px dashed rgba(159,199,255,0.15); padding-top: 8px; font-size: 10px; color: #6f8a83; }
.au-seam-foot b { color: #9fb8b2; }
.au-seam-at.stale { color: #ffcf6b; }
.au-seam-link { color: #9fc7ff; text-decoration: none; margin-left: auto; }
.au-seam-link:hover { text-decoration: underline; }
.au-seam-unpaired { font-size: 11px; color: #6f8a83; margin-top: 10px; }
.au-seam-unpaired span { margin-right: 10px; }

@keyframes seamPulse { 0%,100% { opacity: 1; } 50% { opacity: 0.45; } }
@media (prefers-reduced-motion: reduce) { .au-seam-agg.v-breach .au-seam-agg-dot { animation: none; } }
</style>
