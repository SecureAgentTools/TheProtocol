<template>
  <div ref="rootEl" class="arch" :class="{ 'arch--static': isStatic, 'arch--story': isStory, 'arch--complete': isStory && complete }">
    <svg class="arch-svg" viewBox="0 0 1000 760" role="img" :aria-label="ariaTitle">
      <title>{{ ariaTitle }}</title>
      <defs>
        <marker id="arch-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M0 0L10 5L0 10z" class="arch-arrowhead" />
        </marker>
        <template v-if="isStory">
          <marker :id="`${uid}-arrow-lit`" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
            <path d="M0 0L10 5L0 10z" class="arch-arrowhead-lit" />
          </marker>
          <!-- a lit line is drawn on from its start: the mask reveals it, dashes and all (the mask covers its own line only) -->
          <mask v-for="e in geoEdges" :id="`${uid}-m-${e.id}`" :key="`m-${e.id}`" maskUnits="userSpaceOnUse" :x="e.box.x" :y="e.box.y" :width="e.box.w" :height="e.box.h">
            <path class="arch-reveal" :d="e.d" pathLength="100" :ref="(el) => setRevealRef(e.id, el as SVGPathElement | null)" />
          </mask>
        </template>
      </defs>

      <!-- Trust zones -->
      <g v-for="z in arch.zones" :key="z.id" class="arch-zone" :class="[`arch-zone--${z.kind}`, { 'is-lit': isStory && litZones.has(z.id) }]">
        <rect :x="z.x" :y="z.y" :width="z.w" :height="z.h" rx="14" class="arch-zone-box" />
        <text :x="z.x + 14" :y="z.y + 22" class="arch-zone-label">{{ z.label }}</text>
        <text v-if="z.sub" :x="z.x + 14" :y="z.y + 36" class="arch-zone-sub">{{ z.sub }}</text>
      </g>

      <!-- Edges -->
      <g v-for="e in geoEdges" :key="e.id" class="arch-edge"
         :data-state="edgeState[e.id] || 'idle'" :class="{ 'arch-edge--dashed': e.dashed }">
        <path class="arch-bed" :d="e.d" marker-end="url(#arch-arrow)" />
        <!-- masked only while it is drawn: a drawn line is whole, and a mask costs a layer at every repaint -->
        <path v-if="isStory" class="arch-trail" :d="e.d" :mask="edgeState[e.id] === 'active' ? `url(#${uid}-m-${e.id})` : undefined"
              :marker-end="`url(#${uid}-arrow-lit)`" />
        <path class="arch-glow" :d="e.d" />
        <path class="arch-pulse" :d="e.d" pathLength="100"
              :ref="(el) => setPulseRef(e.id, el as SVGPathElement | null)" />
        <g class="arch-chevrons">
          <path v-for="(c, i) in e.chevrons" :key="i" :d="c" class="arch-chevron" />
        </g>
        <text v-if="e.label" class="arch-edge-label" :x="e.mx" :y="e.my - 6" text-anchor="middle">{{ e.label }}</text>
      </g>

      <!-- Nodes -->
      <g v-for="n in arch.nodes" :key="n.id" class="arch-node"
         :class="[`arch-node--${n.kind}`, { 'is-lit': litNodes.has(n.id) }]"
         :transform="`translate(${n.x}, ${n.y})`" :style="isStory ? { '--wave': `${Math.round(n.x * 0.55)}ms` } : undefined">
        <template v-if="n.kind === 'gate'">
          <template v-if="isStory">
            <g class="arch-node-flare"><rect x="-20" y="-20" width="40" height="40" rx="9" transform="rotate(45)" /></g>
            <g class="arch-node-wave"><rect x="-20" y="-20" width="40" height="40" rx="9" transform="rotate(45)" /></g>
          </template>
          <rect class="arch-node-box arch-node-gatebox" x="-20" y="-20" width="40" height="40" rx="9" transform="rotate(45)" />
          <g class="arch-node-icon" transform="translate(-7, -7) scale(0.583)"><g v-html="ICONS.gate"></g></g>
          <text class="arch-node-label" x="0" y="40" text-anchor="middle">{{ n.label }}</text>
          <text v-if="n.sub" class="arch-node-sub" x="0" y="52" text-anchor="middle">{{ n.sub }}</text>
        </template>
        <template v-else>
          <template v-if="isStory">
            <g class="arch-node-flare"><rect x="-64" y="-20" width="128" height="40" rx="8" /></g>
            <g class="arch-node-wave"><rect x="-64" y="-20" width="128" height="40" rx="8" /></g>
          </template>
          <rect class="arch-node-box" x="-64" y="-20" width="128" height="40" rx="8" />
          <g class="arch-node-icon" transform="translate(-56, -7) scale(0.583)"><g v-html="ICONS[n.kind]"></g></g>
          <text class="arch-node-label" x="-38" :y="n.sub ? -2 : 3.5">{{ n.label }}</text>
          <text v-if="n.sub" class="arch-node-sub" x="-38" y="10.5">{{ n.sub }}</text>
        </template>
      </g>
    </svg>

    <!-- Trace bar -->
    <div v-if="arch.script?.length" class="arch-tracebar">
      <button v-if="!isStatic" type="button" class="arch-trace-btn" :disabled="tracing" @click="runTrace">
        {{ tracing ? t('blueprintsView.arch.tracing', 'TRACING') : t('blueprintsView.arch.trace', 'TRACE THE FLOW') }}
      </button>
      <button v-if="!isStatic && (tracing || traced)" type="button" class="arch-trace-reset" @click="resetTrace">
        {{ t('blueprintsView.arch.reset', 'Reset') }}
      </button>
      <div class="arch-caption" role="status" aria-live="polite">
        <span class="arch-caption-dot" :data-state="captionState"></span>
        <span v-if="traceStep" class="arch-caption-step">{{ traceStep.i }}/{{ traceStep.n }}</span>
        <span v-else-if="traced" class="arch-caption-done">{{ t('blueprintsView.arch.done', 'TRACED') }}</span>
        <span :key="isStory ? captionKey : undefined" class="arch-caption-text">{{ caption || arch.traceLabel || ' ' }}</span>
        <span v-if="isStory && !isStatic" class="arch-progress" aria-hidden="true"><span class="arch-progress-fill" :style="{ transform: `scaleX(${progress})` }"></span></span>
      </div>
    </div>

    <!-- Static / reduced-motion legend: the trace as an honest ordered list -->
    <ol v-if="arch.script?.length" class="arch-legend" :class="{ 'sr-only-legend': !isStatic }">
      <li v-for="(s, i) in arch.script" :key="i">{{ stepLabel(s) }}</li>
    </ol>
  </div>
</template>

<script setup lang="ts">
// ArchLoom (strategy §18.3) — the deployment topology canvas. A map, not a
// theatre: the full architecture is visible at rest (zones, nodes, every edge
// with direction chevrons), nothing loops ambiently, and the single optional
// TRACE THE FLOW control replays the core transaction across the topology.
// There is no denied state here by design; refusals live in FlowLoom.
// Geometry is self-contained (node metrics differ from FlowLoom's; the two
// canvases deliberately do not share a helper so a change to one cannot
// silently reshape the other).
// variant="story" (the story page's architecture, V0685 85-LC7): the trace
// tells one act across the whole drawing. A step draws its links on from their
// start at one speed (a mask reveals each line, dashes and all, behind a bright
// head), lights the parts it names one after another, and lights a zone when
// the story reaches a part inside it; when the last step ends every part and
// every link is lit, and one soft wave crosses the drawing. Reduced motion and
// a narrow screen show that lit end state at rest. The default variant ("map",
// every blueprint) is unchanged.
import { computed, onBeforeUnmount, onMounted, reactive, ref, useId } from 'vue'
import { useI18n } from '@/composables/useI18n'
import type { BlueprintArch, ArchEdge, ArchStep, NodeKind } from '@/data/blueprints/types'

const props = withDefaults(defineProps<{
  arch: BlueprintArch
  ariaTitle?: string
  variant?: 'map' | 'story'
}>(), { ariaTitle: 'Reference architecture', variant: 'map' })

const isStory = computed(() => props.variant === 'story')
/** Names this canvas's masks and lit arrowhead apart from any other canvas on the page. */
const uid = `arch-${useId()}`

const { t } = useI18n()

const ICONS: Record<NodeKind, string> = {
  agent: '<circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4M5.2 5.2l2.8 2.8M16 16l2.8 2.8M18.8 5.2L16 8M8 16l-2.8 2.8"/>',
  human: '<path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  registry: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9.5h18M7 14h6"/>',
  teg: '<path d="M12 2v20M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/>',
  ledger: '<path d="M4 3h16v18H4z"/><path d="M8 7.5h8M8 11.5h8M8 15.5h5"/>',
  gate: '<path d="M12 3l8 3.5v5.2c0 4.8-3.4 7.9-8 9.3-4.6-1.4-8-4.5-8-9.3V6.5z"/><path d="M9 12l2 2 4-4.5"/>',
  external: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a13.4 13.4 0 010 18M12 3a13.4 13.4 0 000 18"/>',
}

// ---------------------------------------------------------------- geometry
interface Pt { x: number; y: number }
const HW = 64, HH = 20, GATE_R = 28

const nodeById = computed(() => Object.fromEntries(props.arch.nodes.map((n) => [n.id, n])))
const edgeById = computed(() => Object.fromEntries(props.arch.edges.map((e) => [e.id, e])))

function halfSize(kind: NodeKind): { hw: number; hh: number } {
  return kind === 'gate' ? { hw: GATE_R, hh: GATE_R } : { hw: HW, hh: HH }
}

interface GeoEdge extends ArchEdge { d: string; mx: number; my: number; chevrons: string[]; len: number; box: { x: number; y: number; w: number; h: number } }

function bezierAt(t: number, p0: Pt, c1: Pt, c2: Pt, p1: Pt): Pt {
  const u = 1 - t
  return {
    x: u * u * u * p0.x + 3 * u * u * t * c1.x + 3 * u * t * t * c2.x + t * t * t * p1.x,
    y: u * u * u * p0.y + 3 * u * u * t * c1.y + 3 * u * t * t * c2.y + t * t * t * p1.y,
  }
}

const geoEdges = computed<GeoEdge[]>(() => props.arch.edges.map((e) => {
  const a = nodeById.value[e.from], b = nodeById.value[e.to]
  const ah = halfSize(a.kind), bh = halfSize(b.kind)
  const dx = b.x - a.x, dy = b.y - a.y
  let p0: Pt, p1: Pt, c1: Pt, c2: Pt
  if (Math.abs(dx) >= Math.abs(dy)) {
    const s = Math.sign(dx) || 1
    p0 = { x: a.x + ah.hw * s, y: a.y }
    p1 = { x: b.x - bh.hw * s, y: b.y }
    const pull = (p1.x - p0.x) * 0.42
    c1 = { x: p0.x + pull, y: p0.y }
    c2 = { x: p1.x - pull, y: p1.y }
  } else {
    const s = Math.sign(dy) || 1
    p0 = { x: a.x, y: a.y + ah.hh * s }
    p1 = { x: b.x, y: b.y - bh.hh * s }
    const pull = (p1.y - p0.y) * 0.42
    c1 = { x: p0.x, y: p0.y + pull }
    c2 = { x: p1.x, y: p1.y - pull }
  }
  if (e.curve) {
    const len = Math.hypot(dx, dy) || 1
    const px = (-dy / len) * e.curve, py = (dx / len) * e.curve
    c1 = { x: c1.x + px, y: c1.y + py }
    c2 = { x: c2.x + px, y: c2.y + py }
  }
  const d = `M ${p0.x} ${p0.y} C ${c1.x} ${c1.y}, ${c2.x} ${c2.y}, ${p1.x} ${p1.y}`
  const mid = bezierAt(e.labelT ?? 0.5, p0, c1, c2, p1)
  const chevrons = [0.42, 0.62].map((tt) => {
    const p = bezierAt(tt, p0, c1, c2, p1)
    const q = bezierAt(Math.min(tt + 0.04, 1), p0, c1, c2, p1)
    const ang = Math.atan2(q.y - p.y, q.x - p.x)
    const l = 5
    const a1 = ang + 2.5, a2 = ang - 2.5
    return `M ${p.x + Math.cos(a1) * l} ${p.y + Math.sin(a1) * l} L ${p.x} ${p.y} L ${p.x + Math.cos(a2) * l} ${p.y + Math.sin(a2) * l}`
  })
  let len = 0
  for (let i = 1, prev = p0; i <= 24; i++) {
    const p = bezierAt(i / 24, p0, c1, c2, p1)
    len += Math.hypot(p.x - prev.x, p.y - prev.y)
    prev = p
  }
  // the curve lies inside its control points' box; the margin takes the reveal's round cap and the arrowhead
  const xs = [p0.x, c1.x, c2.x, p1.x], ys = [p0.y, c1.y, c2.y, p1.y], m = 16
  const box = { x: Math.min(...xs) - m, y: Math.min(...ys) - m, w: Math.max(...xs) - Math.min(...xs) + 2 * m, h: Math.max(...ys) - Math.min(...ys) + 2 * m }
  return { ...e, d, mx: mid.x, my: mid.y, chevrons, len, box }
}))
const geoById = computed(() => Object.fromEntries(geoEdges.value.map((e) => [e.id, e])))

// ---------------------------------------------------------------- trace
type TraceState = 'idle' | 'active' | 'settled'
const edgeState = reactive<Record<string, TraceState>>({})
const litNodes = reactive(new Set<string>())
const caption = ref('')
const captionState = ref<TraceState>('idle')
const traceStep = ref<{ i: number; n: number } | null>(null)
const tracing = ref(false)
const traced = ref(false)

const pulseEls = new Map<string, SVGPathElement>()
function setPulseRef(id: string, el: SVGPathElement | null) {
  if (el) pulseEls.set(id, el)
  else pulseEls.delete(id)
}

const rootEl = ref<HTMLElement | null>(null)
const isStatic = ref(false)
let runId = 0
let currentAnim: Animation | null = null

const OFFSET_START = 212
const OFFSET_DONE = 100

function resetVisual() {
  for (const e of props.arch.edges) edgeState[e.id] = 'idle'
  litNodes.clear()
  caption.value = ''
  captionState.value = 'idle'
  traceStep.value = null
  traced.value = false
  for (const el of pulseEls.values()) {
    el.getAnimations?.().forEach((a) => a.cancel())
    el.style.strokeDasharray = '12 188'
    el.style.strokeDashoffset = String(OFFSET_START)
  }
  if (isStory.value) {
    complete.value = false
    for (const el of revealEls.values()) {
      el.getAnimations?.().forEach((a) => a.cancel())
      el.style.strokeDashoffset = ''
    }
  }
}

function sweep(edgeId: string, dur: number): Promise<void> {
  return new Promise((resolve) => {
    const el = pulseEls.get(edgeId)
    if (!el) { resolve(); return }
    el.getAnimations?.().forEach((a) => a.cancel())
    if (typeof el.animate !== 'function') { resolve(); return }
    const anim = el.animate(
      [{ strokeDashoffset: String(OFFSET_START) }, { strokeDashoffset: String(OFFSET_DONE) }],
      { duration: Math.max(dur, 200), easing: 'linear', fill: 'forwards' },
    )
    currentAnim = anim
    anim.onfinish = () => { currentAnim = null; resolve() }
    anim.oncancel = () => { currentAnim = null; resolve() }
  })
}

async function runTrace() {
  const steps = props.arch.script
  if (!steps?.length || tracing.value) return
  const my = ++runId
  tracing.value = true
  resetVisual()
  if (isStory.value) { await runStory(steps, my); return }
  let i = 0
  for (const s of steps) {
    if (my !== runId) return
    i += 1
    const e = s.edge ? edgeById.value[s.edge] : undefined
    if (!e || !s.edge) continue
    traceStep.value = { i, n: steps.length }
    edgeState[s.edge] = 'active'
    litNodes.add(e.from)
    caption.value = s.caption || ''
    captionState.value = 'active'
    await sweep(s.edge, s.dwellMs)
    if (my !== runId) return
    edgeState[s.edge] = 'settled'
    litNodes.add(e.to)
  }
  if (my !== runId) return
  traceStep.value = null
  captionState.value = 'settled'
  caption.value = props.arch.traceLabel || ''
  tracing.value = false
  traced.value = true
}

function resetTrace() {
  ++runId
  if (currentAnim) currentAnim.cancel()
  cancelStory()
  tracing.value = false
  resetVisual()
  if (isStory.value && isStatic.value) lightAll()
}

/** The legend's line for a step: its caption, else its edge's label, else its edge. */
function stepLabel(s: ArchStep): string {
  return s.caption || (s.edge ? edgeById.value[s.edge]?.label || s.edge : '')
}

// ---------------------------------------------------------------- story
const revealEls = new Map<string, SVGPathElement>()
function setRevealRef(id: string, el: SVGPathElement | null) {
  if (el) revealEls.set(id, el)
  else revealEls.delete(id)
}

const complete = ref(false)
/** Each zone's parts: the parts whose place lies inside it (the frame holds its layers' parts). */
const zoneParts = computed(() => Object.fromEntries(props.arch.zones.map((z) => [z.id,
  props.arch.nodes.filter((n) => n.x >= z.x && n.x <= z.x + z.w && n.y >= z.y && n.y <= z.y + z.h).map((n) => n.id)])))
const litZones = computed(() => new Set(props.arch.zones.filter((z) => (zoneParts.value[z.id] || []).some((id) => litNodes.has(id))).map((z) => z.id)))
const captionKey = computed(() => (traceStep.value ? `s${traceStep.value.i}` : traced.value ? 'done' : 'rest'))
const progress = computed(() => (traced.value ? 1 : traceStep.value ? (traceStep.value.i - 1) / traceStep.value.n : 0))

/** A line is drawn at one speed (user units per millisecond), within these bounds. */
const DRAW_SPEED = 0.14
const DRAW_MIN_MS = 450
const DRAW_MAX_MS = 1600
/** After a line lands, a beat before the next step, so its part is seen to light. */
const ARRIVE_MS = 280
/** The parts a step lights by themselves come one after another, this far apart at the most. */
const PART_STAGGER_MS = 170
const EASE = 'cubic-bezier(0.4, 0, 0.2, 1)'

const storyAnims = new Set<Animation>()
const storyTimers = new Set<number>()
const storyWaits = new Set<() => void>()

function cancelStory() {
  for (const a of [...storyAnims]) a.cancel()
  storyAnims.clear()
  for (const id of storyTimers) window.clearTimeout(id)
  storyTimers.clear()
  for (const done of [...storyWaits]) done()
  storyWaits.clear()
}

function later(fn: () => void, ms: number) {
  const id = window.setTimeout(() => { storyTimers.delete(id); fn() }, ms)
  storyTimers.add(id)
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => {
    const done = () => { storyWaits.delete(done); resolve() }
    storyWaits.add(done)
    later(done, ms)
  })
}

function drawMs(edgeId: string): number {
  const len = geoById.value[edgeId]?.len || 0
  return Math.round(Math.min(DRAW_MAX_MS, Math.max(DRAW_MIN_MS, len / DRAW_SPEED)))
}

function keep(a: Animation) {
  storyAnims.add(a)
  a.addEventListener('finish', () => storyAnims.delete(a))
  a.addEventListener('cancel', () => storyAnims.delete(a))
  a.finished?.catch(() => {})   // a reset cancels it: that is not an error
}

/**
 * Draws a line on from its start, its bright head running just ahead of it; resolves when the line is whole. The story
 * keeps its own time (the animation is what the eye sees, and it holds its last frame), so a step never waits on an
 * animation event.
 */
function draw(edgeId: string, ms: number): Promise<void> {
  const reveal = revealEls.get(edgeId), pulse = pulseEls.get(edgeId)
  if (reveal && typeof reveal.animate === 'function') {
    reveal.getAnimations().forEach((a) => a.cancel())
    keep(reveal.animate([{ strokeDashoffset: '100' }, { strokeDashoffset: '0' }], { duration: ms, easing: EASE, fill: 'forwards' }))
    if (pulse && typeof pulse.animate === 'function') {
      pulse.getAnimations().forEach((a) => a.cancel())
      keep(pulse.animate([{ strokeDashoffset: String(OFFSET_START) }, { strokeDashoffset: String(OFFSET_DONE) }],
        { duration: ms, easing: EASE, fill: 'forwards' }))
    }
  } else if (reveal) {
    reveal.style.strokeDashoffset = '0'
  }
  return wait(ms)
}

/** Every part lit and every link drawn whole, at once (the end state; at rest under reduced motion or on a narrow screen). */
function lightAll() {
  for (const n of props.arch.nodes) litNodes.add(n.id)
  for (const e of props.arch.edges) {
    edgeState[e.id] = 'settled'
    const reveal = revealEls.get(e.id)
    if (reveal && !reveal.getAnimations?.().length) reveal.style.strokeDashoffset = '0'
  }
  complete.value = true
}

function stepLinks(s: ArchStep): string[] {
  return [s.edge, ...(s.edges || [])].filter((id): id is string => !!id && !!edgeById.value[id])
}

async function runStory(steps: ArchStep[], my: number) {
  for (let i = 0; i < steps.length; i++) {
    if (my !== runId) return
    const s = steps[i]
    traceStep.value = { i: i + 1, n: steps.length }
    caption.value = s.caption || ''
    captionState.value = 'active'
    const links = stepLinks(s)
    const parts = (s.nodes || []).filter((id) => nodeById.value[id])
    const gap = parts.length > 1 ? Math.min(PART_STAGGER_MS, (s.dwellMs * 0.6) / (parts.length - 1)) : 0
    parts.forEach((id, k) => {
      if (k === 0) litNodes.add(id)
      else later(() => { if (my === runId) litNodes.add(id) }, Math.round(k * gap))
    })
    const longest = Math.max(0, ...links.map(drawMs))
    const arrivals = links.map((id) => {
      const e = edgeById.value[id]
      edgeState[id] = 'active'
      litNodes.add(e.from)
      return draw(id, drawMs(id)).then(() => {
        if (my !== runId) return
        edgeState[id] = 'settled'
        litNodes.add(e.to)
      })
    })
    await Promise.all([...arrivals, wait(links.length ? Math.max(s.dwellMs, longest + ARRIVE_MS) : s.dwellMs)])
  }
  if (my !== runId) return
  lightAll()          // a story script reaches every part and every link already; this is the guarantee
  traceStep.value = null
  captionState.value = 'settled'
  caption.value = props.arch.traceLabel || ''
  tracing.value = false
  traced.value = true
}

// ---------------------------------------------------------------- lifecycle
let mqMotion: MediaQueryList | null = null
let mqNarrow: MediaQueryList | null = null

function evalStatic() {
  const next = (mqMotion?.matches ?? false) || (mqNarrow?.matches ?? false)
  if (next !== isStatic.value) {
    isStatic.value = next
    resetTrace()
  }
}

onMounted(() => {
  mqMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
  mqNarrow = window.matchMedia('(max-width: 700px)')
  isStatic.value = mqMotion.matches || mqNarrow.matches
  if (isStory.value && isStatic.value) lightAll()
  mqMotion.addEventListener?.('change', evalStatic)
  mqNarrow.addEventListener?.('change', evalStatic)
})

onBeforeUnmount(() => {
  ++runId
  if (currentAnim) currentAnim.cancel()
  cancelStory()
  mqMotion?.removeEventListener?.('change', evalStatic)
  mqNarrow?.removeEventListener?.('change', evalStatic)
})
</script>

<script lang="ts">
export default { name: 'ArchLoom' }
</script>

<style scoped>
.arch {
  --flow: var(--nc-primary, #00d2d2);
  --flow-rgb: var(--nc-primary-rgb, 0, 210, 210);
  --settle: #10b981;
  --arch-idle: #6b7785;
  width: 100%;
}
.arch-svg { width: 100%; height: auto; display: block; overflow: visible; }

/* Trust zones */
.arch-zone-box { fill: rgba(var(--flow-rgb), 0.022); stroke: rgba(var(--flow-rgb), 0.16); stroke-width: 1; }
.arch-zone--fabric .arch-zone-box { fill: rgba(var(--flow-rgb), 0.045); stroke: rgba(var(--flow-rgb), 0.24); }
.arch-zone--external .arch-zone-box { fill: transparent; stroke: rgba(107, 119, 133, 0.45); stroke-dasharray: 6 5; }
.arch-zone-label {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 11px; font-weight: 800; letter-spacing: 0.1em; fill: rgba(var(--flow-rgb), 0.8);
}
.arch-zone--external .arch-zone-label { fill: var(--arch-idle); }
.arch-zone-sub { font-family: 'IBM Plex Mono', 'Fira Code', monospace; font-size: 9px; fill: var(--arch-idle); }

/* Edges */
.arch-bed { fill: none; stroke: rgba(var(--flow-rgb), 0.2); stroke-width: 1.2; }
.arch-edge--dashed .arch-bed { stroke-dasharray: 4 5; stroke: rgba(var(--flow-rgb), 0.16); }
.arch-arrowhead { fill: rgba(var(--flow-rgb), 0.4); }
.arch-glow { fill: none; stroke: var(--flow); stroke-width: 6; stroke-linecap: round; opacity: 0; transition: opacity 0.5s ease; }
.arch-pulse { fill: none; stroke: var(--flow); stroke-width: 2.4; stroke-linecap: round; stroke-dasharray: 12 188; stroke-dashoffset: 212; }
.arch-edge[data-state="active"] .arch-glow { opacity: 0.22; }
.arch-edge[data-state="settled"] .arch-glow { opacity: 0.1; }
.arch-edge[data-state="settled"] .arch-bed { stroke: rgba(var(--flow-rgb), 0.38); }
.arch-chevron { fill: none; stroke: rgba(var(--flow-rgb), 0.4); stroke-width: 1.3; stroke-linecap: round; stroke-linejoin: round; }
.arch-edge-label {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 10px; fill: var(--arch-idle); opacity: 0.7;
  transition: fill 0.3s ease, opacity 0.3s ease;
}
.arch-edge[data-state="active"] .arch-edge-label,
.arch-edge[data-state="settled"] .arch-edge-label { fill: rgba(var(--flow-rgb), 0.9); opacity: 0.95; }

/* Nodes */
.arch-node-box {
  fill: rgba(10, 14, 22, 0.72);
  stroke: rgba(var(--flow-rgb), 0.24);
  stroke-width: 1;
  transition: stroke 0.35s ease, fill 0.35s ease;
}
.arch-node.is-lit .arch-node-box { stroke: rgba(var(--flow-rgb), 0.8); fill: rgba(var(--flow-rgb), 0.07); }
.arch-node--external .arch-node-box { stroke: rgba(107, 119, 133, 0.5); stroke-dasharray: 4 3; }
.arch-node--external.is-lit .arch-node-box { stroke: rgba(var(--flow-rgb), 0.6); }
.arch-node-icon { stroke: rgba(var(--flow-rgb), 0.85); fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; opacity: 0.55; transition: opacity 0.35s ease; }
.arch-node.is-lit .arch-node-icon { opacity: 1; }
.arch-node-icon :deep(*) { vector-effect: non-scaling-stroke; }
.arch-node-label { font-family: 'IBM Plex Mono', 'Fira Code', monospace; font-size: 10.5px; font-weight: 600; fill: #cfd8e3; }
.arch-node-sub { font-family: 'IBM Plex Mono', 'Fira Code', monospace; font-size: 8.5px; fill: var(--arch-idle); }
.arch-node.is-lit .arch-node-label { fill: #eef3f8; }

/* Trace bar */
.arch-tracebar { display: flex; align-items: center; gap: 0.6rem; margin-top: 0.5rem; }
.arch-trace-btn {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 0.66rem; font-weight: 800; letter-spacing: 0.1em;
  color: var(--flow); background: rgba(var(--flow-rgb), 0.06);
  border: 1px solid rgba(var(--flow-rgb), 0.4); border-radius: 8px;
  padding: 0.5rem 0.95rem; cursor: pointer; flex-shrink: 0;
  transition: background 0.25s ease, box-shadow 0.25s ease;
}
.arch-trace-btn:hover:not(:disabled) { background: rgba(var(--flow-rgb), 0.13); box-shadow: 0 0 14px rgba(var(--flow-rgb), 0.25); }
.arch-trace-btn:disabled { opacity: 0.55; cursor: default; }
.arch-trace-reset {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 0.62rem; color: var(--arch-idle); background: none;
  border: 1px solid rgba(107, 119, 133, 0.35); border-radius: 8px;
  padding: 0.5rem 0.7rem; cursor: pointer; flex-shrink: 0;
}
.arch-caption {
  display: flex; align-items: center; gap: 0.55rem; flex: 1; min-width: 0;
  min-height: 2.1rem; padding: 0.45rem 0.8rem;
  border: 1px solid rgba(var(--flow-rgb), 0.14); border-radius: 9px;
  background: rgba(var(--flow-rgb), 0.03);
}
.arch-caption-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--arch-idle); flex-shrink: 0; transition: background 0.3s ease, box-shadow 0.3s ease; }
.arch-caption-dot[data-state="active"] { background: var(--flow); box-shadow: 0 0 8px rgba(var(--flow-rgb), 0.8); }
.arch-caption-dot[data-state="settled"] { background: var(--settle); }
.arch-caption-step {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 0.62rem; font-weight: 800; letter-spacing: 0.08em; color: var(--flow);
  border: 1px solid rgba(var(--flow-rgb), 0.4); border-radius: 5px; padding: 0.12rem 0.4rem; flex-shrink: 0;
}
.arch-caption-done {
  font-family: 'IBM Plex Mono', 'Fira Code', monospace;
  font-size: 0.62rem; font-weight: 800; letter-spacing: 0.1em; color: #052014;
  background: var(--settle); border-radius: 5px; padding: 0.14rem 0.45rem; flex-shrink: 0;
}
.arch-caption-text { font-family: 'IBM Plex Mono', 'Fira Code', monospace; font-size: 0.7rem; color: #b7c2cf; line-height: 1.45; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* Legend */
.arch-legend { margin: 0.7rem 0 0; padding-left: 1.2rem; }
.arch-legend li { font-size: 0.7rem; color: #8b98a7; line-height: 1.6; }
.sr-only-legend { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

@media (prefers-reduced-motion: reduce) {
  .arch-glow, .arch-node-box, .arch-node-icon, .arch-edge-label { transition: none; }
}

/* ---------------------------------------------------------------- story (variant="story") */
/* a zone lights when the story reaches a part inside it */
.arch--story .arch-zone-box { transition: stroke 0.6s ease, fill 0.6s ease; }
.arch--story .arch-zone.is-lit .arch-zone-box { stroke: rgba(var(--flow-rgb), 0.36); fill: rgba(var(--flow-rgb), 0.034); }
.arch--story .arch-zone--fabric.is-lit .arch-zone-box { stroke: rgba(var(--flow-rgb), 0.7); fill: rgba(var(--flow-rgb), 0.065); }
.arch--story .arch-zone--external.is-lit .arch-zone-box { stroke: rgba(var(--flow-rgb), 0.46); }
.arch--story .arch-zone.is-lit .arch-zone-label { fill: var(--nc-primary-bright, var(--flow)); }

/* the lit line: drawn on from its start through its mask, dashed where the link is dashed, its arrowhead lit */
.arch-trail { fill: none; stroke: rgba(var(--flow-rgb), 0.92); stroke-width: 1.6; opacity: 0; transition: opacity 0.25s ease; }
.arch-edge--dashed .arch-trail { stroke-dasharray: 4 5; stroke-width: 1.5; }
.arch-edge[data-state="active"] .arch-trail,
.arch-edge[data-state="settled"] .arch-trail { opacity: 1; }
.arch-reveal { fill: none; stroke: #fff; stroke-width: 16; stroke-linecap: round; stroke-dasharray: 100 100; stroke-dashoffset: 100; }
.arch-arrowhead-lit { fill: var(--flow); }
.arch--story .arch-pulse { stroke-width: 3; }
.arch--story .arch-edge[data-state="active"] .arch-glow { opacity: 0.2; }
.arch--story .arch-edge[data-state="settled"] .arch-glow { opacity: 0.11; }
.arch--story .arch-edge[data-state="active"] .arch-chevron,
.arch--story .arch-edge[data-state="settled"] .arch-chevron { stroke: rgba(var(--flow-rgb), 0.95); }
.arch--story .arch-chevron { transition: stroke 0.3s ease; }

/* a part lights with one short flare (its box flashes, then settles lit); at the end one soft wave in the colour of done
   crosses the drawing, left to right, on its own element so it never cuts a flare short. A transition outranks an animation
   in the cascade, so the box's colour transition stays out of the lighting. */
.arch-node-flare, .arch-node-wave { opacity: 0; pointer-events: none; transform-box: fill-box; transform-origin: center; }
.arch-node-flare rect, .arch-node-wave rect { fill: none; stroke: var(--flow); stroke-width: 1.6; }
.arch-node-wave rect { stroke: var(--settle); }
.arch--story .arch-node.is-lit .arch-node-flare { animation: arch-ignite 0.8s cubic-bezier(0.2, 0.7, 0.2, 1) forwards; }
.arch--story .arch-node.is-lit .arch-node-box { transition: none; animation: arch-box-in 0.7s ease-out; }
.arch--complete .arch-node.is-lit .arch-node-wave { animation: arch-wave 1s cubic-bezier(0.2, 0.7, 0.2, 1) var(--wave, 0ms) forwards; }
@keyframes arch-ignite { from { opacity: 0.95; transform: scale(1); } to { opacity: 0; transform: scale(1.2); } }
@keyframes arch-wave { from { opacity: 0.55; transform: scale(1); } to { opacity: 0; transform: scale(1.12); } }
@keyframes arch-box-in { from { stroke: rgba(255, 255, 255, 0.95); fill: rgba(var(--flow-rgb), 0.2); } }

/* the caption: each step's line comes in fresh; a hairline under it shows how far the story is */
.arch--story .arch-caption { position: relative; overflow: hidden; }
.arch--story .arch-caption-text { animation: arch-caption-in 0.32s cubic-bezier(0.2, 0.7, 0.2, 1) both; }
@keyframes arch-caption-in { from { opacity: 0; transform: translateY(3px); } }
.arch-progress { position: absolute; left: 0; right: 0; bottom: 0; height: 2px; background: rgba(var(--flow-rgb), 0.08); }
.arch-progress-fill { position: absolute; inset: 0; transform-origin: left center; background: var(--flow); transition: transform 0.5s cubic-bezier(0.4, 0, 0.2, 1), background 0.4s ease; }
.arch--complete .arch-progress-fill { background: var(--settle); }
.arch--story .arch-caption-done { animation: arch-done-in 0.4s cubic-bezier(0.2, 0.7, 0.2, 1) both; }
@keyframes arch-done-in { from { opacity: 0; transform: scale(0.86); } }

/* at rest (reduced motion, a narrow screen) the end state stands still: nothing above may start an animation there */
.arch--static .arch-node-flare,
.arch--static .arch-node-wave,
.arch--static .arch-node-box,
.arch--static .arch-caption-text,
.arch--static .arch-caption-done { animation: none !important; }
.arch--static .arch-trail, .arch--static .arch-zone-box, .arch--static .arch-chevron { transition: none; }
@media (prefers-reduced-motion: reduce) {
  .arch--story .arch-node-flare, .arch--story .arch-node-wave, .arch--story .arch-node-box, .arch--story .arch-caption-text,
  .arch--story .arch-caption-done { animation: none !important; }
  .arch--story .arch-trail, .arch--story .arch-zone-box, .arch--story .arch-chevron, .arch-progress-fill { transition: none; }
}
</style>
