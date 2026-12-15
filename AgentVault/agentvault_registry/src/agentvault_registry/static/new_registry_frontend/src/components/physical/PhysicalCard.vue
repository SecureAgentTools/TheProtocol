<template>
  <section
    v-if="served && visible"
    ref="root"
    class="pc"
    :class="['pc--' + variant, { 'pc--framed': variant !== 'tile' }]"
    data-testid="pc-card"
    :data-variant="variant"
    :data-state="readState"
  >
    <!-- V0683 83-PB: the physical card. It exists only where the frame serves the physical profile extension (the
         registry-config's physical_profiles block); under off nothing renders and nothing is asked. Every value on it is
         the owner's declaration and says so: the registry checks the extension's form, never a value, so no value here
         wears a check. What the registry itself holds (the evidence key, the witnesses) is named as the registry's. -->
    <div class="pc-in">
      <header class="pc-head">
        <svg class="pc-glyph" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M2 12.5h9V6.5H6.5L4.5 9H2z M11 12.5V3.5 M11 4.5h3 M11 7h3 M4.5 14a1.3 1.3 0 1 0 0-.01 M9 14a1.3 1.3 0 1 0 0-.01" />
        </svg>
        <span class="pc-eyebrow">{{ t('physicalCard.eyebrow', 'Physical profile') }}</span>
        <span v-if="version" class="pc-ver">v{{ version }}</span>
        <span class="pc-declared" data-testid="pc-declared" :title="t('physicalCard.declaredTitle', 'Every value on this card is its owner\'s declaration. This registry did not measure or certify any of them.')">
          {{ t('physicalCard.declared', 'Declared by owner') }}</span>
        <span v-if="checkWord" class="pc-check" :class="'pc-check--' + checkWord.kind" data-testid="pc-check"
              :data-check="checkWord.kind" :title="checkWord.title">{{ checkWord.text }}</span>
      </header>

      <p class="pc-machine" data-testid="pc-machine" :data-machine="machine.kind" :data-fault="machine.fault ? 'true' : null"
         :title="machineTitle">
        <span class="pc-dot" :class="'pc-dot--' + machine.kind" aria-hidden="true"></span>
        <span>{{ machineText }}</span>
        <span v-if="machineAge" class="pc-age"> · {{ machineAge }}</span>
      </p>

      <p v-if="variant !== 'full' && summary.length" class="pc-summary" data-testid="pc-summary">
        <span v-for="(s, i) in summary" :key="i" class="pc-summary-item">{{ s }}</span>
      </p>
      <p v-if="readState === 'reading' && !rows.length" class="pc-note" data-testid="pc-reading">
        {{ t('physicalCard.reading', 'Reading the machine\'s profile…') }}</p>
      <p v-else-if="readState === 'failed' && !rows.length" class="pc-note" data-testid="pc-unread">
        {{ t('physicalCard.unread', 'The machine\'s profile could not be read here just now.') }}</p>

      <div v-if="variant === 'full' && rows.length" class="pc-body">
        <figure class="pc-site" data-testid="pc-site">
          <svg class="pc-site-svg" :viewBox="`0 0 ${SITE_W} ${SITE_H}`" role="img" :aria-label="siteNote">
            <rect class="pc-site-edge" x="0.5" y="0.5" :width="SITE_W - 1" :height="SITE_H - 1" />
            <g v-for="c in cells.cells" :key="c.zone">
              <rect class="pc-zone" :x="c.x" :y="c.y" :width="c.w" :height="c.h" />
              <text class="pc-zone-label" :x="c.x + 4" :y="c.y + 12">{{ c.zone.length > 14 ? c.zone.slice(0, 13) + '…' : c.zone }}</text>
            </g>
          </svg>
          <figcaption class="pc-note" data-testid="pc-site-note">{{ siteNote }}</figcaption>
        </figure>

        <dl class="pc-facts" data-testid="pc-facts">
          <template v-for="r in rows" :key="r.field">
            <dt class="pc-label">{{ fieldLabel(r.field) }}</dt>
            <dd class="pc-value" data-testid="pc-fact" :data-fact="r.field" :data-source="r.source">
              {{ rowValue(r) }}<span class="pc-src"> · {{ sourceText(r.source) }}<template v-if="declaredAgeText">, {{ declaredAgeText }}</template></span>
            </dd>
          </template>
          <template v-if="read?.evidence">
            <dt class="pc-label">{{ t('physicalCard.fact.anchor', 'Last evidence anchor') }}</dt>
            <dd class="pc-value" data-testid="pc-fact" data-fact="last_anchor" data-source="registry">
              {{ anchorText }}<span class="pc-src"> · {{ t('physicalCard.source.registry', 'held by this registry') }}</span>
            </dd>
            <dt class="pc-label">{{ t('physicalCard.fact.key', 'Evidence key') }}</dt>
            <dd class="pc-value" data-testid="pc-fact" data-fact="evidence_key" data-source="registry">
              {{ keyText }}<span class="pc-src"> · {{ t('physicalCard.source.registry', 'held by this registry') }}</span>
            </dd>
          </template>
        </dl>
      </div>

      <section v-if="witnesses.length || (variant === 'full' && read?.witnessing)" class="pc-witnesses" data-testid="pc-witnesses">
        <h4 class="pc-h">{{ t('physicalCard.witnesses.title', 'Witnesses of its work') }}</h4>
        <p v-if="variant !== 'full'" class="pc-line">
          {{ tp('physicalCard.witnesses.count', '{n} witnesses signed verdicts in the last {d} days', { n: witnesses.length, d: witnessDays }) }}</p>
        <template v-else>
          <p v-if="!witnesses.length" class="pc-line">
            {{ tp('physicalCard.witnesses.none', 'No witness signed a verdict on its work in the last {d} days.', { d: witnessDays }) }}</p>
          <ul v-else class="pc-wlist">
            <li v-for="w in witnesses" :key="w.witness" class="pc-witness" data-testid="pc-witness" :data-bond="w.bond_counts_now ? 'counts' : 'not'">
              <span class="pc-wname" :title="w.witness">{{ w.name || shortDid(w.witness) }}</span>
              <span class="pc-wcount">{{ tp('physicalCard.witnesses.verdicts', '{p} of {n} verdicts passed', { p: w.passed, n: w.verdicts }) }}</span>
              <span v-if="w.last_at" class="pc-age">{{ ageText(secondsSince(w.last_at)) }}</span>
              <span class="pc-wbond">{{ w.bond_counts_now
                ? t('physicalCard.witnesses.bondCounts', 'its bond counts for a witness now')
                : t('physicalCard.witnesses.bondNot', 'its bond does not count for a witness now') }}</span>
            </li>
          </ul>
          <p class="pc-note">{{ t('physicalCard.witnesses.source', 'Read from this registry\'s verdicts and bonds. A witness vouches for what it saw at the time it signed.') }}</p>
        </template>
      </section>

      <aside v-if="variant === 'full' && safety" class="pc-safety" data-testid="pc-safety">
        <h4 class="pc-h pc-h--amber">{{ t('physicalCard.safety.title', 'Safety and data') }}</h4>
        <p class="pc-line">{{ safety }}</p>
        <p class="pc-line">{{ personalLine }}</p>
      </aside>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { usePhysicalProfiles } from '@/composables/usePhysicalProfiles'
import { useI18n } from '@/composables/useI18n'
import { readPhysicalAgent } from '@/services/api/physical'
import { ageOf, secondsSince } from '@/services/quantum/quantumCard'
import {
  declaredAge, declaredRows, machineWord, siteCells, valueText,
  type DeclaredRow, type PhysicalFacets, type PhysicalRead,
} from '@/services/physical/physicalCard'

const props = withDefaults(defineProps<{
  did: string
  variant?: 'tile' | 'full'
  /** the discover item's facets (shown at once, before the profile is read) */
  facets?: PhysicalFacets | null
  /** the card's own extension params, where the caller holds the card (the agent page) */
  params?: Record<string, any> | null
}>(), { variant: 'full', facets: null, params: null })

const emit = defineEmits<{ (e: 'state', s: 'reading' | 'ok' | 'none' | 'failed'): void }>()

const { t, tp } = useI18n()
const { block, served } = usePhysicalProfiles()

const SITE_W = 180
const SITE_H = 96

const readState = ref<'idle' | 'reading' | 'ok' | 'none' | 'failed'>('idle')
const read = ref<PhysicalRead | null>(null)
const root = ref<HTMLElement | null>(null)
let observer: IntersectionObserver | null = null
let seq = 0

async function load() {
  if (!served.value || !props.did) return
  const mine = ++seq
  readState.value = 'reading'
  emit('state', 'reading')
  const r = await readPhysicalAgent(props.did)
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

/** a card read as carrying no profile (404) is not drawn; one not yet read shows what discovery already knows */
const visible = computed(() => readState.value !== 'none')

const params = computed<Record<string, any> | null>(() => props.params || null)
const rows = computed<DeclaredRow[]>(() => declaredRows(read.value, params.value))
const version = computed(() => read.value?.version || (typeof params.value?.version === 'string' ? params.value.version : props.facets?.version) || '')
const safety = computed(() => read.value?.safety || block.value?.safety || '')
const witnesses = computed(() => read.value?.witnessing?.witnesses || [])
const witnessDays = computed(() => read.value?.witnessing?.days ?? block.value?.witnesses?.dispute_window_days ?? 30)

const checkWord = computed<{ kind: string; text: string; title: string } | null>(() => {
  const c = read.value?.check
  if (readState.value === 'ok' && c) {
    const mode = c.mode === 'shadow' ? ` ${t('physicalCard.check.shadow', '(shadow)')}` : ''
    if (c.valid) return { kind: 'form', text: t('physicalCard.check.form', 'Form checked here') + mode, title: t('physicalCard.check.formTitle', 'This registry checked the extension\'s form against its spec. It checked no value: every value is declared by the owner.') }
    const n = (c.problems || []).length
    return { kind: 'bad', text: tp('physicalCard.check.problems', '{n} problems found here', { n }) + mode, title: (c.problems || []).join('\n') }
  }
  if (readState.value === 'failed') return { kind: 'unread', text: t('physicalCard.check.unread', 'Not checked: no answer'), title: t('physicalCard.unread', 'The machine\'s profile could not be read here just now.') }
  return null
})

const machine = computed(() => machineWord(read.value?.machine))
const machineText = computed(() => {
  const m = machine.value
  if (m.kind === 'unknown') return readState.value === 'ok' && !read.value?.machine
    ? t('physicalCard.machine.elsewhere', 'Availability is read at the machine\'s home registry')
    : t('physicalCard.machine.unknown', 'Availability not read yet')
  const word = m.kind === 'available' ? t('physicalCard.machine.available', 'Available') : t('physicalCard.machine.unavailable', 'Not available')
  // V0685 85-PH: to the owner and the parties, that a fatal error holds the machine (its last reading says so)
  const head = m.fault ? `${word} · ${t('physicalCard.machine.fault', 'a fatal error holds it')}` : word
  return m.state ? `${head} · ${stateWord(m.state)}` : head
})
const machineAge = computed(() => (machine.value.state ? ageText(read.value?.machine?.age_seconds) : ''))
const machineTitle = computed(() => {
  if (machine.value.fault) return t('physicalCard.machine.faultTitle', 'Its proxy\'s last reading carries a fatal error: it takes no paid work until a reading without one. You see this because you own it or are a party to an agreement with it.')
  if (machine.value.state) return t('physicalCard.machine.stateTitle', 'You see the machine\'s state because you own it or are a party to an agreement with it. Source: the proxy status report, read by this registry.')
  if (machine.value.kind !== 'unknown') return t('physicalCard.machine.availableTitle', 'Available or not, as this registry reads the machine\'s proxy status report now. Its state is shown to its owner and to the parties to an agreement with it.')
  return ''
})

const facetsZones = computed<string[]>(() => {
  const z = params.value?.zone_ids
  if (Array.isArray(z)) return z.filter((x: unknown): x is string => typeof x === 'string')
  const fromRead = rows.value.find((r) => r.field === 'zone_ids')?.value
  if (Array.isArray(fromRead)) return fromRead.filter((x: unknown): x is string => typeof x === 'string')
  return props.facets?.zones || []
})
const siteId = computed<string>(() => {
  const s = params.value?.site_id ?? rows.value.find((r) => r.field === 'site_id')?.value ?? props.facets?.site_id
  return typeof s === 'string' ? s : ''
})
const cells = computed(() => siteCells(facetsZones.value, SITE_W, SITE_H))
const siteNote = computed(() => {
  const n = facetsZones.value.length
  let s = n
    ? tp('physicalCard.site.zones', 'Site {site}: the {n} zones its owner declares it works in, drawn as cells, not as a floor plan.', { site: siteId.value || '?', n })
    : tp('physicalCard.site.noZones', 'Site {site}: its owner declares no zone.', { site: siteId.value || '?' })
  if (cells.value.more) s += ' ' + tp('physicalCard.site.more', '{m} more are not drawn.', { m: cells.value.more })
  return s
})

const summary = computed<string[]>(() => {
  const f = props.facets
  const out: string[] = []
  const kc = f?.kinematic_class || (typeof params.value?.kinematic_class === 'string' ? params.value.kinematic_class : '')
  if (kc) out.push(kindWord(kc))
  if (siteId.value) out.push(tp('physicalCard.summary.site', 'site {s}', { s: siteId.value }))
  if (facetsZones.value.length) out.push(tp('physicalCard.summary.zones', '{n} zones', { n: facetsZones.value.length }))
  const kg = f?.payload_max_kg || (typeof params.value?.payload_max_kg === 'string' ? params.value.payload_max_kg : '')
  if (kg) out.push(tp('physicalCard.summary.payload', 'up to {kg} kg', { kg }))
  const j = f?.jurisdiction || (typeof params.value?.jurisdiction === 'string' ? params.value.jurisdiction : '')
  if (j) out.push(j)
  if (out.length) out.push(t('physicalCard.summary.declared', 'as declared'))
  return out
})

const declaredAgeText = computed(() => {
  const s = declaredAge(read.value, params.value)
  const a = ageOf(s)
  if (!a) return ''
  return tp('physicalCard.age.declared', 'declared {n} {u} ago', { n: a.n, u: unitWord(a.unit) })
})

const anchorText = computed(() => {
  const ev = read.value?.evidence
  if (!ev?.last_anchor_at) return t('physicalCard.fact.noAnchor', 'none yet')
  return ageText(ev.last_anchor_age_seconds ?? secondsSince(ev.last_anchor_at))
})
const keyText = computed(() => {
  const ev = read.value?.evidence
  if (!ev?.key_in_force) return t('physicalCard.fact.noKey', 'no key in force here')
  if (ev.declared_key_matches === true) return tp('physicalCard.fact.keyMatches', '{k}, the key the card names', { k: ev.key_in_force })
  if (ev.declared_key_matches === false) return tp('physicalCard.fact.keyDiffers', '{k}, not the key the card names', { k: ev.key_in_force })
  return String(ev.key_in_force)
})

const personalLine = computed(() => {
  const r = rows.value.find((x) => x.field === 'personal_fields')
  const list = Array.isArray(r?.value) ? (r!.value as unknown[]).filter((x) => typeof x === 'string') : []
  return list.length
    ? tp('physicalCard.safety.personal', 'Its records name these fields about a person: {f}.', { f: list.join(', ') })
    : t('physicalCard.safety.noPersonal', 'Its records name no field about a person.')
})

function unitWord(u: 's' | 'm' | 'h' | 'd'): string {
  return { s: t('physicalCard.age.s', 's'), m: t('physicalCard.age.m', 'min'), h: t('physicalCard.age.h', 'h'), d: t('physicalCard.age.d', 'd') }[u]
}
function ageText(seconds: number | null | undefined): string {
  const a = ageOf(seconds)
  if (!a) return ''
  return tp('physicalCard.age.read', 'read {n} {u} ago', { n: a.n, u: unitWord(a.unit) })
}
function shortDid(d: string): string {
  return d.length > 28 ? `${d.slice(0, 18)}…${d.slice(-6)}` : d
}
function sourceText(src: string): string {
  return src === 'declared' ? t('physicalCard.source.declared', 'declared by owner') : src
}
function rowValue(r: DeclaredRow): string {
  if (r.field === 'kinematic_class' && typeof r.value === 'string') return kindWord(r.value)
  if (r.field === 'payload_max_kg' && typeof r.value === 'string') return tp('physicalCard.unit.kg', '{v} kg', { v: r.value })
  if (r.field === 'max_speed_mps' && typeof r.value === 'string') return tp('physicalCard.unit.mps', '{v} m/s', { v: r.value })
  if (r.field === 'max_force_n' && typeof r.value === 'string') return tp('physicalCard.unit.n', '{v} N', { v: r.value })
  if (r.field === 'safe_park' && r.value && typeof r.value === 'object') {
    const v = r.value as Record<string, any>
    const word = v.supported === true ? t('physicalCard.park.supported', 'it can be asked to park') : t('physicalCard.park.not', 'it states no way to park')
    return [word, typeof v.protocol === 'string' ? v.protocol : ''].filter(Boolean).join(' · ')
  }
  if (r.field === 'personal_fields' && Array.isArray(r.value) && !r.value.length) return t('physicalCard.fact.nonePersonal', 'none')
  return valueText(r.field, r.value)
}
function fieldLabel(f: string): string {
  const m: Record<string, string> = {
    kinematic_class: t('physicalCard.fact.kind', 'Kind'), site_id: t('physicalCard.fact.site', 'Site'),
    zone_ids: t('physicalCard.fact.zones', 'Zones'), jurisdiction: t('physicalCard.fact.jurisdiction', 'Jurisdiction'),
    payload_max_kg: t('physicalCard.fact.payload', 'Payload, at most'), max_speed_mps: t('physicalCard.fact.speed', 'Speed, at most'),
    max_force_n: t('physicalCard.fact.force', 'Force, at most'), controller: t('physicalCard.fact.controller', 'Controller'),
    control_protocol: t('physicalCard.fact.protocol', 'Control protocol'), safety_standards_declared: t('physicalCard.fact.standards', 'Safety standards it names'),
    safe_park: t('physicalCard.fact.park', 'Safe park'), compute_card_ref: t('physicalCard.fact.computeCard', 'Its compute card'),
    evidence_key_id: t('physicalCard.fact.declaredKey', 'Evidence key it names'), personal_fields: t('physicalCard.fact.personal', 'Fields about a person'),
  }
  return m[f] || f
}
function kindWord(k: string): string {
  const m: Record<string, string> = {
    amr: t('physicalCard.kind.amr', 'autonomous mobile robot'), agv: t('physicalCard.kind.agv', 'guided vehicle'),
    forklift: t('physicalCard.kind.forklift', 'forklift'), arm: t('physicalCard.kind.arm', 'robot arm'),
    mobile_manipulator: t('physicalCard.kind.mobileManipulator', 'mobile manipulator'), humanoid: t('physicalCard.kind.humanoid', 'humanoid'),
    legged: t('physicalCard.kind.legged', 'legged robot'), aerial: t('physicalCard.kind.aerial', 'aerial vehicle'),
    conveyor: t('physicalCard.kind.conveyor', 'conveyor'), crane: t('physicalCard.kind.crane', 'crane'), other: t('physicalCard.kind.other', 'other machine'),
  }
  return m[k] || k
}
function stateWord(s: string): string {
  const m: Record<string, string> = {
    idle: t('physicalCard.state.idle', 'idle'), working: t('physicalCard.state.working', 'working'),
    park_requested: t('physicalCard.state.parkRequested', 'asked to park'), parked: t('physicalCard.state.parked', 'parked'),
    offline: t('physicalCard.state.offline', 'offline'),
  }
  return m[s] || s
}
</script>

<style scoped>
.pc {
  position: relative;
  font-family: 'IBM Plex Sans', 'Inter', system-ui, sans-serif;
  font-weight: 300;
  color: #e8eef6;
  text-align: left;
  --pc-cut: 12px;
}
/* the quantum card's cut edge, in the colours of a hall: hazard amber and steel */
.pc--framed {
  padding: 1px;
  clip-path: polygon(var(--pc-cut) 0, calc(100% - var(--pc-cut)) 0, 100% var(--pc-cut), 100% calc(100% - var(--pc-cut)),
    calc(100% - var(--pc-cut)) 100%, var(--pc-cut) 100%, 0 calc(100% - var(--pc-cut)), 0 var(--pc-cut));
  background: linear-gradient(135deg, #efc98a 0, #6b7585 30%, #3a4352 55%, #6b7585 80%, #efc98a 100%);
}
.pc--framed > .pc-in {
  clip-path: polygon(calc(var(--pc-cut) - 0.4px) 0, calc(100% - var(--pc-cut) + 0.4px) 0, 100% calc(var(--pc-cut) - 0.4px),
    100% calc(100% - var(--pc-cut) + 0.4px), calc(100% - var(--pc-cut) + 0.4px) 100%, calc(var(--pc-cut) - 0.4px) 100%,
    0 calc(100% - var(--pc-cut) + 0.4px), 0 calc(var(--pc-cut) - 0.4px));
  background-color: #0c0f16;
  background-image: repeating-linear-gradient(135deg, rgba(239, 201, 138, 0.035) 0 6px, rgba(239, 201, 138, 0) 6px 14px);
  padding: 14px 16px 16px;
}
.pc--tile > .pc-in { margin-top: 10px; padding-top: 10px; border-top: 1px solid rgba(239, 201, 138, 0.25); }

.pc-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pc-glyph { width: 15px; height: 15px; flex: 0 0 auto; fill: none; stroke: #efc98a; stroke-width: 0.9; stroke-linejoin: round; }
.pc-eyebrow { color: #efc98a; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; font-weight: 400; letter-spacing: 0.14em; text-transform: uppercase; }
.pc-ver { color: #b4c0d0; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; }
.pc-declared { margin-left: auto; font-size: 11px; padding: 1px 8px; color: #efc98a; border: 1px solid rgba(239, 201, 138, 0.6); border-radius: 2px; }
.pc-check { font-size: 11px; padding: 1px 8px; border: 1px solid currentColor; border-radius: 2px; }
.pc-check--form { color: #c3cad6; }
.pc-check--bad { color: #f5b38a; }
.pc-check--unread { color: #c3cad6; }

.pc-machine { display: flex; align-items: center; gap: 6px; margin: 8px 0 0; font-size: 12.5px; color: #dfe7f1; }
.pc-dot { width: 7px; height: 7px; border-radius: 50%; border: 1px solid currentColor; flex: 0 0 auto; }
.pc-dot--available { color: #9fdcf0; background: #9fdcf0; }
.pc-dot--unavailable { color: #c3cad6; background: transparent; }
.pc-dot--unknown { color: #8b97a8; background: transparent; }
.pc-age { color: #b4c0d0; font-size: 11px; }

.pc-summary { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 6px 0 0; }
.pc-summary-item { color: #dfe7f1; font-size: 12px; }
.pc-note { color: #b4c0d0; font-size: 11.5px; line-height: 1.45; margin: 6px 0 0; }

.pc-body { display: grid; grid-template-columns: minmax(0, 200px) minmax(0, 1fr); gap: 14px; margin-top: 12px; align-items: start; }
@media (max-width: 640px) { .pc-body { grid-template-columns: 1fr; } }
.pc-site { margin: 0; display: grid; gap: 6px; }
.pc-site-svg { width: 100%; max-width: 200px; height: auto; }
.pc-site-edge { fill: none; stroke: #6b7585; stroke-width: 1; stroke-dasharray: 4 3; }
.pc-zone { fill: rgba(239, 201, 138, 0.08); stroke: rgba(239, 201, 138, 0.55); stroke-width: 0.8; }
.pc-zone-label { fill: #e8eef6; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 8.5px; }

.pc-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 5px 14px; margin: 0; font-size: 12.5px; }
.pc-label { color: #a3b1c4; font-weight: 400; }
.pc-value { color: #e8eef6; margin: 0; overflow-wrap: anywhere; }
.pc-src { color: #b4c0d0; font-size: 11px; }

.pc-h { color: #9fdcf0; font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 10.5px; font-weight: 400; letter-spacing: 0.14em; text-transform: uppercase; margin: 0 0 6px; }
.pc-h--amber { color: #efc98a; }
.pc-witnesses { margin-top: 14px; padding-top: 10px; border-top: 1px solid rgba(201, 211, 224, 0.16); }
.pc--tile .pc-witnesses { margin-top: 10px; padding-top: 8px; }
.pc-line { color: #dfe7f1; font-size: 12px; line-height: 1.5; margin: 0 0 4px; }
.pc-wlist { list-style: none; padding: 0; margin: 0; display: grid; gap: 4px; }
.pc-witness { display: flex; flex-wrap: wrap; gap: 2px 10px; font-size: 12px; }
.pc-wname { color: #e8eef6; }
.pc-wcount, .pc-wbond { color: #c9d3e0; }

.pc-safety { margin-top: 14px; padding: 8px 10px; border: 1px solid rgba(239, 201, 138, 0.55); border-radius: 2px; background: rgba(239, 201, 138, 0.05); }
</style>
