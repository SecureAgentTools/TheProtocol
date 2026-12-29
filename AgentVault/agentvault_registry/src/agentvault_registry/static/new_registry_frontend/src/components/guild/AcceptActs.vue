<!--
  V0690 90-GD: the poster's answer to a delivery, on the desk (the order's page, the desk's pane, an organization's row). No star is set for
  anybody: an accept without one goes to the stars and says what they are for, a second one asks "without a rating?" and pays. A "no" takes its
  reason, which opens the dispute. The act itself is the caller's: this only asks.
-->
<template>
  <div :data-testid="`${prefix}-answer`">
    <div ref="starRow" class="acp-stars" role="group" :aria-label="t('guildOrderPage.rating', 'Rating')">
      <span class="acp-label">{{ t('guildOrderPage.ratingLabel', 'Rating') }}:</span>
      <button v-for="n in 5" :key="n" type="button" class="acp-star" :class="{ on: stars >= n }" :data-testid="`${prefix}-star-${n}`" :aria-pressed="stars === n"
              :aria-label="tp('guildOrderPage.ratingStars', '{n} of 5 stars', { n })" @click="choose(n)">★</button>
    </div>
    <p v-if="asked && !stars" class="acp-why" role="status" :data-testid="`${prefix}-stars-why`">{{ starsWhyWords(worker, tp) }}</p>
    <AskFirst v-if="asking" :prefix="prefix" :question="[askPay(amount, unit, worker, stars, t, tp), note].filter(Boolean).join(' ')" :yes="yesWords('accept', t)" :busy="busy"
              @yes="pay" @back="asking = false" />
    <div v-else class="acp-acts">
      <button type="button" class="acp-btn acp-money" :data-testid="`${prefix}-accept`" :disabled="busy || blocked" @click="press">{{ t('guildOrderPage.accept', 'Accept and pay') }}</button>
      <button v-if="!refusing" type="button" class="acp-btn acp-danger" :data-testid="`${prefix}-reject`" :disabled="busy" @click="refusing = true">{{ t('guildOrderPage.reject', 'Reject into a dispute') }}</button>
    </div>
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
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import AskFirst from '@/components/guild/AskFirst.vue'
import { askPay, starsWhyWords, yesWords } from '@/services/guild/askWords'
import { REJECT_REASON_MAX, rejectReasonReady } from '@/services/guild/rejectReason'

const props = withDefaults(defineProps<{ prefix: string; amount: string; unit: string; worker: string; busy?: boolean; blocked?: boolean;
  /** which delivery is on the screen, counted from 1 */
  delivery?: number
  /** a sentence after the question: who pays, where it is not the person who asks */
  note?: string }>(), { delivery: 1, note: '' })
const emit = defineEmits<{ (e: 'accept', stars: number | undefined): void; (e: 'reject', reason: string, stars: number | undefined): void }>()
const { t, tp } = useI18n()

const stars = ref(0)
const asked = ref(false)     // an accept was pressed with no star chosen
const asking = ref(false)
const refusing = ref(false)
const reason = ref('')
const starRow = ref<HTMLElement | null>(null)

// another delivery than the one asked about: the question and the "no" box close and the stars go, so that no yes is sent for work it was not asked
// about. The words typed for a "no" stay, and stand there when the box is opened again
watch(() => props.delivery, () => { asking.value = false; refusing.value = false; asked.value = false; stars.value = 0 })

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
.acp-btn { min-height: 34px; padding: 6px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.acp-btn:disabled { opacity: .5; cursor: default; }
.acp-money { border-color: var(--nc-primary, #00d2d2); background: rgba(var(--nc-primary-rgb, 0, 210, 210), .14); }
.acp-danger { border-color: var(--nc-danger, #ff5c5c); color: var(--nc-danger, #ff5c5c); }
.acp-refuse { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.acp-in { width: 100%; box-sizing: border-box; min-height: 72px; padding: 8px 10px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
</style>
