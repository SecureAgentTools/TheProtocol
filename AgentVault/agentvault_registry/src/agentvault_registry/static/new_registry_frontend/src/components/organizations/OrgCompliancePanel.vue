<!-- V0673 73-P8 — the COMPLIANCE tab of the organization dashboard (any member).

     What the organization's compliance packs do on this registry, read only: the registry's switch for packs and what it means; each rule with the
     packs that carry it and BOTH modes (the pack's own and the effective one, which the registry's switch can lower); the last 30 days' counts by rule
     (what would have been held or refused in shadow, what was held, released or refused); and the holds, each held until its approval releases it.
     It reads only once its tab is open, once per organization. A failed read says so; it never reads as "nothing happened". It writes nothing. -->
<template>
  <div class="ocp" data-testid="org-compliance">
    <template v-if="active">
      <ReadFailedNotice v-if="failed" :retry="load" data-testid="ocp-failed"
                        :text="t('orgCompliance.failed', 'The organization\'s compliance packs could not be read just now.')" />
      <p v-else-if="loading && !view" class="ocp-muted">{{ t('orgCompliance.loading', 'Reading…') }}</p>
      <template v-else-if="view">
        <p class="ocp-lede">{{ t('orgCompliance.lede', 'What this organization\'s compliance packs do on this registry. A pack is voted by the organization\'s members; this page only shows it.') }}</p>

        <section class="ocp-frame" data-testid="ocp-frame" :data-mode="view.frame_mode">
          <span class="ocp-chip" :data-mode="view.frame_mode">{{ modeLabel(view.frame_mode) }}</span>
          <span>{{ frameSentence(view.frame_mode) }}</span>
        </section>

        <section class="ocp-section">
          <h3 class="ocp-h">{{ t('orgCompliance.rules', 'Rules') }}</h3>
          <div v-for="r in view.rules" :key="r.rule" class="ocp-rule" :data-testid="`ocp-rule-${r.rule}`">
            <div class="ocp-rule-head">
              <strong>{{ ruleName(r.rule) }}</strong>
              <span class="ocp-muted">{{ ruleWhat(r.rule) }}</span>
            </div>
            <p v-if="!r.packs.length && r.rule !== 'reporting'" class="ocp-muted">{{ t('orgCompliance.noPack', 'No pack carries this rule.') }}</p>
            <ul v-else class="ocp-packs">
              <li v-for="p in r.packs" :key="p.pack" class="ocp-pack" :data-testid="`ocp-pack-${p.pack}`">
                <span class="ocp-pack-name">{{ p.pack }}</span>
                <span class="ocp-modes">
                  <span class="ocp-mode-label">{{ t('orgCompliance.own', 'its mode') }}</span>
                  <span class="ocp-chip" :data-mode="p.own_mode" data-testid="ocp-own">{{ modeLabel(p.own_mode) }}</span>
                  <span class="ocp-mode-label">{{ t('orgCompliance.effective', 'in force here') }}</span>
                  <span class="ocp-chip" :data-mode="p.effective_mode" data-testid="ocp-effective">{{ modeLabel(p.effective_mode) }}</span>
                </span>
                <span class="ocp-values">{{ valuesText(p.values) }}</span>
              </li>
            </ul>

            <!-- V0673 73-P8b — the Reporting card: each reporting pack's state, its latest report and the signed envelope to download -->
            <div v-if="r.rule === 'reporting'" class="ocp-reporting" data-testid="ocp-reporting">
              <ReadFailedNotice v-if="reportsFailed" :retry="loadReports" data-testid="ocp-reports-failed"
                                :text="t('orgCompliance.reports.failed', 'The organization\'s compliance reports could not be read just now.')" />
              <template v-else-if="reports">
                <p v-if="!reports.packs.length" class="ocp-muted" data-testid="ocp-no-reporting">{{ t('orgCompliance.reports.none', 'No pack reports on an interval.') }}</p>
                <p v-if="overduePacks.length" class="ocp-overdue" role="status" data-testid="ocp-overdue">
                  {{ tp('orgCompliance.reports.overdue', 'Overdue: {packs} has not reported for a whole interval past its due time.', { packs: overduePacks.join(', ') }) }}</p>
                <ul v-if="reports.packs.length" class="ocp-packs">
                  <li v-for="p in reports.packs" :key="p.pack" class="ocp-pack ocp-reportpack" :data-testid="`ocp-report-pack-${p.pack}`" :data-state="p.state">
                    <span class="ocp-pack-name">{{ p.pack }}</span>
                    <span class="ocp-chip" :data-state="p.state" data-testid="ocp-report-state">{{ reportStateLabel(p.state) }}</span>
                    <span class="ocp-values">{{ tp('orgCompliance.reports.every', 'every {n} days', { n: p.interval_days }) }}{{ p.label ? ` · ${p.label}` : '' }}</span>
                    <span v-if="p.state === 'shadow'" class="ocp-muted">{{ t('orgCompliance.reports.shadow', 'counted, nothing is written') }}</span>
                    <span v-if="p.last" class="ocp-last" data-testid="ocp-report-last">
                      {{ tp('orgCompliance.reports.last', 'report {n}, {from} to {to}, written {at}', { n: p.last.number, from: day(p.last.period_start), to: day(p.last.period_end), at: day(p.last.created_at) }) }}
                      <button type="button" class="ocp-dl" data-testid="ocp-report-download" @click="download(p.last)">{{ t('orgCompliance.reports.download', 'Download') }}</button>
                    </span>
                    <span v-else class="ocp-muted">{{ t('orgCompliance.reports.noneYet', 'no report yet') }}</span>
                  </li>
                </ul>
                <ul v-if="reports.reports.length" class="ocp-holds ocp-reportlist">
                  <li v-for="rep in reports.reports" :key="rep.id" class="ocp-hold" data-testid="ocp-report-row" :data-report="rep.id">
                    <span class="ocp-hold-act">{{ rep.pack }}</span>
                    <span>{{ tp('orgCompliance.reports.row', 'report {n}, {from} to {to}', { n: rep.number, from: day(rep.period_start), to: day(rep.period_end) }) }}</span>
                    <span class="ocp-muted">{{ day(rep.created_at) }}</span>
                    <button type="button" class="ocp-dl" data-testid="ocp-report-download" @click="download(rep)">{{ t('orgCompliance.reports.download', 'Download') }}</button>
                  </li>
                </ul>
                <p v-if="downloadFailed" class="ocp-warn" role="status" data-testid="ocp-download-failed">
                  {{ tp('orgCompliance.reports.downloadFailed', 'The signed report {which} could not be downloaded just now.', { which: downloadFailed }) }}</p>
              </template>
            </div>
          </div>
        </section>

        <section class="ocp-section" data-testid="ocp-counts">
          <h3 class="ocp-h">{{ tp('orgCompliance.counts', 'The last {n} days', { n: view.window_days }) }}</h3>
          <div class="ocp-table" role="table" :aria-label="t('orgCompliance.countsAria', 'Decisions by rule')">
            <div class="ocp-row ocp-row--head" role="row">
              <span role="columnheader">{{ t('orgCompliance.ruleHeader', 'Rule') }}</span>
              <span v-for="o in OUTCOMES" :key="o" role="columnheader" class="ocp-num">{{ outcomeLabel(o) }}</span>
            </div>
            <div v-for="r in view.rules" :key="r.rule" class="ocp-row" role="row" :data-testid="`ocp-counts-${r.rule}`">
              <span role="cell">{{ ruleName(r.rule) }}</span>
              <span v-for="o in OUTCOMES" :key="o" role="cell" class="ocp-num" :data-outcome="o">{{ view.counts[r.rule]?.[o] ?? 0 }}</span>
            </div>
          </div>
          <p class="ocp-muted">{{ t('orgCompliance.countsNote', 'In shadow, "would hold" and "would refuse" count what a rule in force would have done; nothing was held or refused.') }}</p>
        </section>

        <section class="ocp-section">
          <h3 class="ocp-h">{{ t('orgCompliance.holds', 'Holds') }}</h3>
          <p v-if="!view.holds.length" class="ocp-muted" data-testid="ocp-no-holds">{{ t('orgCompliance.noHolds', 'No payment, contract or draw has been held.') }}</p>
          <ul v-else class="ocp-holds">
            <li v-for="h in view.holds" :key="h.approval_id" class="ocp-hold" data-testid="ocp-hold" :data-approval="h.approval_id" :data-status="h.status">
              <span class="ocp-chip" :data-state="h.status">{{ h.status === 'released' ? t('orgCompliance.released', 'released') : t('orgCompliance.held', 'held') }}</span>
              <span class="ocp-hold-act">{{ actText(h) }}</span>
              <span class="ocp-muted">{{ h.rail }}</span>
              <span class="ocp-muted" :title="h.at ? absolute(h.at) : ''">{{ h.at ? absolute(h.at) : '' }}</span>
              <code class="ocp-approval" :title="h.approval_id">{{ h.approval_id }}</code>
            </li>
          </ul>
        </section>
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { organizationService, type CompliancePackView, type CompliancePackHold, type PackMode, type PackOutcome, type PackReportsView, type PackReportSummary } from '@/services/api/organizationService'
import { appLocale } from '@/services/appLocale'
import { holdKindLabel, ruleValuesText } from '@/services/organizations/packWords'
import { useI18n } from '@/composables/useI18n'

const props = defineProps<{ orgId: string; active: boolean }>()
const { t, tp } = useI18n()

const OUTCOMES: PackOutcome[] = ['would_hold', 'held', 'released', 'would_refuse', 'refused']
const view = ref<CompliancePackView | null>(null)
const loading = ref(false)
const failed = ref(false)
let loadedFor = ''

function modeLabel(m: PackMode): string {
  return m === 'enforce' ? t('orgCompliance.mode.enforce', 'enforce') : m === 'shadow' ? t('orgCompliance.mode.shadow', 'shadow') : t('orgCompliance.mode.off', 'off')
}
function frameSentence(m: PackMode): string {
  if (m === 'enforce') return t('orgCompliance.frame.enforce', 'This registry lets packs act: a rule marked enforce holds or refuses, a rule marked shadow is only counted.')
  if (m === 'shadow') return t('orgCompliance.frame.shadow', 'This registry measures packs: every rule is counted, and nothing is held or refused.')
  return t('orgCompliance.frame.off', 'Packs are off on this registry: nothing below acts.')
}
function ruleName(r: string): string {
  const names: Record<string, string> = {
    data_residency: t('orgCompliance.rule.data_residency', 'Data residency'), retention: t('orgCompliance.rule.retention', 'Retention'),
    approval_thresholds: t('orgCompliance.rule.approval_thresholds', 'Approval thresholds'), reporting: t('orgCompliance.rule.reporting', 'Reporting'),
  }
  return names[r] || r
}
function ruleWhat(r: string): string {
  const what: Record<string, string> = {
    data_residency: t('orgCompliance.what.data_residency', 'keeps seats, awards, payments and exports inside the regions'),
    retention: t('orgCompliance.what.retention', 'deletes the organization\'s messages and audit rows on its schedule'),
    approval_thresholds: t('orgCompliance.what.approval_thresholds', 'holds a payment, contract or draw above a threshold until its owner approves'),
    reporting: t('orgCompliance.what.reporting', 'writes a signed report on an interval and warns when it is late'),
  }
  return what[r] || ''
}
function outcomeLabel(o: PackOutcome): string {
  const names: Record<PackOutcome, string> = {
    would_hold: t('orgCompliance.outcome.would_hold', 'would hold'), held: t('orgCompliance.outcome.held', 'held'), released: t('orgCompliance.outcome.released', 'released'),
    would_refuse: t('orgCompliance.outcome.would_refuse', 'would refuse'), refused: t('orgCompliance.outcome.refused', 'refused'),
  }
  return names[o]
}
/** V0674 74-W29: a rule's values as phrases in the person's language (services/organizations/packWords), not the server's field names. */
function valuesText(v: Record<string, unknown>): string {
  return ruleValuesText(v, t, tp, appLocale())
}
function actText(h: CompliancePackHold): string {
  const a = h.act || {}
  const amount = a.amount ? `${a.amount}${a.currency ? ` ${a.currency}` : ''}` : ''
  return [a.kind ? holdKindLabel(a.kind, t) : '', amount].filter(Boolean).join(' ') || ruleName(h.rule)
}
function day(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(appLocale(), { year: 'numeric', month: 'short', day: 'numeric' })
}
function reportStateLabel(s: string): string {
  return s === 'overdue' ? t('orgCompliance.reports.state.overdue', 'overdue') : s === 'due' ? t('orgCompliance.reports.state.due', 'due')
    : s === 'shadow' ? t('orgCompliance.reports.state.shadow', 'shadow') : t('orgCompliance.reports.state.current', 'current')
}
function absolute(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale())
}

const reports = ref<PackReportsView | null>(null)
const reportsFailed = ref(false)
const downloadFailed = ref('')
const overduePacks = computed(() => (reports.value?.packs || []).filter((p) => p.state === 'overdue').map((p) => p.pack))

async function loadReports() {
  const org = props.orgId
  reportsFailed.value = false
  try {
    const r = await organizationService.getComplianceReports(org)
    if (org !== props.orgId) return
    reports.value = r
  } catch {
    if (org === props.orgId) reportsFailed.value = true
  }
}

/** A report's signed envelope, exactly as the registry sent it, saved as a file (a read: nothing is written). */
async function download(rep: PackReportSummary) {
  downloadFailed.value = ''
  try {
    const env = await organizationService.getComplianceReport(props.orgId, rep.id)
    const url = URL.createObjectURL(new Blob([JSON.stringify(env, null, 2)], { type: 'application/json' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `compliance-report-${rep.pack}-${rep.number}.json`
    a.click()
    URL.revokeObjectURL(url)
  } catch {
    downloadFailed.value = `${rep.pack} ${rep.number}`
  }
}

async function load() {
  const org = props.orgId
  loading.value = true
  failed.value = false
  try {
    const v = await organizationService.getCompliancePack(org)
    if (org !== props.orgId) return
    view.value = v
  } catch {
    if (org !== props.orgId) return
    failed.value = true
  } finally {
    if (org === props.orgId) loading.value = false
  }
}

function maybeLoad() {
  if (!props.active || !props.orgId || loadedFor === props.orgId) return
  loadedFor = props.orgId
  view.value = null
  reports.value = null
  void load()
  void loadReports()
}

watch(() => [props.active, props.orgId], maybeLoad, { immediate: true })
</script>

<style scoped>
.ocp { display: flex; flex-direction: column; gap: 16px; }
.ocp-lede { margin: 0; opacity: 0.85; }
.ocp-muted { margin: 0; opacity: 0.7; font-size: 0.9em; overflow-wrap: anywhere; }
.ocp-section { display: flex; flex-direction: column; gap: 8px; }
.ocp-h { margin: 0; font-size: 0.95rem; letter-spacing: 0.04em; }
.ocp-frame { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 10px 12px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); border-radius: 8px; }
.ocp-chip { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.8em; letter-spacing: 0.04em; border: 1px solid currentColor; }
.ocp-chip[data-mode='enforce'], .ocp-chip[data-state='held'] { color: #e0a24a; }
.ocp-chip[data-mode='shadow'] { color: #6fb3d9; }
.ocp-chip[data-mode='off'] { opacity: 0.7; }
.ocp-chip[data-state='released'] { color: #7fc58a; }
.ocp-rule { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); border-radius: 8px; }
.ocp-rule-head { display: flex; flex-direction: column; gap: 2px; }
.ocp-packs { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.ocp-pack { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 12px; }
.ocp-pack-name { font-weight: 600; overflow-wrap: anywhere; }
.ocp-modes { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.ocp-mode-label { font-size: 0.8em; opacity: 0.7; }
.ocp-values { font-size: 0.85em; opacity: 0.85; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.ocp-table { display: grid; gap: 4px; overflow-x: auto; }
.ocp-row { display: grid; grid-template-columns: minmax(130px, 1.6fr) repeat(5, minmax(64px, 1fr)); gap: 8px; align-items: baseline; padding: 4px 0; }
.ocp-row--head { font-size: 0.8em; opacity: 0.7; border-bottom: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); }
.ocp-num { text-align: right; font-variant-numeric: tabular-nums; }
.ocp-holds { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.ocp-hold { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; padding: 8px 10px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14)); border-radius: 8px; }
.ocp-hold-act { font-weight: 600; }
.ocp-approval { font-size: 0.8em; opacity: 0.7; overflow-wrap: anywhere; }
.ocp-reporting { display: flex; flex-direction: column; gap: 8px; }
.ocp-reportpack { align-items: center; }
.ocp-chip[data-state='current'] { color: #7fc58a; }
.ocp-chip[data-state='due'] { color: #e0a24a; }
.ocp-chip[data-state='overdue'] { color: #e07a6a; font-weight: 600; }
.ocp-chip[data-state='shadow'] { color: #6fb3d9; }
.ocp-overdue { margin: 0; padding: 8px 10px; border: 1px solid #e07a6a; border-radius: 8px; color: #e07a6a; }
.ocp-warn { margin: 0; font-size: 0.9em; color: #e0a24a; }
.ocp-last { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; font-size: 0.9em; }
.ocp-dl { min-height: 32px; padding: 0 12px; border-radius: 8px; cursor: pointer; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); background: transparent; color: inherit; font: inherit; font-size: 0.85em; }
@media (max-width: 640px) {
  .ocp-row { grid-template-columns: minmax(110px, 1.4fr) repeat(5, minmax(44px, 1fr)); gap: 4px; font-size: 0.85em; }
}
</style>
