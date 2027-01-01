<!--
  V0692 92-SP4: the day, the first of the two wide views: a line in time for each session with you on top, the calls as
  arrows, a working stretch the taller the more it used; on a phone the last four hours first. Under it what each used.
  Every position is a percentage of the width, so nothing is stretched. The design: the picture's page 3.
-->
<template>
  <div class="sd" :class="{ 'sd--narrow': narrow }" data-testid="sd">
    <div v-if="narrow" class="sd-hours" role="group" :aria-label="t('ourstate.sessions.showAs', 'Show as')">
      <button type="button" :aria-pressed="hours === 4" data-testid="sd-4h" @click="hours = 4">{{ t('ourstate.sessions.hours4', '4 hours') }}</button>
      <button type="button" :aria-pressed="hours === 24" data-testid="sd-24h" @click="hours = 24">{{ t('ourstate.sessions.hours24', '24 hours') }}</button>
    </div>

    <div class="sd-box">
      <div class="sd-grid">
        <ul v-if="!narrow" class="sd-names" aria-hidden="true" :style="{ paddingTop: `${TOP}px` }">
          <li :style="{ height: `${LANE}px` }"><span>{{ youWord }}</span></li>
          <li v-for="l in lanes" :key="l.id" :style="{ height: `${LANE}px` }" :data-testid="`sd-name-${l.id}`">
            <span :title="l.title">{{ l.name }}</span><small :data-st="l.state">{{ l.under }}</small>
          </li>
        </ul>
        <svg class="sd-svg" width="100%" :height="height" role="img" :aria-label="t('ourstate.sessions.dayAria', 'The last 24 hours of your sessions')"
             data-testid="sd-chart">
          <defs>
            <marker v-for="k in ['you', 'session', 'other']" :id="`${uid}-${k}`" :key="k" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8"
                    markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L8 4L0 8Z" :class="`sd-head--${k}`" /></marker>
          </defs>
          <g class="sd-grid-lines">
            <g v-for="tick in ticks" :key="tick.at">
              <line :x1="`${tick.x}%`" :x2="`${tick.x}%`" :y1="TOP" :y2="height" />
              <text :x="`${tick.x}%`" :y="TOP - 6" text-anchor="middle">{{ tick.text }}</text>
            </g>
            <line class="sd-nowline" x1="100%" x2="100%" :y1="TOP" :y2="height" />
            <text class="sd-nowtext" x="100%" :y="TOP - 6" text-anchor="end">{{ nowText }}</text>
          </g>
          <line x1="0" x2="100%" :y1="base(0)" :y2="base(0)" class="sd-lane" />
          <text v-if="narrow" x="0" :y="base(0) - 24" class="sd-lname">{{ youWord }}</text>
          <g v-for="(l, i) in lanes" :key="l.id" :data-testid="`sd-lane-${l.id}`">
            <line x1="0" x2="100%" :y1="base(i + 1)" :y2="base(i + 1)" class="sd-lane" />
            <text v-if="narrow" x="0" :y="base(i + 1) - 26" class="sd-lname">{{ l.title }}</text>
            <rect v-for="(s, n) in l.segments" :key="n" :x="`${s.x}%`" :width="`${s.w}%`" :y="base(i + 1) - s.h" :height="s.h"
                  :class="`sd-seg--${s.kind}`" :data-kind="s.kind" />
          </g>
          <g v-for="(a, n) in arrows" :key="`${a.at}-${n}`" :class="`sd-call sd-call--${a.kind}`" :data-testid="`sd-call`" :data-kind="a.kind">
            <circle v-if="!a.stub" :cx="`${a.x}%`" :cy="a.y1" r="2.6" />
            <line :x1="`${a.x}%`" :x2="`${a.x}%`" :y1="a.y1" :y2="a.y2" :marker-end="`url(#${uid}-${a.kind})`" />
          </g>
        </svg>
      </div>
      <p class="sd-legend">
        <span><i class="works" />{{ t('ourstate.sessions.legWorks', 'works, the taller the more it used') }}</span>
        <span><i class="idle" />{{ t('ourstate.sessions.legIdle', 'idle') }}</span>
        <span><i class="waits" />{{ t('ourstate.sessions.stWaits', 'waits for you') }}</span>
        <span><i class="you" />{{ t('ourstate.sessions.legYou', 'your call') }}</span>
        <span><i class="session" />{{ t('ourstate.sessions.legSession', 'a session\u2019s call') }}</span>
        <span v-if="arrows.some((a) => a.kind === 'other')"><i class="other" />{{ t('ourstate.sessions.legOther', 'another call') }}</span>
      </p>
    </div>
    <!-- the arrows again in words, for who does not see them -->
    <ul class="sd-sr" data-testid="sd-calls-said"><li v-for="(line, n) in said" :key="n">{{ line }}</li></ul>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import type { SessionRole } from '@/services/api/agentSessions'
import { DAY_MS, HOUR_MS, YOU, levels, segments, type Call, type Measure } from '@/services/chat/sessionsDay'
import { atTime, callerName, stateText } from '@/services/chat/sessionsWords'
import type { SessionRow, SessionsView } from '@/services/chat/sessionsView'

const props = defineProps<{
  order: string[]
  view: SessionsView
  rows: Map<string, SessionRow>
  roles: Map<string, SessionRole>
  calls: Call[]
  names: Map<string, string>
  now: number
  /** where the lines end: now, or the last report when none has come since */
  end: number
  measure: Measure
  narrow: boolean
}>()
const { t, tp } = useI18n()
const words = { t, tp }
const uid = `sd-${Math.random().toString(36).slice(2, 8)}`

const TOP = 22
const LANE = 54
const hours = ref<4 | 24>(props.narrow ? 4 : 24)
const span = computed(() => (props.narrow ? hours.value * HOUR_MS : DAY_MS))
const from = computed(() => props.now - span.value)
const x = (at: number) => Math.round(((at - from.value) / span.value) * 10000) / 100
const base = (lane: number) => TOP + lane * LANE + 40

const youWord = computed(() => t('ourstate.sessions.laneYou', 'you'))
const height = computed(() => TOP + (props.order.length + 1) * LANE)
const nowText = computed(() => atTime(props.now, props.now))
const hourText = (at: number) => new Intl.DateTimeFormat(appLocale(), { hour: '2-digit', minute: '2-digit' }).format(new Date(at))

/** Round hours of the reader's clock, none so close to "now" that the two words run into each other. */
const ticks = computed(() => {
  const step = props.narrow ? (hours.value === 4 ? 1 : 6) : 2
  const out: Array<{ at: number; x: number; text: string }> = []
  const d = new Date(from.value)
  d.setMinutes(0, 0, 0)
  for (let at = d.getTime() + HOUR_MS; at < props.now; at += HOUR_MS) {
    // the last tick stays clear of the time of "now" at the right edge, which takes more of a phone
    if (new Date(at).getHours() % step || x(at) < 4 || x(at) > (props.narrow ? 72 : 92)) continue
    out.push({ at, x: x(at), text: hourText(at) })
  }
  return out
})

const lanes = computed(() => {
  const level = levels(props.roles, props.measure)
  return props.order.map((id) => {
    const row = props.rows.get(id)!
    return {
      id, title: row.title, state: row.state, name: row.agentName,
      // a second role stands beside the state: behind the name it was cut off
      under: (row.title !== row.agentName ? `${row.role} · ` : '') + stateText(row, props.view, props.now, words),
      segments: segments(id, props.roles.get(id)!, from.value, props.end, level).map((s) => ({
        kind: s.kind, x: x(s.from), w: Math.max(0.15, x(s.to) - x(s.from)),
        h: s.kind === 'works' ? Math.round(7 + 11 * s.level) : s.kind === 'waits' ? 16 : 6,
      })),
    }
  })
})

const laneOf = computed(() => new Map(props.order.map((id, i) => [id, i + 1])))
const inSpan = computed(() => props.calls.filter((c) => c.at >= from.value && laneOf.value.has(c.to)))
const arrows = computed(() => inSpan.value.map((c) => {
  const to = base(laneOf.value.get(c.to)!)
  const lane = c.from === YOU ? 0 : c.from ? laneOf.value.get(c.from) : undefined
  const kind = c.by === 'you' ? 'you' : c.by === 'session' ? 'session' : 'other'
  // a call whose caller has no line here comes as a short stroke from above
  return lane === undefined ? { at: c.at, x: x(c.at), y1: to - 30, y2: to - 2, kind, stub: true }
    : { at: c.at, x: x(c.at), y1: base(lane), y2: base(lane) < to ? to - 2 : to + 2, kind, stub: false }
}))
const said = computed(() => inSpan.value.map((c) => {
  const who = c.from && c.from !== YOU ? props.rows.get(c.from)?.title || ''
    : callerName(c.by === 'you' ? 'owner' : c.by === 'order' ? 'order' : 'did:', props.names, words)
  return tp('ourstate.sessions.callSaid', '{time}: {name}, called by {who}', { time: atTime(c.at, props.now), who, name: props.rows.get(c.to)?.title || '' })
}))
</script>

<style scoped>
.sd-box { padding: 14px 12px 10px; border: 1px solid var(--nc-border, #2a3140); border-radius: 10px; }
.sd--narrow .sd-box { padding: 0; border: 0; }
.sd-grid { display: flex; gap: 8px; }
.sd-names { width: 130px; flex: none; margin: 0; padding: 0; list-style: none; }
.sd-names li { display: flex; flex-direction: column; justify-content: flex-end; padding-bottom: 6px; box-sizing: border-box; min-width: 0; }
.sd-names span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: .86rem; }
.sd-names small { font-size: .72rem; color: #9aa3b0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sd-names small[data-st='works'] { color: var(--nc-primary, #00d2d2); }
.sd-names small[data-st='waits'] { color: var(--nc-warn, #ff9500); }
.sd-svg { flex: 1; min-width: 0; overflow: visible; }
.sd-grid-lines line { stroke: rgba(148, 163, 184, .13); stroke-width: 1; }
.sd-grid-lines text { fill: #9aa3b0; font-size: 11px; }
.sd-grid-lines .sd-nowline { stroke: rgba(0, 210, 210, .7); }
.sd-grid-lines .sd-nowtext { fill: var(--nc-primary, #00d2d2); }
.sd-lane { stroke: rgba(148, 163, 184, .18); stroke-width: 1; }
.sd-lname { fill: #c9d1dc; font-size: 11.5px; }
.sd-seg--works { fill: var(--nc-primary, #00d2d2); opacity: .7; }
.sd-seg--idle { fill: none; stroke: #7d8797; stroke-width: 1; }
.sd-seg--waits { fill: var(--nc-warn, #ff9500); }
.sd-call line { stroke: #c4a7ff; stroke-width: 1.3; }
.sd-call circle { fill: #c4a7ff; }
.sd-call--you line { stroke: #e8ecf2; }
.sd-call--you circle { fill: #e8ecf2; }
.sd-call--other line { stroke: #7d8797; stroke-dasharray: 3 3; }
.sd-head--you { fill: #e8ecf2; }
.sd-head--session { fill: #c4a7ff; }
.sd-head--other { fill: #7d8797; }
.sd-legend { display: flex; flex-wrap: wrap; gap: 6px 16px; margin: 10px 0 0; font-size: .74rem; color: #a9b3c1; }
.sd-legend i { display: inline-block; width: 9px; height: 9px; margin-right: 6px; border-radius: 2px; }
.sd-legend i.works { background: var(--nc-primary, #00d2d2); }
.sd-legend i.idle { border: 1px solid #7d8797; box-sizing: border-box; }
.sd-legend i.waits { background: var(--nc-warn, #ff9500); }
.sd-legend i.you, .sd-legend i.session, .sd-legend i.other { width: 11px; height: 2px; vertical-align: middle; background: #e8ecf2; }
.sd-legend i.session { background: #c4a7ff; }
.sd-legend i.other { background: #7d8797; }
.sd-hours { display: flex; margin-bottom: 10px; border: 1px solid var(--nc-border, #2a3140); border-radius: 7px; overflow: hidden; }
.sd-hours button { flex: 1; min-height: 44px; border: 0; background: none; color: #a9b3c1; font: inherit; cursor: pointer; }
.sd-hours button[aria-pressed='true'] { background: rgba(0, 210, 210, .14); color: var(--nc-primary, #00d2d2); }
.sd-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); margin: 0; padding: 0; white-space: nowrap; }
</style>
