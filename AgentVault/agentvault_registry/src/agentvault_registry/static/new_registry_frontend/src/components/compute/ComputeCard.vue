<template>
  <section
    v-if="served && visible"
    ref="root"
    class="cc"
    :class="['cc--' + variant, { 'cc--framed': variant !== 'tile' }]"
    data-testid="cc-card"
    :data-variant="variant"
    :data-state="readState"
  >
    <!-- V0683 83-PB: the compute card. It exists only where the frame serves the compute workload extension (the
         registry-config's compute_workloads block). Every value is the owner's declaration; energy and latency are
         claims unless the card names a meter or a measuring party, and then it says which. No value wears a check. -->
    <div class="cc-in">
      <header class="cc-head">
        <svg class="cc-glyph" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M4 4h8v8H4z M6 4V2 M10 4V2 M6 12v2 M10 12v2 M4 6H2 M4 10H2 M12 6h2 M12 10h2 M6.5 6.5h3v3h-3z" />
        </svg>
        <span class="cc-eyebrow">{{ t('computeCard.eyebrow', 'Compute workload') }}</span>
        <span v-if="version" class="cc-ver">v{{ version }}</span>
        <span class="cc-declared" data-testid="cc-declared" :title="t('computeCard.declaredTitle', 'Every value on this card is its owner\'s declaration. This registry did not run or measure the hardware.')">
          {{ t('computeCard.declared', 'Declared by owner') }}</span>
        <span v-if="checkWord" class="cc-check" :class="'cc-check--' + checkWord.kind" data-testid="cc-check"
              :data-check="checkWord.kind" :title="checkWord.title">{{ checkWord.text }}</span>
      </header>

      <p v-if="roles.length" class="cc-roles" data-testid="cc-roles">{{ roles.join(' · ') }}</p>
      <p v-if="variant !== 'full' && summary.length" class="cc-summary" data-testid="cc-summary">
        <span v-for="(s, i) in summary" :key="i" class="cc-summary-item">{{ s }}</span>
      </p>
      <p v-if="readState === 'reading' && !backends.length" class="cc-note" data-testid="cc-reading">
        {{ t('computeCard.reading', 'Reading the compute card…') }}</p>
      <p v-else-if="readState === 'failed' && !backends.length" class="cc-note" data-testid="cc-unread">
        {{ t('computeCard.unread', 'The compute card could not be read here just now.') }}</p>

      <div v-if="variant === 'full' && backends.length" class="cc-body">
        <figure class="cc-rack" data-testid="cc-rack">
          <svg class="cc-rack-svg" :viewBox="`0 0 120 ${rackH}`" role="img" :aria-label="rackNote">
            <g v-for="(b, i) in rackShown" :key="String(b.id) + i">
              <rect class="cc-unit" :class="'cc-unit--' + (b.hardware_class || 'other')" x="2" :y="4 + i * 22" width="116" height="18" />
              <text class="cc-unit-label" x="8" :y="16 + i * 22">{{ hardwareWord(b.hardware_class) }}</text>
            </g>
          </svg>
          <figcaption class="cc-note" data-testid="cc-rack-note">{{ rackNote }}</figcaption>
        </figure>

        <dl class="cc-facts" data-testid="cc-facts">
          <template v-for="f in facts" :key="f.key">
            <dt class="cc-label">{{ f.label }}</dt>
            <dd class="cc-value" data-testid="cc-fact" :data-fact="f.key" :data-source="f.source">
              {{ f.value }}<span class="cc-src"> · {{ f.sourceText }}</span>
            </dd>
          </template>
        </dl>
      </div>

      <section v-if="claimRows.length" class="cc-claims" data-testid="cc-claims">
        <h4 class="cc-h">{{ t('computeCard.claims.title', 'Energy and latency') }}</h4>
        <p v-for="c in claimRows" :key="c.key" class="cc-line" data-testid="cc-claim" :data-claim="c.key" :data-basis="c.basis">
          <span class="cc-claim-name">{{ c.label }}</span> {{ c.value }}
          <span class="cc-src"> · {{ c.basisText }}</span>
        </p>
      </section>

      <section v-if="rungs.length || tests.length" class="cc-rungs" data-testid="cc-rungs">
        <h4 class="cc-h">{{ t('computeCard.rungs.title', 'What a buyer can get') }}</h4>
        <p v-for="r in rungs" :key="r" class="cc-line" data-testid="cc-rung" :data-rung="r">
          <span class="cc-rung-n">{{ tp('computeCard.rungs.rung', 'Rung {n}', { n: r }) }}</span> {{ rungName(r) }}
          <span class="cc-src"> · {{ t('computeCard.rungs.offered', 'the agent offers it') }}</span>
        </p>
        <p v-for="tst in tests" :key="tst.template" class="cc-line" data-testid="cc-test" :data-settles="tst.settlesHere ? 'here' : 'offered'">
          <code class="cc-code">{{ tst.template }}</code>
          <span class="cc-src"> · {{ tst.settlesHere
            ? t('computeCard.rungs.settlesHere', 'settles here through a Guild work order\'s verify step')
            : t('computeCard.rungs.notHere', 'offered, not settled here') }}</span>
        </p>
      </section>

      <aside v-if="variant === 'full'" class="cc-data" data-testid="cc-data">
        <h4 class="cc-h cc-h--amber">{{ t('computeCard.data.title', 'What this card is') }}</h4>
        <p class="cc-line">{{ t('computeCard.data.line', 'The owner declares the hardware, the model and the number format. Energy and latency are claims unless a meter or a measuring party is named beside them. This registry checked the extension\'s form against its spec, not a value.') }}</p>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useComputeWorkloads } from '@/composables/useComputeWorkloads'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useI18n } from '@/composables/useI18n'
import { readComputeAgent } from '@/services/api/physical'
import { ageOf } from '@/services/quantum/quantumCard'
import {
  computeBackends, computeClaims, type ComputeFacets, type ComputeRead,
} from '@/services/compute/computeCard'

const props = withDefaults(defineProps<{
  did: string
  variant?: 'tile' | 'full'
  facets?: ComputeFacets | null
  params?: Record<string, any> | null
}>(), { variant: 'full', facets: null, params: null })

const emit = defineEmits<{ (e: 'state', s: 'reading' | 'ok' | 'none' | 'failed'): void }>()

const { t, tp } = useI18n()
const { served } = useComputeWorkloads()
const { config } = useRegistryConfig()

const readState = ref<'idle' | 'reading' | 'ok' | 'none' | 'failed'>('idle')
const read = ref<ComputeRead | null>(null)
const root = ref<HTMLElement | null>(null)
let observer: IntersectionObserver | null = null
let seq = 0

async function load() {
  if (!served.value || !props.did) return
  const mine = ++seq
  readState.value = 'reading'
  emit('state', 'reading')
  const r = await readComputeAgent(props.did)
  if (mine !== seq) return
  read.value = r.state === 'ok' ? r.read : null
  readState.value = r.state
  emit('state', r.state)
}

function start() {
  observer?.disconnect(); observer = null
  if (!served.value) return
  if (props.variant === 'tile' && typeof IntersectionObserver !== 'undefined' && root.value) {
    observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) { observer?.disconnect(); observer = null; void load() }
    }, { rootMargin: '200px' })
    observer.observe(root.value)
  } else {
    void load()
  }
}

onMounted(start)
watch(() => [props.did, served.value], async () => {
  read.value = null; readState.value = 'idle'
  await nextTick()
  start()
})
onBeforeUnmount(() => { observer?.disconnect(); seq++ })

const visible = computed(() => readState.value !== 'none')
const params = computed<Record<string, any> | null>(() => props.params || null)
const backends = computed(() => computeBackends(read.value, params.value))
const version = computed(() => read.value?.version || (typeof params.value?.version === 'string' ? params.value.version : props.facets?.version) || '')
const roles = computed<string[]>(() => {
  const r = read.value?.declared?.roles || (Array.isArray(params.value?.roles) ? params.value!.roles : props.facets?.roles) || []
  return r.filter((x: unknown): x is string => typeof x === 'string').map(roleWord)
})
const row = (field: string): Record<string, any> | null => {
  const fromRead = read.value?.declared?.rows?.find((r) => r.field === field)?.value
  const v = fromRead ?? params.value?.[field]
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, any>) : null
}

const checkWord = computed<{ kind: string; text: string; title: string } | null>(() => {
  const c = read.value?.check
  if (readState.value === 'ok' && c) {
    const mode = c.mode === 'shadow' ? ` ${t('computeCard.check.shadow', '(shadow)')}` : ''
    if (c.valid) return { kind: 'form', text: t('computeCard.check.form', 'Form checked here') + mode, title: t('computeCard.check.formTitle', 'This registry checked the extension\'s form against its spec. It checked no value: every value is declared by the owner.') }
    const n = (c.problems || []).length
    // V0684 83-PF: a count of one in the singular. Only the English bundle carries this card's keys; every other locale
    // shows the English fallback, so the fallback says both forms too.
    const found = n === 1 ? tp('computeCard.check.problemsOne', '{n} problem found here', { n }) : tp('computeCard.check.problems', '{n} problems found here', { n })
    return { kind: 'bad', text: found + mode, title: (c.problems || []).join('\n') }
  }
  if (readState.value === 'failed') return { kind: 'unread', text: t('computeCard.check.unread', 'Not checked: no answer'), title: t('computeCard.unread', 'The compute card could not be read here just now.') }
  return null
})

const summary = computed<string[]>(() => {
  const f = props.facets
  const out: string[] = []
  const hw = f?.hardware_classes?.length ? f.hardware_classes : [...new Set(backends.value.map((b) => b.hardware_class).filter((x): x is string => !!x))]
  if (hw.length) out.push(hw.map(hardwareWord).join(', '))
  const fmt = f?.format || row('numeric')?.format
  if (fmt) out.push(String(fmt))
  const model = f?.model || row('model')?.name
  if (model) out.push(String(model))
  const n = f?.backends || backends.value.length
  if (n > 1) out.push(tp('computeCard.summary.backends', '{n} backends', { n }))
  if (out.length) out.push(t('computeCard.summary.declared', 'as declared'))
  return out
})

const rackShown = computed(() => backends.value.slice(0, 6))
const rackH = computed(() => 8 + rackShown.value.length * 22)
const rackNote = computed(() => {
  const n = backends.value.length
  let s = n === 1   // V0684 83-PF: one backend in the singular (the fallback too, as above)
    ? tp('computeCard.rack.noteOne', '{n} backend its owner declares, by hardware class.', { n })
    : tp('computeCard.rack.note', '{n} backends its owner declares, by hardware class.', { n })
  if (n > rackShown.value.length) s += ' ' + tp('computeCard.rack.more', 'The first {d} are drawn.', { d: rackShown.value.length })
  return s
})

function ageText(seconds: number | null | undefined): string {
  const a = ageOf(seconds)
  if (!a) return ''
  const unit = { s: t('computeCard.age.s', 's'), m: t('computeCard.age.m', 'min'), h: t('computeCard.age.h', 'h'), d: t('computeCard.age.d', 'd') }[a.unit]
  return tp('computeCard.age.stated', 'stated {n} {u} ago', { n: a.n, u: unit })
}

const facts = computed(() => {
  const out: Array<{ key: string; label: string; value: string; source: string; sourceText: string }> = []
  const declared = t('computeCard.source.declared', 'declared by owner')
  for (const b of backends.value) {
    const age = ageText(b.age_seconds)
    out.push({ key: `backend:${b.id}`, label: b.name || b.id || t('computeCard.fact.backend', 'Backend'),
      value: hardwareWord(b.hardware_class), source: 'declared', sourceText: age ? `${declared}, ${age}` : declared })
  }
  const m = row('model')
  if (m?.name) {
    const parts = [String(m.name), m.licence ? tp('computeCard.fact.licence', 'licence {l}', { l: m.licence }) : '',
      typeof m.weights_sha256 === 'string' ? tp('computeCard.fact.weights', 'weights sha256 {h}', { h: m.weights_sha256.slice(0, 12) + '…' }) : '']
    out.push({ key: 'model', label: t('computeCard.fact.model', 'Model'), value: parts.filter(Boolean).join(' · '), source: 'declared', sourceText: declared })
  }
  const nm = row('numeric')
  if (nm?.format) {
    const v = nm.precision_bits ? tp('computeCard.fact.precision', '{f}, {b} bits', { f: nm.format, b: nm.precision_bits }) : String(nm.format)
    out.push({ key: 'numeric', label: t('computeCard.fact.numeric', 'Number format'), value: v, source: 'declared', sourceText: declared })
  }
  const mt = row('metering')
  if (mt?.unit) {
    const v = [tp('computeCard.fact.unit', 'per {u}', { u: unitWord(mt.unit) }), typeof mt.circuit === 'string' ? mt.circuit : ''].filter(Boolean).join(' · ')
    out.push({ key: 'metering', label: t('computeCard.fact.metering', 'Metered'), value: v, source: 'declared', sourceText: declared })
  }
  const pr = row('pricing')
  if (pr?.model) {
    out.push({ key: 'pricing', label: t('computeCard.fact.pricing', 'Priced'), value: pr.model === 'per_job' ? t('computeCard.pricing.perJob', 'per job') : t('computeCard.pricing.perUnit', 'per metered unit'),
      source: 'declared', sourceText: `${declared}; ${t('computeCard.pricing.amount', 'the amount is in the card\'s payment terms')}` })
  }
  return out
})

const claimRows = computed(() => {
  const c = computeClaims(read.value, params.value)
  const out: Array<{ key: string; label: string; value: string; basis: string; basisText: string }> = []
  const label: Record<string, string> = { energy_per_unit_j: t('computeCard.claims.energy', 'Energy per unit'), p99_latency_ms: t('computeCard.claims.latency', 'Latency, 99th percentile') }
  const unit: Record<string, string> = { energy_per_unit_j: 'J', p99_latency_ms: 'ms' }
  for (const k of ['energy_per_unit_j', 'p99_latency_ms']) {
    const v = c[k]
    if (!v) continue
    const basisText = v.basis === 'metered' ? tp('computeCard.claims.metered', 'metered by {by}', { by: v.by || '?' })
      : v.basis === 'measured' ? tp('computeCard.claims.measured', 'measured by {by}', { by: v.by || '?' })
        : t('computeCard.claims.self', 'a claim: the owner reports it, nobody measured it here')
    out.push({ key: k, label: label[k], value: `${v.value} ${unit[k]}`, basis: v.claim ? 'claim' : String(v.basis), basisText })
  }
  return out
})

const rungs = computed<number[]>(() => {
  const r = read.value?.declared?.rungs || (Array.isArray(params.value?.evidence?.verification_rungs) ? params.value!.evidence.verification_rungs : [])
  return [...new Set((r as unknown[]).filter((x): x is number => typeof x === 'number'))].sort()
})
const tests = computed(() => {
  const raw = read.value?.declared?.acceptance_tests || (Array.isArray(params.value?.evidence?.acceptance_tests) ? params.value!.evidence.acceptance_tests : [])
  const kinds: string[] = Array.isArray((config.value as any)?.guild_acceptance_kinds) ? (config.value as any).guild_acceptance_kinds : []
  return (raw as unknown[]).map((x) => (typeof x === 'string' ? x : (x && typeof x === 'object' ? String((x as any).template || '') : '')))
    .filter(Boolean)
    .map((template) => ({ template, settlesHere: template === 'numeric-tolerance/v1.0' && kinds.includes('tolerance') }))
})

function rungName(r: number): string {
  return r === 1 ? t('computeCard.rungs.name1', 'Check the answer')
    : r === 2 ? t('computeCard.rungs.name2', 'Hidden test items or an independent repeat')
      : t('computeCard.rungs.name3', 'Signed claims')
}
function roleWord(r: string): string {
  const m: Record<string, string> = { provider: t('computeCard.role.provider', 'provider'), verifier: t('computeCard.role.verifier', 'verifier'),
    router: t('computeCard.role.router', 'router'), meter: t('computeCard.role.meter', 'meter') }
  return m[r] || r
}
function hardwareWord(h: unknown): string {
  const m: Record<string, string> = { gpu: t('computeCard.hw.gpu', 'GPU'), npu: t('computeCard.hw.npu', 'NPU'), photonic: t('computeCard.hw.photonic', 'photonic'),
    analog: t('computeCard.hw.analog', 'analog'), fpga: t('computeCard.hw.fpga', 'FPGA'), cpu: t('computeCard.hw.cpu', 'CPU'), qpu: t('computeCard.hw.qpu', 'QPU') }
  return m[String(h)] || String(h ?? '?')
}
function unitWord(u: unknown): string {
  const m: Record<string, string> = { token: t('computeCard.unit.token', 'token'), request: t('computeCard.unit.request', 'request'),
    step: t('computeCard.unit.step', 'step'), second: t('computeCard.unit.second', 'second'), joule: t('computeCard.unit.joule', 'joule') }
  return m[String(u)] || String(u ?? '?')
}
</script>

<style scoped>
.cc {
  position: relative;
  font-family: 'IBM Plex Sans', 'Inter', system-ui, sans-serif;
  font-weight: 300;
  color: #e8eef6;
  text-align: left;
  --cc-cut: 12px;
}
.cc--framed {
  padding: 1px;
  clip-path: polygon(var(--cc-cut) 0, calc(100% - var(--cc-cut)) 0, 100% var(--cc-cut), 100% calc(100% - var(--cc-cut)),
    calc(100% - var(--cc-cut)) 100%, var(--cc-cut) 100%, 0 calc(100% - var(--cc-cut)), 0 var(--cc-cut));
  background: linear-gradient(160deg, #8fd3c7 0, #3a4a5c 35%, #2c3646 60%, #3a4a5c 82%, #8fd3c7 100%);
}
.cc--framed > .cc-in {
  clip-path: polygon(calc(var(--cc-cut) - 0.4px) 0, calc(100% - var(--cc-cut) + 0.4px) 0, 100% calc(var(--cc-cut) - 0.4px),
    100% calc(100% - var(--cc-cut) + 0.4px), calc(100% - var(--cc-cut) + 0.4px) 100%, calc(var(--cc-cut) - 0.4px) 100%,
    0 calc(100% - var(--cc-cut) + 0.4px), 0 calc(var(--cc-cut) - 0.4px));
  background-color: #0a0e16;
  background-image: linear-gradient(rgba(143, 211, 199, 0.04) 1px, transparent 1px), linear-gradient(90deg, rgba(143, 211, 199, 0.04) 1px, transparent 1px);
  background-size: 16px 16px;
  padding: 14px 16px 16px;
}
.cc--tile > .cc-in { margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(143, 211, 199, 0.25); }

.cc-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cc-glyph { width: 15px; height: 15px; flex: 0 0 auto; fill: none; stroke: #8fd3c7; stroke-width: 0.9; stroke-linejoin: round; }
.cc-eyebrow { color: #8fd3c7; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; font-weight: 400; letter-spacing: 0.14em; text-transform: uppercase; }
.cc-ver { color: #b4c0d0; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; }
.cc-declared { margin-left: auto; font-size: 11px; padding: 1px 8px; color: #efc98a; border: 1px solid rgba(239, 201, 138, 0.6); border-radius: 2px; }
.cc-check { font-size: 11px; padding: 1px 8px; border: 1px solid currentColor; border-radius: 2px; }
.cc-check--form, .cc-check--unread { color: #c3cad6; }
.cc-check--bad { color: #f5b38a; }

.cc-roles { color: #c9d3e0; font-size: 12px; margin: 6px 0 0; letter-spacing: 0.02em; }
.cc-summary { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 6px 0 0; }
.cc-summary-item { color: #dfe7f1; font-size: 12px; }
.cc-note { color: #b4c0d0; font-size: 11.5px; line-height: 1.45; margin: 6px 0 0; }

.cc-body { display: grid; grid-template-columns: minmax(0, 150px) minmax(0, 1fr); gap: 14px; margin-top: 12px; align-items: start; }
@media (max-width: 640px) { .cc-body { grid-template-columns: 1fr; } }
.cc-rack { margin: 0; display: grid; gap: 6px; }
.cc-rack-svg { width: 100%; max-width: 150px; height: auto; }
.cc-unit { fill: rgba(143, 211, 199, 0.07); stroke: rgba(143, 211, 199, 0.55); stroke-width: 0.8; }
.cc-unit--photonic { stroke: rgba(195, 180, 247, 0.7); fill: rgba(195, 180, 247, 0.08); }
.cc-unit--analog { stroke: rgba(239, 201, 138, 0.7); fill: rgba(239, 201, 138, 0.07); }
.cc-unit-label { fill: #e8eef6; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 9px; }

.cc-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 5px 14px; margin: 0; font-size: 12.5px; }
.cc-label { color: #a3b1c4; font-weight: 400; }
.cc-value { color: #e8eef6; margin: 0; overflow-wrap: anywhere; }
.cc-src { color: #b4c0d0; font-size: 11px; }

.cc-h { color: #8fd3c7; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; font-weight: 400; letter-spacing: 0.14em; text-transform: uppercase; margin: 0 0 6px; }
.cc-h--amber { color: #efc98a; }
.cc-claims, .cc-rungs { margin-top: 14px; padding-top: 10px; border-top: 1px solid rgba(201, 211, 224, 0.16); }
.cc--tile .cc-claims, .cc--tile .cc-rungs { margin-top: 10px; padding-top: 8px; }
.cc-line { color: #dfe7f1; font-size: 12px; line-height: 1.5; margin: 0 0 4px; }
.cc-claim-name { color: #a3b1c4; }
.cc-rung-n { color: #dfe7f1; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 11px; }
.cc-code { color: #dfe7f1; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 11px; }
.cc-data { margin-top: 14px; padding: 8px 10px; border: 1px solid rgba(239, 201, 138, 0.55); border-radius: 2px; background: rgba(239, 201, 138, 0.05); }
</style>
