<template>
  <section class="lfo" aria-label="Outflow walk and made-whole verdict">
    <div class="lfo-title">Where did it go · was it made whole</div>
    <div class="lfo-form">
      <select v-model="kind" class="lfo-in lfo-kind" aria-label="What the id is">
        <option value="transaction_id">transaction id</option>
        <option value="transfer_id">cross-frame transfer id</option>
        <option value="swap_id">swap id</option>
        <option value="route_id">route id</option>
      </select>
      <input v-model="id" class="lfo-in lfo-id" aria-label="The id the walk starts from" placeholder="the id the walk starts from" />
      <select v-model.number="hops" class="lfo-in lfo-hops" aria-label="How many payments deep to follow">
        <option v-for="n in 6" :key="n" :value="n">{{ n }} deep</option>
      </select>
      <input
        v-model="reason"
        class="lfo-in lfo-reason"
        aria-label="Why this is looked at; recorded before anything is read"
        placeholder="why this is looked at (recorded first, at least 8 characters)"
      />
      <button class="lfo-btn" data-testid="lfo-walk" :disabled="!ready || !!busy" @click="walk">
        {{ busy === 'walk' ? 'Walking…' : 'Walk' }}
      </button>
      <button class="lfo-btn" data-testid="lfo-verdict" :disabled="!ready || !!busy" @click="verdict">
        {{ busy === 'verdict' ? 'Asking…' : 'Made whole?' }}
      </button>
    </div>
    <div class="lfo-hint">
      Read-only for money. Each frame asked records the query with its reason before it reads anything. A crossing to a
      frame this console holds no session on is shown as not measured, and nothing is sent to that frame.
    </div>

    <div v-if="error" class="lfo-error" data-testid="lfo-error">{{ error }}</div>

    <div v-if="made" class="lfo-verdict" :class="`lfo-verdict--${(made.verdict || '').toLowerCase()}`" data-testid="lfo-made">
      <div class="lfo-verdict-head">
        <span class="lfo-verdict-word">{{ made.verdict }}</span>
        <span v-if="made.taken != null">taken {{ made.taken }}</span>
        <span v-if="made.returned != null">returned {{ made.returned }}</span>
        <span v-if="made.shortfall != null && made.shortfall !== '0'">short {{ made.shortfall }}</span>
        <span v-if="made.fees_on_the_legs">fees on the legs {{ made.fees_on_the_legs }}</span>
      </div>
      <ul v-if="made.missing && made.missing.length" class="lfo-list" aria-label="Not read">
        <li v-for="m in made.missing" :key="m">not read: {{ m }}</li>
      </ul>
      <ul v-if="madeNotMeasured.length" class="lfo-list" aria-label="Frames not asked">
        <li v-for="m in madeNotMeasured" :key="m">not measured: {{ m }}</li>
      </ul>
      <ul v-if="made.notes && made.notes.length" class="lfo-list lfo-list--muted" aria-label="Notes">
        <li v-for="m in made.notes" :key="m">{{ m }}</li>
      </ul>
    </div>

    <div v-for="lane in lanes" :key="lane.id" class="lfo-lane" :class="{ 'lfo-lane--border': !!lane.from }"
         :data-testid="`lfo-lane-${lane.id}`" :aria-label="`Lane ${lane.label}`">
      <div class="lfo-lane-head">
        <span v-if="lane.from" class="lfo-border" title="The walk crossed to another frame here">border</span>
        <span class="lfo-lane-frame">{{ lane.label }}</span>
        <span v-if="lane.from" class="lfo-lane-from">continues {{ lane.from.path }} {{ lane.from.id }} from {{ lane.from.lane }}</span>
        <span class="lfo-spacer"></span>
        <template v-if="lane.walk && lane.walk.totals">
          <span class="lfo-tot">followed {{ lane.walk.totals.seed ?? '—' }}</span>
          <span class="lfo-tot">held {{ lane.walk.totals.held ?? '—' }}</span>
          <span class="lfo-tot">left the walk {{ lane.walk.totals.left_the_walk ?? '—' }}</span>
        </template>
      </div>
      <div v-if="lane.note" class="lfo-note" :class="{ 'lfo-note--bad': lane.state === 'failed' }" data-testid="lfo-note">{{ lane.note }}</div>
      <div v-if="lane.walk && lane.walk.error" class="lfo-note lfo-note--bad">{{ lane.walk.error }}</div>
      <div v-if="lane.walk && lane.walk.seam && !lane.walk.nodes.length" class="lfo-note">
        seam <span class="lfo-seam" :class="`lfo-seam--${seamTone(lane.walk.seam.class)}`">{{ lane.walk.seam.class }}</span>
      </div>

      <div v-for="r in rowsOf(lane.walk, open)" :key="r.node.id" class="lfo-row" :style="{ paddingLeft: `${r.level * 16}px` }"
           :data-testid="`lfo-row-${lane.id}-${r.node.id}`">
        <button v-if="COLLAPSED_KINDS.has(r.node.kind)" class="lfo-fold" :aria-expanded="open.has(r.node.id)"
                :aria-label="`${open.has(r.node.id) ? 'Fold' : 'Show'} the legs of ${r.node.kind}`" @click="fold(r.node.id)">
          {{ open.has(r.node.id) ? '▾' : '▸' }}
        </button>
        <span class="lfo-kind" :class="`lfo-kind--${r.node.kind}`">{{ r.node.kind }}</span>
        <span class="lfo-did" :title="r.node.did || ''">{{ short(r.node.did) }}</span>
        <span class="lfo-amt" title="carried of the first transaction (proportional share)">{{ r.node.taint.b }}</span>
        <span class="lfo-amt lfo-amt--a" title="what a hold could still ask (lowest balance since it arrived)">hold {{ r.node.taint.a }}</span>
        <span v-if="r.node.held" class="lfo-held">still here {{ r.node.held.a }}</span>
        <span v-if="r.node.mixing" class="lfo-chip">mixed</span>
        <span v-if="r.node.seam" class="lfo-seam" :class="`lfo-seam--${seamTone(r.node.seam.class)}`"
              :title="r.node.peer_asserted ? r.node.peer_asserted.join('; ') : ''">seam {{ r.node.seam.class }}</span>
        <span v-if="r.node.stub" class="lfo-chip lfo-chip--stub">{{ stubTarget(lane, r.node) }}</span>
        <span v-if="r.hidden" class="lfo-hidden">{{ r.hidden }} legs folded</span>
        <span v-for="l in r.node.labels" :key="l" class="lfo-label">{{ l }}</span>
      </div>

      <div v-if="lane.walk && lane.walk.hold_suggestions && lane.walk.hold_suggestions.length" class="lfo-holds">
        <span class="lfo-holds-k">a hold could ask</span>
        <span v-for="h in lane.walk.hold_suggestions" :key="h.did" class="lfo-hold">{{ short(h.did) }} {{ h.amount }}</span>
      </div>
      <div v-if="lane.walk && lane.walk.caps && lane.walk.caps.length" class="lfo-caps">
        caps hit: {{ lane.walk.caps.join(' · ') }}
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAdminFrames } from '@/composables/useAdminFrames'
import {
  COLLAPSED_KINDS, messageOf, rowsOf, seamTone, verdictAcross, verdictFrames, walkAcross,
  type Lane, type OutflowNode, type WalkIO,
} from './outflow'

const props = defineProps<{ anchor?: string }>()
const frames = useAdminFrames()

const kind = ref('transaction_id')
const id = ref(props.anchor || '')
const hops = ref(4)
const reason = ref('')
const busy = ref<'' | 'walk' | 'verdict'>('')
const error = ref('')
const lanes = ref<Lane[]>([])
const made = ref<any>(null)
const madeNotMeasured = ref<string[]>([])
const open = ref<Set<string>>(new Set())

watch(() => props.anchor, (a) => { if (!id.value.trim() && a) id.value = a })

const ready = computed(() => reason.value.trim().length >= 8 && !!id.value.trim())

const io: WalkIO = {
  post: (key, path, body) => frames.framePost(key, path, body),
  frameFor: (name) => frames.frameFor?.(name) ?? null,
}

async function walk() {
  busy.value = 'walk'
  error.value = ''
  open.value = new Set()
  try {
    lanes.value = await walkAcross(io, { reason: reason.value.trim(), anchor: id.value.trim(), kind: kind.value, hops: hops.value })
  } catch (e) {
    lanes.value = []
    error.value = messageOf(e)
  } finally {
    busy.value = ''
  }
}

async function verdict() {
  busy.value = 'verdict'
  error.value = ''
  try {
    const named = verdictFrames(io, lanes.value, frames.sessionFrames?.() ?? [])
    const r = await verdictAcross(io, { reason: reason.value.trim(), anchor: id.value.trim(), kind: kind.value }, named)
    made.value = r.verdict
    madeNotMeasured.value = r.notMeasured
  } catch (e) {
    made.value = null
    error.value = messageOf(e)
  } finally {
    busy.value = ''
  }
}

function fold(nodeId: string) {
  const next = new Set(open.value)
  next.has(nodeId) ? next.delete(nodeId) : next.add(nodeId)
  open.value = next
}

/** A stub says where its lane is, or why there is none. */
function stubTarget(lane: Lane, n: OutflowNode): string {
  const next = lanes.value.find((l) => l.from && l.from.lane === lane.id && l.from.node === n.id)
  const to = n.stub?.to_frame || 'another frame'
  if (!next) return `crosses to ${to}`
  return next.state === 'walked' ? `crosses to ${next.label} → ${next.id}` : `crosses to ${next.label}: not measured`
}

function short(s?: string | null): string {
  if (!s) return '—'
  return s.length <= 34 ? s : `${s.slice(0, 24)}…${s.slice(-6)}`
}

</script>

<style scoped>
.lfo {
  --cyan: var(--nc-primary, #00d2d2); --cyan-rgb: var(--nc-primary-rgb, 0, 210, 210);
  --border: rgba(var(--cyan-rgb), 0.18); --mono: 'IBM Plex Mono', 'Fira Code', monospace; --muted: #6b7785;
  margin-top: 22px; padding-top: 14px; border-top: 1px solid var(--border); color: #e8eaed;
}
.lfo-title { font-size: 12px; font-weight: 800; letter-spacing: 0.06em; text-transform: uppercase; color: #c8d8e8; margin-bottom: 8px; }
.lfo-form { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.lfo-in {
  background: rgba(0,0,0,0.35); color: #e8eaed; border: 1px solid var(--border); border-radius: 4px;
  padding: 7px 10px; font-size: 12px; font-family: var(--mono);
}
.lfo-in:focus { outline: none; border-color: rgba(var(--cyan-rgb), 0.5); }
.lfo-id { flex: 1; min-width: 260px; }
.lfo-reason { flex: 1; min-width: 260px; }
.lfo-btn {
  background: rgba(var(--cyan-rgb), 0.12); color: var(--cyan); border: 1px solid rgba(var(--cyan-rgb), 0.35);
  border-radius: 4px; padding: 7px 14px; font-size: 12px; font-weight: 600; cursor: pointer;
}
.lfo-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.lfo-hint { font-size: 11px; color: var(--muted); margin: 8px 2px 12px; line-height: 1.5; }
.lfo-error { padding: 8px 12px; border: 1px solid rgba(255,51,102,0.35); color: #ff6b8a; border-radius: 4px; font-size: 12px; margin-bottom: 10px; }
.lfo-verdict { border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px; margin-bottom: 12px; font-size: 12px; }
.lfo-verdict--made_whole { border-color: rgba(0,255,136,0.4); }
.lfo-verdict--not_made_whole { border-color: rgba(255,51,102,0.45); }
.lfo-verdict--undecidable { border-color: rgba(255,149,0,0.45); }
.lfo-verdict-head { display: flex; gap: 14px; flex-wrap: wrap; font-family: var(--mono); }
.lfo-verdict-word { font-weight: 800; }
.lfo-list { margin: 6px 0 0 16px; padding: 0; font-size: 11.5px; }
.lfo-list--muted { color: var(--muted); }
.lfo-lane { border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; margin-bottom: 10px; }
.lfo-lane--border { border-left: 3px dashed rgba(255,149,0,0.7); }
.lfo-lane-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 6px; font-size: 11.5px; }
.lfo-border { font-size: 9.5px; font-weight: 800; text-transform: uppercase; color: #ffb547; border: 1px dashed rgba(255,149,0,0.7); border-radius: 6px; padding: 1px 6px; }
.lfo-lane-frame { font-weight: 800; }
.lfo-lane-from { color: var(--muted); font-family: var(--mono); }
.lfo-spacer { flex: 1; }
.lfo-tot { font-family: var(--mono); color: #9ab0c4; }
.lfo-note { font-size: 11.5px; color: #ffb547; margin: 4px 0; }
.lfo-note--bad { color: #ff6b8a; }
.lfo-row { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; font-size: 11.5px; font-family: var(--mono); padding: 3px 0; border-bottom: 1px solid rgba(var(--cyan-rgb), 0.05); }
.lfo-fold { background: none; border: none; color: var(--cyan); cursor: pointer; padding: 0 2px; font-size: 11px; }
.lfo-kind { font-size: 9.5px; font-weight: 700; padding: 1px 6px; border-radius: 6px; background: rgba(255,255,255,0.05); color: #b0c0d0; }
.lfo-kind--stub, .lfo-kind--border { background: rgba(255,149,0,0.14); color: #ffb547; }
.lfo-kind--sink, .lfo-kind--reserve, .lfo-kind--escrow { background: rgba(154,214,255,0.12); color: #9ad6ff; }
.lfo-kind--returned { background: rgba(0,255,136,0.12); color: #00ff88; }
.lfo-kind--seam { background: rgba(255,51,102,0.16); color: #ff6b8a; }
.lfo-did { color: #9ab0c4; min-width: 200px; }
.lfo-amt { color: #e8eaed; }
.lfo-amt--a { color: #9ab0c4; }
.lfo-held { color: #ffb547; }
.lfo-chip { font-size: 9.5px; border: 1px solid var(--border); border-radius: 6px; padding: 0 6px; color: #b0c0d0; }
.lfo-chip--stub { border-color: rgba(255,149,0,0.5); color: #ffb547; }
.lfo-seam { font-size: 9.5px; font-weight: 700; border-radius: 6px; padding: 0 6px; }
.lfo-seam--ok { background: rgba(0,255,136,0.12); color: #00ff88; }
.lfo-seam--info { background: rgba(154,214,255,0.14); color: #9ad6ff; }
.lfo-seam--wait { background: rgba(255,149,0,0.14); color: #ffb547; }
.lfo-seam--none { background: rgba(255,255,255,0.05); color: #b0c0d0; }
.lfo-seam--bad { background: rgba(255,51,102,0.18); color: #ff6b8a; }
.lfo-hidden { color: var(--muted); font-size: 10.5px; }
.lfo-label { color: var(--muted); font-size: 10.5px; }
.lfo-holds { margin-top: 6px; display: flex; gap: 10px; flex-wrap: wrap; font-size: 11px; font-family: var(--mono); }
.lfo-holds-k { color: var(--muted); }
.lfo-hold { color: #ffb547; }
.lfo-caps { margin-top: 4px; font-size: 10.5px; color: var(--muted); }
</style>
