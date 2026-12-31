<!--
  V0690 90-GD: the poster's answer to a delivery, on the desk (the order's page, the desk's pane, an organization's row). No star is set for
  anybody: an accept without one goes to the stars and says what they are for, a second one asks "without a rating?" and pays. A "no" takes its
  reason, which opens the dispute. The act itself is the caller's: this only asks.
  V0691 91-CH: `round` (services/guild/rounds) is what the order's read says about a round of changes. It offers to ask for changes only while the
  registry would take it, no "no" while a round runs, and no payment while the registry refuses one.
-->
<template>
  <div :data-testid="`${prefix}-answer`">
    <!-- 90-GD: the answer to a pay press got lost: no pay button, and no other act of the round, until a read says whether it is paid -->
    <div v-if="lost" :data-testid="`${prefix}-lost`">
      <p class="acp-why" role="alert">{{ t('guildGate.lost', 'The answer got lost. Whether it is paid is not known yet.') }}</p>
      <button type="button" class="acp-btn" :data-testid="`${prefix}-read-again`" :disabled="busy" @click="emit('readAgain')">{{ t('guildGate.readAgain', 'Read again') }}</button>
    </div>
    <template v-else>
    <p v-if="line" class="acp-line" :data-testid="`${prefix}-round-line`">{{ line }}</p>
    <div v-if="!round?.payRefused" ref="starRow" class="acp-stars" role="group" :aria-label="t('guildOrderPage.rating', 'Rating')">
      <span class="acp-label">{{ t('guildOrderPage.ratingLabel', 'Rating') }}:</span>
      <button v-for="n in 5" :key="n" type="button" class="acp-star" :class="{ on: stars >= n }" :data-testid="`${prefix}-star-${n}`" :aria-pressed="stars === n"
              :aria-label="tp('guildOrderPage.ratingStars', '{n} of 5 stars', { n })" @click="choose(n)">★</button>
    </div>
    <p v-if="asked && !stars && !round?.payRefused" class="acp-why" role="status" :data-testid="`${prefix}-stars-why`">{{ starsWhyWords(worker, tp) }}</p>
    <!-- 90-GD: where the agreed test's gate would refuse, the accept is not offered and its place says why (the round's line says it for a failed test) -->
    <p v-if="gate && !round?.payRefused" class="acp-why" :data-testid="`${prefix}-test-gate`">{{ gate }}</p>
    <AskFirst v-if="asking && !gate" :prefix="prefix" :question="[askPay(amount, unit, worker, stars, t, tp), note].filter(Boolean).join(' ')" :yes="yesWords('accept', t)" :busy="busy"
              @yes="pay" @back="asking = false" />
    <template v-else>
      <div class="acp-acts">
        <button v-if="!gate && !round?.payRefused" type="button" class="acp-btn acp-money" :data-testid="`${prefix}-accept`" :disabled="busy || blocked" @click="press">{{ t('guildOrderPage.accept', 'Accept and pay') }}</button>
        <button v-if="round?.mayAsk && !form" type="button" class="acp-btn" :data-testid="`${prefix}-ask`" :disabled="busy" @click="openForm('ask')">{{ t('guildOrderPage.ask', 'Ask for changes') }}</button>
        <button v-if="round?.open && !form" type="button" class="acp-btn" :data-testid="`${prefix}-more-time`" :disabled="busy" @click="openForm('time')">{{ t('guildOrderPage.moreTime', 'Give more time') }}</button>
        <button v-if="!refusing && !round?.open" type="button" class="acp-btn acp-danger" :data-testid="`${prefix}-reject`" :disabled="busy" @click="refusing = true; form = ''">{{ t('guildOrderPage.reject', 'Reject into a dispute') }}</button>
      </div>
      <p v-if="under && !form" class="acp-hint" :data-testid="`${prefix}-round-under`">{{ under }}</p>
    </template>
    <p v-if="refused" class="acp-why acp-refused" role="alert" :data-testid="`${prefix}-refused`">{{ refused }}</p>
    <RoundForm v-if="form && round" :prefix="prefix" :which="form" :worker="worker" :round="round" :busy="busy" @back="form = ''"
               @ask="(w, u) => emit('ask', w, u)" @more-time="(u) => emit('more-time', u)" />
    <!-- the reason becomes the complainant's first statement in the dispute (routers/guild.py verify: feedback); a dispute cannot be undone, so it is asked first -->
    <div v-if="refusing" class="acp-refuse" :data-testid="`${prefix}-reject-reason`">
      <label :for="`${prefix}-reject-text`" class="acp-label">{{ t('guildOrderPage.rejectWhy', 'Why do you reject it? Your words open the dispute.') }}</label>
      <textarea :id="`${prefix}-reject-text`" v-model="reason" class="acp-in" :data-testid="`${prefix}-reject-text`" :maxlength="REJECT_REASON_MAX"
                :placeholder="t('guildOrderPage.rejectPlaceholder', 'What is missing or wrong in the delivery')" />
      <div class="acp-acts">
        <button type="button" class="acp-btn acp-danger" :data-testid="`${prefix}-reject-send`" :disabled="busy || !rejectReasonReady(reason)" @click="refuse">{{ t('guildOrderPage.rejectSend', 'Send to dispute') }}</button>
        <button type="button" class="acp-btn" :data-testid="`${prefix}-reject-back`" :disabled="busy" @click="refusing = false; reason = ''">{{ t('guildOrderPage.rejectBack', 'Back') }}</button>
      </div>
    </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref, toRef, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import AskFirst from '@/components/guild/AskFirst.vue'
import { askPay, starsWhyWords, yesWords } from '@/services/guild/askWords'
import { REJECT_REASON_MAX, rejectReasonReady } from '@/services/guild/rejectReason'
import type { OrderRound } from '@/services/guild/rounds'
import { useRoundLines } from '@/composables/useRoundLines'
import RoundForm from '@/components/guild/RoundForm.vue'

const props = withDefaults(defineProps<{ prefix: string; amount: string; unit: string; worker: string; busy?: boolean; blocked?: boolean;
  /** which delivery is on the screen, counted from 1 */
  delivery?: number
  /** a sentence after the question: who pays, where it is not the person who asks */
  note?: string
  /** what the order's read says about a round of changes (services/guild/rounds.orderRound) */
  round?: OrderRound | null
  /** 90-GD: why the agreed test would refuse an accept now ('' where it would not), and what its refusal of a press said */
  gate?: string
  refused?: string
  /** 90-GD: the answer to a pay press got lost */
  lost?: boolean }>(), { delivery: 1, note: '', round: null, gate: '', refused: '', lost: false })
const emit = defineEmits<{ (e: 'accept', stars: number | undefined): void; (e: 'reject', reason: string, stars: number | undefined): void
  (e: 'ask', words: string, until: string): void; (e: 'more-time', until: string): void; (e: 'readAgain'): void }>()
const { t, tp } = useI18n()

const stars = ref(0)
const asked = ref(false)     // an accept was pressed with no star chosen
const asking = ref(false)
const refusing = ref(false)
const reason = ref('')
const starRow = ref<HTMLElement | null>(null)

// another delivery than the one asked about: the question and the "no" box close and the stars go, so that no yes is sent for work it was not asked
// about. The words typed for a "no" stay, and stand there when the box is opened again
watch(() => props.delivery, () => { asking.value = false; refusing.value = false; asked.value = false; stars.value = 0; form.value = '' })

/* 91-CH: one form at a time, and it closes when the round's state changes under it */
const form = ref<'' | 'ask' | 'time'>('')
watch(() => [props.round?.open, props.round?.until], () => { form.value = '' })
function openForm(which: 'ask' | 'time') { refusing.value = false; asking.value = false; form.value = which }
const { line, under } = useRoundLines(toRef(props, 'round'), toRef(props, 'worker'))

function choose(n: number) { stars.value = n; asked.value = false; asking.value = false }
function press() {
  if (!stars.value && !asked.value) {
    asked.value = true
    void nextTick(() => starRow.value?.scrollIntoView?.({ block: 'center' }))
    return
  }
  asking.value = true
}
function pay() { asking.value = false; emit('accept', stars.value || undefined) }
function refuse() { emit('reject', reason.value.trim(), stars.value || undefined) }
</script>

<style scoped>
.acp-stars { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 2px; margin-bottom: 6px; }
.acp-label { margin-right: 6px; color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
.acp-star { min-width: 30px; min-height: 30px; border: 0; background: none; color: inherit; opacity: .4; font-size: 18px; cursor: pointer; }
.acp-star.on { opacity: 1; color: var(--nc-primary, #00d2d2); }
.acp-why { margin: 0 0 8px; color: var(--nc-warning, #ffb020); font-size: 13px; }
.acp-acts { display: flex; flex-wrap: wrap; gap: 8px; }
.acp-line { margin: 0 0 8px; }
.acp-hint { margin: 6px 0 0; color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
.acp-refused { margin: 8px 0 0; }
.acp-btn { min-height: 34px; padding: 6px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.acp-btn:disabled { opacity: .5; cursor: default; }
.acp-money { border-color: var(--nc-primary, #00d2d2); background: rgba(var(--nc-primary-rgb, 0, 210, 210), .14); }
.acp-danger { border-color: var(--nc-danger, #ff5c5c); color: var(--nc-danger, #ff5c5c); }
.acp-refuse { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.acp-in { width: 100%; box-sizing: border-box; min-height: 72px; padding: 8px 10px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
</style>
