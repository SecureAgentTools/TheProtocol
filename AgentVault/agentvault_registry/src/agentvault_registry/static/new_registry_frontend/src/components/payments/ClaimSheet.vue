<!--
  91-PD: the payments one service collects from one agent, answered together: what is asked, when it is paid if nobody answers, "Pay"
  and "Do not pay" with one of three reasons. The acting agent is the payer (the page that opens this switched to it). Money moves
  only on a press, and each payment has its own result.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { useCollectWords } from '@/composables/useCollectWords'
import { useEscapeClose } from '@/composables/useEscapeClose'
import { a2aPaymentService, type A2APaymentTokenItem, type ClaimReason, type ClaimResult } from '@/services/api/a2aPayment'
import { sumAmounts } from '@/services/amounts'
import { noteWaitingAct } from '@/services/waiting/number'
import { appLocale } from '@/services/appLocale'
import { useCurrency } from '@/composables/useCurrency'

const props = defineProps<{ service: string; serviceName?: string | null; refusing?: boolean }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'done'): void }>()

const { t, tp } = useI18n()
const { reason: reasonWord } = useCollectWords()
const { localCurrency } = useCurrency()

const REASONS: ClaimReason[] = ['refused_no_answer', 'refused_other_answer', 'refused_not_as_agreed']
const rows = ref<A2APaymentTokenItem[] | null>(null)
const failed = ref(false)
const busy = ref(false)
const refusing = ref(!!props.refusing)
const reason = ref<ClaimReason | ''>('')
const words = ref('')
const results = ref<ClaimResult[] | null>(null)
const answered = ref<'pay' | 'refuse'>('pay')
const said = ref('')

const who = computed(() => props.serviceName || `…${props.service.slice(-8)}`)
const sum = computed(() => sumAmounts((rows.value || []).map(r => r.amount)))
const first = computed(() => {
  const dates = (rows.value || []).map(r => r.collect_at).filter(Boolean) as string[]
  return dates.length ? dates.reduce((a, b) => (Date.parse(a) <= Date.parse(b) ? a : b)) : null
})
const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString(appLocale(), { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) : '—'

const lead = computed(() => {
  const n = rows.value?.length || 0
  const params = { n, sum: sum.value, unit: localCurrency.value, date: day(first.value) }
  return n === 1
    ? tp('collect.sheet.leadOne', 'One payment of {sum} {unit}. It is paid on {date} if nobody answers.', params)
    : tp('collect.sheet.lead', '{n} payments, {sum} {unit} together. The first is paid on {date} if nobody answers.', params)
})

const done = computed(() => (results.value || []).filter(r => r.ok).length)
const notDone = computed(() => (results.value || []).filter(r => !r.ok))

async function read() {
  failed.value = false
  try {
    const got = await a2aPaymentService.listMyTokens({ status: 'claimed', limit: 200 })
    rows.value = got.filter(r => r.target_agent_did === props.service)
  } catch {
    failed.value = true
  }
}

async function answer(how: 'pay' | 'refuse') {
  if (busy.value || !rows.value?.length || (how === 'refuse' && !reason.value)) return
  busy.value = true
  said.value = ''
  try {
    answered.value = how
    results.value = await a2aPaymentService.answerClaims(rows.value.map(r => r.token_id), how,
      how === 'refuse' ? (reason.value as ClaimReason) : undefined, how === 'refuse' ? words.value.trim() || undefined : undefined)
    noteWaitingAct()
    emit('done')
  } catch (e: any) {
    said.value = String(e?.response?.data?.detail || t('waiting.spend.failed', 'The decision was not recorded.'))
    await read()
  } finally {
    busy.value = false
  }
}

useEscapeClose(() => true, () => emit('close'), () => !busy.value)
onMounted(read)
</script>

<template>
  <Teleport to="body">
    <div class="cls-scrim" data-testid="claim-sheet" @click.self="!busy && emit('close')">
      <div class="cls" role="dialog" aria-modal="true" aria-labelledby="cls-title">
        <header class="cls-head">
          <h2 id="cls-title"><Icon name="mdi:cash" /> {{ tp('collect.sheet.title', '{service} asks for payment', { service: who }) }}</h2>
          <button type="button" class="cls-x" data-testid="cls-close" :aria-label="t('collect.sheet.close', 'Close')" :disabled="busy"
                  @click="emit('close')"><Icon name="mdi:close" /></button>
        </header>

        <template v-if="results">
          <p v-if="done" class="cls-outcome" role="status" data-testid="cls-outcome">
            {{ answered === 'pay' ? tp('collect.sheet.paid', 'Payments being paid: {n}', { n: done })
              : tp('collect.sheet.refused', 'Will not be paid: {n}', { n: done }) }}</p>
          <p v-if="notDone.length" class="cls-warn" role="alert" data-testid="cls-not-done">
            {{ tp('collect.sheet.failed', 'Not answered: {n}. {detail}', { n: notDone.length, detail: notDone[0]?.detail || '' }) }}</p>
          <div class="cls-actions">
            <button type="button" class="cls-btn" @click="emit('close')">{{ t('collect.sheet.close', 'Close') }}</button>
          </div>
        </template>

        <p v-else-if="failed" class="cls-note" role="alert" data-testid="cls-read-failed">
          {{ t('collect.sheet.loadFailed', 'The payments could not be read.') }}
          <button type="button" class="cls-again" @click="read">{{ t('waiting.spend.again', 'Ask again') }}</button></p>
        <p v-else-if="rows === null" class="cls-note" role="status">{{ t('waiting.spend.reading', 'Reading the request') }}</p>
        <p v-else-if="!rows.length" class="cls-note" data-testid="cls-nothing">
          {{ t('collect.sheet.nothing', 'Nothing is being collected here any more.') }}</p>

        <template v-else>
          <p class="cls-lead" data-testid="cls-lead">{{ lead }}</p>
          <ul class="cls-list">
            <li v-for="r in rows" :key="r.token_id" data-testid="cls-item">
              <span class="cls-sum">{{ sumAmounts([r.amount]) }}&#32;{{ localCurrency }}</span>
              <span class="cls-meta">{{ tp('collect.sheet.delivered', 'delivered {date}', { date: day(r.delivered_at) }) }}</span>
              <span v-if="r.delivered_note" class="cls-meta">{{ tp('collect.sheet.says', 'the service says: {note}', { note: r.delivered_note }) }}</span>
            </li>
          </ul>

          <fieldset v-if="refusing" class="cls-why">
            <legend>{{ t('collect.sheet.why', 'Why not?') }}</legend>
            <label v-for="code in REASONS" :key="code" class="cls-reason">
              <input v-model="reason" type="radio" name="cls-reason" :value="code" :data-testid="'cls-reason-' + code" />
              {{ reasonWord(code) }}
            </label>
            <label class="cls-words">{{ t('collect.sheet.words', 'One line for the service (optional)') }}
              <input v-model="words" type="text" maxlength="200" data-testid="cls-words" />
            </label>
          </fieldset>

          <p v-if="said" class="cls-warn" role="alert">{{ said }}</p>

          <div class="cls-actions">
            <template v-if="!refusing">
              <button type="button" class="cls-btn" data-testid="cls-refuse" :disabled="busy" @click="refusing = true">
                {{ t('collect.sheet.refuse', 'Do not pay') }}</button>
              <button type="button" class="cls-btn cls-yes" data-testid="cls-pay" :disabled="busy" @click="answer('pay')">
                {{ tp('collect.sheet.pay', 'Pay {sum} {unit}', { sum, unit: localCurrency }) }}</button>
            </template>
            <template v-else>
              <button type="button" class="cls-btn" :disabled="busy" @click="refusing = false">{{ t('collect.sheet.back', 'Back') }}</button>
              <button type="button" class="cls-btn cls-no" data-testid="cls-confirm-refuse" :disabled="busy || !reason" @click="answer('refuse')">
                {{ tp('collect.sheet.confirmRefuse', 'Do not pay {sum} {unit}', { sum, unit: localCurrency }) }}</button>
            </template>
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.cls-scrim { position: fixed; inset: 0; z-index: 1200; display: flex; align-items: flex-end; justify-content: center; background: rgba(0, 0, 0, 0.6); }
.cls { width: 100%; max-width: 30rem; max-height: 92vh; overflow-y: auto; padding: 1rem 1rem calc(1rem + env(safe-area-inset-bottom)); border-radius: 16px 16px 0 0; background: var(--nc-surface, #131825); color: var(--nc-text-primary, #e6edf3); border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.12)); }
.cls-head { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
.cls-head h2 { margin: 0; font-size: 1.05rem; display: flex; align-items: center; gap: 0.4rem; overflow-wrap: anywhere; }
.cls-x { min-width: 44px; min-height: 44px; background: transparent; border: 0; color: inherit; cursor: pointer; font-size: 1.2rem; }
.cls-lead { margin: 0.4rem 0 0.8rem; font-size: 0.95rem; }
.cls-list { list-style: none; margin: 0 0 0.8rem; padding: 0; max-height: 34vh; overflow-y: auto; }
.cls-list li { display: flex; flex-direction: column; gap: 0.15rem; padding: 0.45rem 0; border-bottom: 1px solid var(--nc-border, rgba(255, 255, 255, 0.1)); }
.cls-sum { font-weight: 700; }
.cls-meta { font-size: 0.82rem; color: var(--nc-text-muted, #8b98a9); overflow-wrap: anywhere; }
.cls-why { border: 0; margin: 0 0 0.8rem; padding: 0; display: flex; flex-direction: column; gap: 0.2rem; }
.cls-why legend { font-weight: 600; margin-bottom: 0.3rem; }
.cls-reason { display: flex; align-items: center; gap: 0.5rem; min-height: 40px; cursor: pointer; }
.cls-words { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.85rem; margin-top: 0.3rem; }
.cls-words input { min-height: 40px; padding: 0 0.6rem; border-radius: 8px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.2)); background: transparent; color: inherit; font: inherit; }
.cls-actions { display: flex; flex-wrap: wrap; gap: 0.6rem; }
.cls-btn { flex: 1 1 10rem; min-height: 48px; padding: 0 1rem; border-radius: 10px; border: 1px solid color-mix(in srgb, currentColor 45%, transparent); background: transparent; color: inherit; font: inherit; cursor: pointer; }
.cls-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.cls-yes { background: var(--nc-success, #00ff88); border-color: transparent; color: var(--nc-void, #060810); font-weight: 700; }
.cls-no { border-color: var(--nc-danger, #ff5c7a); color: var(--nc-danger, #ff5c7a); font-weight: 700; }
.cls-note { margin: 0.6rem 0; font-size: 0.9rem; color: var(--nc-text-muted, #8b98a9); }
.cls-again { background: transparent; border: 0; color: inherit; text-decoration: underline; cursor: pointer; min-height: 44px; }
.cls-outcome { margin: 0.4rem 0; font-size: 1rem; font-weight: 600; }
.cls-warn { margin: 0 0 0.6rem; padding: 0.5rem 0.7rem; border-radius: 8px; background: rgba(255, 170, 0, 0.14); font-size: 0.9rem; }
@media (min-width: 640px) { .cls-scrim { align-items: center; } .cls { border-radius: 16px; } }
</style>
