<!--
  V0692 92-SP4: the graph, the second wide view: who called whom, how often, and what is going on now. Each session keeps its
  place on a ring; the plan stands in the middle and your own lines start there. Every circle is a button that opens the
  session's card. The strip below plays the day again. Lines and places are those of services/chat/sessionsDay.ts.
  The design: the picture's page 4.
-->
<template>
  <div class="sg" :class="{ 'sg--narrow': narrow }" data-testid="sg">
    <div class="sg-main">
      <div class="sg-ring" data-testid="sg-ring">
        <svg class="sg-lines" :viewBox="`${MIN} ${MIN} ${SIZE} ${SIZE}`" aria-hidden="true" focusable="false">
          <defs>
            <marker v-for="k in ['you', 'bright', 'dim']" :id="`${uid}-${k}`" :key="k" viewBox="0 0 8 8" refX="6.5" refY="4" markerWidth="0.075"
                    markerHeight="0.075" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L8 4L0 8Z" :class="`sg-head--${k}`" /></marker>
            <mask :id="`${uid}-names`" maskUnits="userSpaceOnUse" :x="MIN" :y="MIN" :width="SIZE" :height="SIZE" data-testid="sg-names">
              <rect :x="MIN" :y="MIN" :width="SIZE" :height="SIZE" fill="#fff" />
              <rect v-for="[id, b] in nameBox" :key="id" :x="b.x0" :y="b.y0" :width="b.x1 - b.x0" :height="b.y1 - b.y0" fill="#000" />
            </mask>
          </defs>
          <g :mask="`url(#${uid}-names)`">
          <path v-for="l in lines" :key="l.key" :d="l.d" class="sg-line" :class="`sg-line--${l.kind}`" :style="{ strokeWidth: `${l.width}px` }"
                :marker-end="`url(#${uid}-${l.kind})`" :data-testid="`sg-line`" :data-kind="l.kind" :data-count="l.count" />
          <path v-for="p in pulses" :key="p.key" :d="p.d" class="sg-pulse" pathLength="100" data-testid="sg-pulse" />
          </g>
          <circle class="sg-plan-track" r="0.27" />
          <circle v-if="plan" class="sg-plan" r="0.27" pathLength="100" :stroke-dasharray="`${Math.min(100, plan.percent)} 100`" transform="rotate(-90)" />
          <line v-if="plan && plan.stop !== null" class="sg-plan-mark" y1="-0.31" y2="-0.23" :transform="`rotate(${plan.stop * 3.6})`" />
        </svg>

        <div class="sg-centre" data-testid="sg-centre">
          <b v-if="plan">{{ Math.round(plan.percent) }} %</b>
          <span>{{ plan ? (plan.window === 'five_hours' ? t('ourstate.sessions.ringFive', '5 h') : t('ourstate.sessions.ringWeek', 'week'))
            : t('ourstate.sessions.laneYou', 'you') }}</span>
        </div>

        <template v-for="n in nodes" :key="n.id">
          <button type="button" class="sg-node" :class="[`sg-node--${n.state}`, { 'sg-node--hand': n.hand }]" :style="n.box" :data-state="n.state"
                  :data-testid="`sg-node-${n.id}`" :aria-label="n.aria" :aria-pressed="selectedId === n.id" @click="selected = n.id">
            <svg viewBox="0 0 40 40" aria-hidden="true" focusable="false">
              <circle class="sg-face" cx="20" cy="20" r="18" />
              <circle v-if="n.memory !== null" class="sg-mem" cx="20" cy="20" r="18" pathLength="100" :stroke-dasharray="`${n.memory} 100`"
                      transform="rotate(-90 20 20)" />
              <line v-if="n.mark !== null" class="sg-mark" x1="20" y1="0" x2="20" y2="5" :transform="`rotate(${n.mark * 3.6} 20 20)`" />
            </svg>
            <span class="sg-letter" aria-hidden="true">{{ n.letter }}</span>
            <span v-if="n.helpers" class="sg-help" aria-hidden="true"><i v-for="h in Math.min(3, n.helpers)" :key="h" /></span>
            <span v-if="n.state === 'waits'" class="sg-waits" aria-hidden="true"><SessionMark state="waits" :size="16" /></span>
          </button>
          <span class="sg-name" :class="{ 'sg-name--above': n.above }" :style="n.label" aria-hidden="true">
            <b v-for="(part, i) in n.lines" :key="i">{{ part }}</b><small :data-st="n.state">{{ n.under }}</small></span>
        </template>

        <span v-for="b in badges" :key="b.key" class="sg-badge" :style="b.at" :data-testid="`sg-badge`" aria-hidden="true">{{ b.count }}</span>
      </div>

      <p v-if="left" class="sg-left" data-testid="sg-left">{{ tp('ourstate.sessions.closedLeft', '{n} closed are not in the ring', { n: left }) }}</p>

      <div class="sg-scrub">
        <label :for="`${uid}-day`">{{ t('ourstate.sessions.replay', 'Drag to see the day again') }}</label>
        <div class="sg-track">
          <i v-for="(c, i) in calls" :key="i" class="sg-tick" :class="{ you: c.by === 'you' }" :style="{ left: `${pos(c.at)}%` }" aria-hidden="true" />
          <input :id="`${uid}-day`" type="range" data-testid="sg-scrub" :min="now - DAY_MS" :max="now" step="60000" :value="shownAt ?? now"
                 :aria-valuetext="shownAt === null ? nowWord : atTime(shownAt, now)" @input="drag" />
        </div>
        <div class="sg-hours" aria-hidden="true">
          <span v-for="h in hourMarks" :key="h.at" :style="{ left: `${h.x}%` }">{{ h.text }}</span>
          <span class="sg-hours-now">{{ nowWord }}</span>
        </div>
      </div>
    </div>

    <aside v-if="sel" class="sg-card" data-testid="sg-card" :data-row="sel.id">
      <div v-if="shownAt !== null" class="sg-then" data-testid="sg-then" role="status">
        <b>{{ sel.title }}</b>
        <span>{{ tp('ourstate.sessions.wasAt', '{state} at {time}', { state: selThen, time: atTime(shownAt, now) }) }}</span>
        <button type="button" data-testid="sg-now" @click="shownAt = null">{{ t('ourstate.sessions.backToNow', 'Back to now') }}</button>
      </div>
      <ChatSessions v-else :view="view" :names="names" :now="now" :busy="busy" :notice="notice" :notice-bad="noticeBad" :only="sel.id" bare
                    @act="(row, action) => emit('act', row, action)" />
      <p v-if="sel.mark && !sel.hand && sel.memory !== null" class="sg-note">
        {{ t('ourstate.sessions.memNote', 'At the mark the session writes down where it stands and starts fresh.') }}</p>

      <section v-if="used && used.total" data-testid="sg-used">
        <h3>{{ rows.size > 1
          ? tp('ourstate.sessions.usedShare', 'Used in 24 hours · {p} % of all {n}', { p: Math.round(used.share * 100), n: rows.size })
          : t('ourstate.sessions.used', 'Used in 24 hours') }}</h3>
        <span class="sg-bar" aria-hidden="true"><i v-for="(v, i) in used.parts" :key="i" :class="`p${i}`" :style="{ width: `${(100 * v) / used.total}%` }" /></span>
        <p class="sg-leg"><span v-for="(p, i) in partNames" :key="p"><i :class="`p${i}`" aria-hidden="true" />{{ p }} {{ Math.round((100 * used.parts[i]) / used.total) }} %</span></p>
        <p v-if="used.helpersShare" class="sg-note">{{ tp('ourstate.sessions.helpersIts', '{p} % of it by its helpers.', { p: Math.round(used.helpersShare * 100) }) }}</p>
      </section>

      <section class="sg-calls" data-testid="sg-calls">
        <h3>{{ t('ourstate.sessions.calls', 'Calls') }}</h3>
        <ul v-if="callLines.length">
          <li v-for="(line, i) in callLines" :key="i"><span>{{ line.who }}</span><span>{{ line.times }}</span></li>
        </ul>
        <p v-else class="sg-note">{{ t('ourstate.sessions.noCalls', 'No calls in 24 hours.') }}</p>
      </section>
    </aside>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import ChatSessions from '@/components/ourstate/ChatSessions.vue'
import SessionMark from '@/components/ourstate/SessionMark.vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import type { SessionRole } from '@/services/api/agentSessions'
import {
  CLOSED_LEAVE_OVER, DAY_MS, HOUR_MS, YOU, badgePlaces, callsFor, clearOfNames, curveOf, edgesOf, nameAbove, nameBoxes, nameLines, nodeRadius, pathOf, ringPlaces, stateAt,
  type Call, type Usage,
} from '@/services/chat/sessionsDay'
import { atTime, markWord, stateText } from '@/services/chat/sessionsWords'
import type { Action, SessionRow, SessionsView } from '@/services/chat/sessionsView'

const props = withDefaults(defineProps<{
  order: string[]
  view: SessionsView
  rows: Map<string, SessionRow>
  roles: Map<string, SessionRole>
  calls: Call[]
  /** the table's own rows, so the card names the same figures */
  usageRows: Usage[]
  names: Map<string, string>
  now: number
  narrow: boolean
  busy?: string | null
  notice?: string
  noticeBad?: boolean
}>(), { busy: null, notice: '', noticeBad: false })
const emit = defineEmits<{ (e: 'act', row: SessionRow, action: Action): void }>()
const { t, tp } = useI18n()
const words = { t, tp }
const uid = `sg-${Math.random().toString(36).slice(2, 8)}`

const SIZE = 2.9
const MIN = -SIZE / 2
const pc = (v: number) => `${(((v - MIN) / SIZE) * 100).toFixed(3)}%`

/** null: now. A moment of the day when the strip is dragged back. */
const shownAt = ref<number | null>(null)
const until = computed(() => shownAt.value ?? props.now)
function drag(event: Event) {
  const at = Number((event.target as HTMLInputElement).value)
  shownAt.value = at >= props.now - 60_000 ? null : at
}
const pos = (at: number) => Math.round(((at - (props.now - DAY_MS)) / DAY_MS) * 10000) / 100
const nowWord = computed(() => t('ourstate.sessions.now', 'now'))
const hourMarks = computed(() => {
  const out: Array<{ at: number; x: number; text: string }> = []
  const d = new Date(props.now - DAY_MS)
  d.setMinutes(0, 0, 0)
  for (let at = d.getTime() + HOUR_MS; at < props.now; at += HOUR_MS) {
    // the last tick stays clear of the word for "now" at the right edge, which takes more of a phone
    if (new Date(at).getHours() % 6 || pos(at) < 4 || pos(at) > (props.narrow ? 76 : 90)) continue
    out.push({ at, x: pos(at), text: new Intl.DateTimeFormat(appLocale(), { hour: '2-digit', minute: '2-digit' }).format(new Date(at)) })
  }
  return out
})

/* ── the ring ── */
const isClosed = (id: string) => props.rows.get(id)?.state === 'closed'
const ring = computed(() => (props.order.length > CLOSED_LEAVE_OVER ? props.order.filter((id) => !isClosed(id)) : props.order))
const left = computed(() => props.order.length - ring.value.length)
const places = computed(() => ringPlaces(ring.value))
const plan = computed(() => (props.view.keeper === 'live' && shownAt.value === null ? props.view.plan : null))

/** The state shown: the row's own now, the kept changes' for a moment of the day; 'old' where nothing is known. */
function shownState(id: string): string {
  if (shownAt.value === null) return props.rows.get(id)?.state ?? 'closed'
  return stateAt(props.roles.get(id)!, shownAt.value) ?? 'old'
}
function shownWord(id: string): string {
  const row = props.rows.get(id)!
  return shownAt.value === null ? stateText(row, props.view, props.now, words) : markWord(shownState(id) as SessionRow['state'], words)
}

const nodes = computed(() => {
  const r = nodeRadius(ring.value.length)
  return ring.value.map((id) => {
    const row = props.rows.get(id)!
    const p = places.value.get(id)!
    const state = shownState(id)
    const live = shownAt.value === null && state !== 'closed' && state !== 'held' && !row.hand
    const scale = Math.max((row.mark || 0) * 1.2, row.memory || 0, 1)
    const above = nameAbove(p)
    const word = shownWord(id)
    return {
      id, title: row.title, state, word, above, hand: row.hand,
      // the name alone above, a second role beside the state
      lines: nameLines(row.agentName, props.narrow ? 11 : 18),
      under: row.title !== row.agentName ? `${row.role} · ${word}` : word,
      aria: `${row.title}, ${word}`,
      letter: Array.from(row.agentName || row.title)[0]?.toLocaleUpperCase() || '?',
      helpers: shownAt.value === null && state === 'works' ? row.helpers : 0,
      memory: live && row.memory !== null ? Math.round((100 * row.memory) / scale) : null,
      mark: live && row.mark ? Math.round((100 * row.mark) / scale) : null,
      box: { left: pc(p.x - r), top: pc(p.y - r), width: `${((2 * r) / SIZE) * 100}%` },
      label: { left: pc(p.x), top: pc(above ? p.y - r - 0.02 : p.y + r + 0.02) },
    }
  })
})

/* ── the lines ── */
const edges = computed(() => edgesOf(props.calls, until.value))
const lines = computed(() => edges.value.map((e) => {
  const c = curveOf(e, ring.value, places.value)
  return c ? { key: `${e.from}>${e.to}`, d: pathOf(clearOfNames(c, nameBox.value.get(e.from), nameBox.value.get(e.to))), count: e.count, width: 1.1 + 0.55 * Math.min(e.count - 1, 5),
    kind: e.from === YOU ? 'you' : e.bright ? 'bright' : 'dim' } : null
}).filter((l): l is NonNullable<typeof l> => !!l))
/** About how wide a name and its state stand, in the ring's units: by their letters, a letter larger on a phone. */
const nameWidths = computed(() => new Map(nodes.value.map((n) => [n.id,
  Math.max(n.under.length, ...n.lines.map((l) => l.length)) * (props.narrow ? 0.05 : 0.04) + 0.04])))
const nameHeights = computed(() => new Map(nodes.value.map((n) => [n.id, (props.narrow ? 0.23 : 0.17) + (n.lines.length - 1) * (props.narrow ? 0.09 : 0.06)])))
/** Where each name stands: no line of its own session begins or ends in it, others pass behind, no number is put on it. */
const nameBox = computed(() => {
  const all = nameBoxes(ring.value, places.value, (id) => nameWidths.value.get(id) || 0, (id) => nameHeights.value.get(id) || 0)
  return new Map(ring.value.map((id, i) => [id, all[i]]))
})
const badges = computed(() => [...badgePlaces(edges.value, ring.value, places.value, [...nameBox.value.values()])]
  .map(([e, p]) => ({ key: `${e.from}>${e.to}`, count: e.count, at: { left: pc(p.x), top: pc(p.y) } })))

/* ── a call that comes in runs along its line once; with reduced motion the style hides it ── */
const pulses = ref<Array<{ key: string; d: string }>>([])
const timers = new Set<ReturnType<typeof setTimeout>>()
let seen = Math.max(0, ...props.calls.map((c) => c.at))
watch(() => props.calls, (calls) => {
  const fresh = calls.filter((c) => c.at > seen && c.from)
  seen = Math.max(seen, ...calls.map((c) => c.at))
  for (const c of fresh) {
    const curve = curveOf({ from: c.from!, to: c.to }, ring.value, places.value)
    if (!curve) continue
    const key = `${c.at}>${c.from}>${c.to}`
    pulses.value = [...pulses.value, { key, d: pathOf(clearOfNames(curve, nameBox.value.get(c.from!), nameBox.value.get(c.to))) }]
    const timer = setTimeout(() => {
      pulses.value = pulses.value.filter((p) => p.key !== key)
      timers.delete(timer)
    }, 3000)
    timers.add(timer)
  }
})
onBeforeUnmount(() => { for (const timer of timers) clearTimeout(timer) })

/* ── the card ── */
const selected = ref('')
const selectedId = computed(() => (ring.value.includes(selected.value) ? selected.value
  : ring.value.find((id) => props.rows.get(id)?.state === 'waits') ?? ring.value.find((id) => !isClosed(id)) ?? ring.value[0] ?? ''))
const sel = computed(() => props.rows.get(selectedId.value) ?? null)
const selThen = computed(() => (sel.value ? shownWord(sel.value.id) : ''))
const used = computed(() => props.usageRows.find((u) => u.id === selectedId.value) ?? null)
const partNames = computed(() => [t('ourstate.sessions.partNew', 'new'), t('ourstate.sessions.partWritten', 'written'),
  t('ourstate.sessions.partRead', 'read again'), t('ourstate.sessions.partAnswers', 'answers')])

/** "Harbor and Linnet" in the reader's language. The type library here predates Intl.ListFormat. */
type ListMaker = new (locale: string, options: object) => { format(items: string[]): string }
const list = (items: string[]) => {
  const Format = (Intl as unknown as { ListFormat?: ListMaker }).ListFormat
  return Format ? new Format(appLocale(), { style: 'long', type: 'conjunction' }).format(items) : items.join(', ')
}
const titles = (ids: string[]) => ids.map((id) => props.rows.get(id)?.title || id)
const times = (n: number, each = false) => {
  if (n === 1) return each ? t('ourstate.sessions.onceEach', 'once each') : t('ourstate.sessions.once', 'once')
  return each ? tp('ourstate.sessions.timesEach', '{n} times each', { n }) : tp('ourstate.sessions.times', '{n} times', { n })
}
const callLines = computed(() => {
  if (!sel.value) return []
  const of = callsFor(sel.value.id, props.calls.filter((c) => c.at <= until.value))
  const calledBy = (who: string) => tp('ourstate.sessions.calledBy', 'called by {name}', { name: who })
  const out: Array<{ who: string; times: string }> = []
  if (of.byYou) out.push({ who: t('ourstate.sessions.byYouCall', 'called by you'), times: times(of.byYou) })
  if (of.byOrder) out.push({ who: t('ourstate.sessions.byOrderCall', 'called for an order'), times: times(of.byOrder) })
  if (of.bySessions.n) {
    const who = titles(of.bySessions.ids)
    if (of.bySessions.unknown) who.push(t('ourstate.sessions.byOther', 'somebody else'))
    out.push({ who: calledBy(list(who)), times: times(of.bySessions.n) })
  }
  if (of.byOther) out.push({ who: calledBy(t('ourstate.sessions.byOther', 'somebody else')), times: times(of.byOther) })
  for (const group of of.called) {
    out.push({ who: tp('ourstate.sessions.calledThem', 'called {names}', { names: list(titles(group.ids)) }), times: times(group.n, group.ids.length > 1) })
  }
  return out
})
</script>

<style scoped>
.sg { display: flex; align-items: flex-start; gap: 24px; }
.sg--narrow { flex-direction: column; align-items: stretch; gap: 14px; }
.sg-main { flex: 1; min-width: 0; }
.sg-ring { position: relative; width: 100%; max-width: 660px; aspect-ratio: 1; margin: 0 auto; }
.sg-lines { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
.sg-line { fill: none; vector-effect: non-scaling-stroke; }
.sg-line--you { stroke: #c9d1dc; }
.sg-line--bright { stroke: var(--nc-primary, #00d2d2); }
.sg-line--dim { stroke: #46606d; }
.sg-head--you { fill: #c9d1dc; }
.sg-head--bright { fill: var(--nc-primary, #00d2d2); }
.sg-head--dim { fill: #46606d; }
.sg-pulse { fill: none; stroke: #fff; stroke-width: 4px; stroke-linecap: round; vector-effect: non-scaling-stroke; stroke-dasharray: 3 200; animation: sg-run 1.4s linear 2 both; }
@keyframes sg-run { from { stroke-dashoffset: 3; } to { stroke-dashoffset: -100; } }
@media (prefers-reduced-motion: reduce) { .sg-pulse { display: none; animation: none; } }
.sg-plan-track { fill: #121722; stroke: #222a38; stroke-width: .03; }
.sg-plan { fill: none; stroke: var(--nc-primary, #00d2d2); stroke-width: .03; }
.sg-plan-mark { stroke: var(--nc-warn, #ff9500); stroke-width: .014; }
.sg-centre { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); display: grid; justify-items: center; pointer-events: none; }
.sg-centre b { font-size: 1.25rem; font-weight: 600; }
.sg-centre span { font-size: .76rem; color: #9aa3b0; }
.sg-node { position: absolute; aspect-ratio: 1; padding: 0; border: 1px solid transparent; border-radius: 50%; background: none; color: inherit; font: inherit; cursor: pointer; }
.sg-node--hand { border-color: #556074; border-radius: 16%; }
.sg-node[aria-pressed='true'] { box-shadow: 0 0 0 2px rgba(232, 236, 242, .55); }
.sg-node:focus-visible { outline: 2px solid var(--nc-primary, #00d2d2); outline-offset: 2px; }
.sg-node svg { display: block; width: 100%; height: 100%; overflow: visible; }
.sg-face { fill: #121722; stroke: #2a3242; stroke-width: 3; }
.sg-mem { fill: none; stroke: #8b96a8; stroke-width: 3; }
.sg-mark { stroke: var(--nc-warn, #ff9500); stroke-width: 1.4; }
.sg-node--works .sg-mem, .sg-node--closing .sg-mem { stroke: var(--nc-primary, #00d2d2); }
.sg-node--works .sg-face, .sg-node--closing .sg-face { stroke: #1d4a52; }
.sg-node--waits .sg-face { stroke: var(--nc-warn, #ff9500); }
.sg-node--waits .sg-mem { stroke: var(--nc-warn, #ff9500); }
.sg-node--opening .sg-face, .sg-node--held .sg-face { stroke: #c4a7ff; stroke-dasharray: 9 4; }
.sg-node--closed, .sg-node--old { opacity: .6; }
.sg-node--closed .sg-face { stroke-dasharray: 2 3; }
.sg-letter { position: absolute; inset: 0; display: grid; place-items: center; font-size: 1.3rem; }
.sg--narrow .sg-letter { font-size: .95rem; }
.sg-help { position: absolute; inset: -12%; border: 1px dashed rgba(0, 210, 210, .55); border-radius: 50%; pointer-events: none; }
.sg-help i { position: absolute; width: 8px; height: 8px; margin: -4px; border-radius: 50%; background: #c4a7ff; left: 92%; top: 23%; }
.sg-help i:nth-child(2) { left: 100%; top: 50%; }
.sg-help i:nth-child(3) { left: 92%; top: 77%; }
.sg-waits { position: absolute; top: -4%; right: -4%; pointer-events: none; }
.sg-name { position: absolute; transform: translateX(-50%); display: grid; justify-items: center; white-space: nowrap; pointer-events: none;
  text-shadow: 0 0 4px var(--nc-bg, #0a0d14), 0 0 4px var(--nc-bg, #0a0d14); line-height: 1.25; }
.sg-name--above { transform: translate(-50%, -100%); }
.sg-name b { max-width: 18ch; overflow: hidden; text-overflow: ellipsis; font-size: .85rem; }
.sg-name small { font-size: .75rem; color: #9aa3b0; }
.sg-name small[data-st='works'] { color: var(--nc-primary, #00d2d2); }
.sg-name small[data-st='waits'] { color: var(--nc-warn, #ff9500); }
.sg--narrow .sg-name b { font-size: .7rem; max-width: 11ch; }
.sg--narrow .sg-name small { font-size: .62rem; }
.sg-badge { position: absolute; transform: translate(-50%, -50%); min-width: 1.35em; padding: 0 3px; border-radius: 99px; background: var(--nc-bg, #0a0d14); font-size: .74rem; line-height: 1.35em; text-align: center; color: #c9d1dc; pointer-events: none; }
.sg-left { margin: 6px 0 0; text-align: center; font-size: .76rem; color: #9aa3b0; }
.sg-scrub { margin-top: 18px; }
.sg-scrub label { display: block; font-size: .72rem; letter-spacing: .12em; text-transform: uppercase; color: #9aa3b0; }
.sg-track { position: relative; height: 45px; border-bottom: 1px solid #2a3242; }
.sg-tick { position: absolute; bottom: 0; z-index: 1; width: 2px; height: 16px; margin-left: -1px; background: #5b7b8a; pointer-events: none; }
.sg-tick.you { height: 24px; background: #e8ecf2; }
.sg-track input { position: absolute; inset: 0; width: 100%; height: 100%; min-height: 0; margin: 0; padding: 0; border: 0; box-shadow: none; appearance: none; background: transparent; cursor: ew-resize; }
.sg-track input::-webkit-slider-thumb { appearance: none; width: 4px; height: 36px; border: 0; border-radius: 2px; background: var(--nc-primary, #00d2d2); }
.sg-track input::-moz-range-thumb { width: 4px; height: 36px; border: 0; border-radius: 2px; background: var(--nc-primary, #00d2d2); }
.sg-track input::-moz-range-track { background: none; }
.sg-hours { position: relative; height: 1.4em; font-size: .72rem; color: #9aa3b0; }
.sg-hours span { position: absolute; transform: translateX(-50%); }
.sg-hours .sg-hours-now { right: 0; transform: none; color: var(--nc-primary, #00d2d2); }
.sg-card { width: 344px; flex: none; }
.sg--narrow .sg-card { width: auto; }
.sg-card :deep(.cs-list) { padding: 10px; border: 1px solid var(--nc-border, #2a3140); border-radius: 10px; background: #121722; }
.sg-then { display: grid; gap: 4px; justify-items: start; padding: 10px; border: 1px solid var(--nc-border, #2a3140); border-radius: 10px; background: #121722; font-size: .84rem; }
.sg-then button { min-height: 36px; padding: 0 12px; border: 1px solid var(--nc-border, #2a3140); border-radius: 99px; background: none; color: inherit; font: inherit; cursor: pointer; }
.sg--narrow .sg-then button { min-height: 44px; }
.sg-card h3 { margin: 16px 0 6px; font-size: .72rem; font-weight: 400; letter-spacing: .12em; text-transform: uppercase; color: #9aa3b0; }
.sg-note { margin: 6px 0 0; font-size: .78rem; color: #a9b3c1; }
.sg-bar { display: flex; height: 8px; border-radius: 4px; overflow: hidden; background: rgba(148, 163, 184, .14); }
.sg-bar i { height: 100%; }
.sg-leg { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 8px 0 0; font-size: .74rem; color: #a9b3c1; }
.sg-leg i { display: inline-block; width: 9px; height: 9px; margin-right: 5px; border-radius: 2px; }
.p0 { background: #e8ecf2; }
.p1 { background: #c4a7ff; }
.p2 { background: #2f5f6c; }
.p3 { background: var(--nc-primary, #00d2d2); }
.sg-calls ul { margin: 0; padding: 0; list-style: none; }
.sg-calls li { display: flex; justify-content: space-between; gap: 12px; padding: 7px 0; border-top: 1px solid var(--nc-border, #222938); font-size: .8rem; }
.sg-calls li span:last-child { flex: none; color: #a9b3c1; }
</style>
