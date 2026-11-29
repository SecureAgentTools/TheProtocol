<template>
  <!-- V0677 77-RT: the registry a suite runs on. Each target is classified by the server from what it publishes (GET /targets); a target
       that does not fit the chosen suite is shown, disabled, with the reason, and POST /run refuses the same misfit with the same reason.
       A registry before V0677 has no /targets: the picker then shows nothing and the run goes to the configured target, as before. -->
  <div v-if="!absent" class="mtp" data-testid="mcp-target-picker">
    <div class="mtp-row">
      <label class="mtp-label" for="mcp-target-select">{{ t('mcpTester.target.label', 'Target') }}</label>
      <select
        id="mcp-target-select"
        class="mtp-select"
        :value="modelValue"
        :disabled="disabled || !answer || !answer.targets.length"
        data-testid="mcp-target-select"
        :aria-describedby="chosen && !chosenOffer.fits ? 'mcp-target-why' : undefined"
        @change="choose(($event.target as HTMLSelectElement).value)"
      >
        <option v-if="!answer" value="">{{ t('mcpTester.target.reading', 'Reading the targets…') }}</option>
        <option
          v-for="x in answer?.targets ?? []"
          :key="x.key"
          :value="x.key"
          :disabled="!offerFor(x, flowName).fits"
          :data-fits="offerFor(x, flowName).fits ? '1' : '0'"
        >{{ optionLabel(x) }}</option>
      </select>
      <button type="button" class="mtp-refresh" :disabled="disabled || reading" data-testid="mcp-target-refresh" @click="load(true)">
        {{ t('mcpTester.target.refresh', 'Read again') }}
      </button>
    </div>
    <ReadFailedNotice v-if="readFailed" dense :retry="() => load(true)" data-testid="mcp-target-unread" />
    <p v-if="answer && !answer.targets.length" class="mtp-why" data-testid="mcp-target-none">
      {{ t('mcpTester.target.none', 'This console lists no target.') }}
    </p>
    <p v-if="chosen && !chosenOffer.fits" id="mcp-target-why" class="mtp-why" data-testid="mcp-target-why">
      {{ tp('mcpTester.target.notOffered', 'Not offered for this suite: {why}', { why: chosenOffer.why }) }}
    </p>
    <details v-if="others.length" class="mtp-others" data-testid="mcp-target-others">
      <summary>{{ tp('mcpTester.target.othersTitle', 'Not offered for this suite ({n})', { n: others.length }) }}</summary>
      <ul>
        <li v-for="o in others" :key="o.key" data-testid="mcp-target-other"><strong>{{ o.name }}</strong>: {{ o.why }}</li>
      </ul>
    </details>
    <p v-if="flowName === REGULATOR_FLOW" class="mtp-note" data-testid="mcp-regulator-note">
      {{ t('mcpTester.target.regulatorNote', 'This suite is what a regulator frame checks with its own identity and public documents: its card and role, its licence and binding, the signed withdrawal list, and offline verification of every certificate the frames it regulates publish. The two-person certificate writes (ask, decide with presence, issue, withdraw), the audit grants and the host checks need people’s presence keys and the subject frames’ admin logins, which a registry never holds: they stay in the regulator gate script, which runs this suite as one of its steps.') }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { useAlive } from '@/composables/useAlive'
import { mcpTesterApi, type McpTesterTarget, type McpTesterTargets } from '@/services/api/mcpTester'
import { notOffered, offerFor, pickTarget } from '@/services/mcpTester/targets'

const REGULATOR_FLOW = 'flow_regulator_frame_complete'

const props = defineProps<{ modelValue: string; flowName: string; disabled?: boolean }>()
const emit = defineEmits<{
  (e: 'update:modelValue', key: string): void
  /** whether the shown target fits the suite (read false: no answer to judge by, the server decides) */
  (e: 'fit', v: { fits: boolean; why: string; read: boolean }): void
}>()

const { t, tp } = useI18n()
const alive = useAlive()
const answer = ref<McpTesterTargets | null>(null)
const absent = ref(false)        // a registry before V0677: no /targets route
const readFailed = ref(false)
const reading = ref(false)

const chosen = computed(() => answer.value?.targets.find((x) => x.key === props.modelValue))
const chosenOffer = computed(() => offerFor(chosen.value, props.flowName))
const others = computed(() => notOffered(answer.value, props.flowName).filter((o) => o.key !== props.modelValue))

function kindLabel(x: McpTesterTarget): string {
  if (x.kind === 'operator') return t('mcpTester.target.kindOperator', 'operator')
  if (x.kind === 'frame') return x.regulator ? t('mcpTester.target.kindRegulator', 'regulator frame') : t('mcpTester.target.kindFrame', 'frame')
  return t('mcpTester.target.kindUnknown', 'unknown')
}

function optionLabel(x: McpTesterTarget): string {
  const base = `${x.name || x.key} · ${kindLabel(x)}`
  return offerFor(x, props.flowName).fits ? base : `${base} · ${t('mcpTester.target.notOfferedShort', 'not offered')}`
}

function emitFit(): void {
  if (!answer.value) {
    emit('fit', { fits: true, why: '', read: false })
    return
  }
  emit('fit', { ...chosenOffer.value, read: true })
}

function choose(key: string): void {
  emit('update:modelValue', key)
}

function settle(): void {
  if (!answer.value) return
  const next = pickTarget(answer.value, props.flowName, props.modelValue)
  if (next !== props.modelValue) emit('update:modelValue', next)
}

async function load(refresh = false): Promise<void> {
  reading.value = true
  try {
    const a = await mcpTesterApi.listTargets(refresh)
    if (!alive()) return
    answer.value = a
    readFailed.value = false
    settle()
  } catch (err: any) {
    if (!alive()) return
    if (err?.response?.status === 404) absent.value = true
    else readFailed.value = true
  } finally {
    reading.value = false
    if (alive()) emitFit()
  }
}

watch(() => props.flowName, () => { settle(); emitFit() })
watch(() => props.modelValue, () => emitFit())
onMounted(() => { void load() })
</script>

<style scoped>
.mtp { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.mtp-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mtp-label { font-size: 12px; letter-spacing: 0.06em; text-transform: uppercase; opacity: 0.75; }
/* the tester view's styles are scoped, so its select and ghost-button rules do not reach in here: the picker carries its own, the same */
.mtp-select { max-width: 100%; min-width: 0; }
.mtp-refresh {
  display: inline-flex; align-items: center; gap: 8px;
  font-family: var(--mono); font-size: 12px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase;
  border-radius: 5px; padding: 6px 12px; cursor: pointer; transition: all 0.15s;
  background: transparent; color: var(--text-bright); border: 1px solid rgba(var(--cyan-rgb), 0.25);
}
.mtp-refresh:disabled { opacity: 0.45; cursor: not-allowed; }
.mtp-refresh:not(:disabled):hover { border-color: var(--cyan); background: rgba(var(--cyan-rgb), 0.06); }
.mtp-why { margin: 0; font-size: 13px; color: var(--nc-warning, #e0a84a); }
.mtp-others { font-size: 13px; }
.mtp-others ul { margin: 4px 0 0; padding-left: 18px; }
.mtp-note { margin: 0; font-size: 13px; opacity: 0.85; max-width: 72ch; }
</style>
