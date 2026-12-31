<!-- V0691 91-CH: the form that asks for changes, or that gives more time. Used where a delivery is answered, on the desk and on the phone. -->
<template>
  <div class="rf" :data-testid="`${prefix}-${which === 'ask' ? 'ask' : 'time'}-form`">
    <template v-if="which === 'ask'">
      <p class="rf-line">{{ tp('guildOrderPage.askTitle', 'Ask {worker} for changes. Nothing is paid and nothing is rejected.', { worker }) }}</p>
      <label :for="`${prefix}-ask-words`" class="rf-label">{{ t('guildOrderPage.askWhat', 'What should change?') }}</label>
      <textarea :id="`${prefix}-ask-words`" v-model="words" class="rf-in" :data-testid="`${prefix}-ask-words`" :maxlength="WORDS_MAX" />
      <label :for="`${prefix}-ask-until`" class="rf-label">{{ t('guildOrderPage.askBy', 'Hand it in again by') }}</label>
      <input :id="`${prefix}-ask-until`" v-model="until" type="datetime-local" class="rf-date" :data-testid="`${prefix}-ask-until`" />
      <p class="rf-hint">{{ rule || t('guildOrderPage.askRule', "At least 24 hours from now, at most 30 days after the order's date. This becomes the order's date.") }}</p>
    </template>
    <template v-else>
      <label :for="`${prefix}-time-until`" class="rf-label">{{ t('guildOrderPage.moreTimeBy', 'New date') }}</label>
      <input :id="`${prefix}-time-until`" v-model="until" type="datetime-local" class="rf-date" :data-testid="`${prefix}-time-until`" />
    </template>
    <div class="rf-acts">
      <button type="button" class="rf-btn rf-go" :data-testid="`${prefix}-${which === 'ask' ? 'ask' : 'time'}-send`" :disabled="busy || !ready" @click="send">
        {{ which === 'ask' ? t('guildOrderPage.askSend', 'Send the request') : t('guildOrderPage.moreTimeSend', 'Set the new date') }}
      </button>
      <button type="button" class="rf-btn" :data-testid="`${prefix}-${which === 'ask' ? 'ask' : 'time'}-back`" :disabled="busy" @click="emit('back')">{{ t('guildOrderPage.rejectBack', 'Back') }}</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { localInput, sentDate, suggestedDate, type OrderRound } from '@/services/guild/rounds'

const WORDS_MAX = 2000      // the registry's own bound (services/work_steps.WORDS_MAX)

/** `round` gives the date the work has and the one that runs; a contract's part brings its own rule line */
const props = defineProps<{ prefix: string; which: 'ask' | 'time'; worker: string; round: Pick<OrderRound, 'date' | 'until'>; busy?: boolean; rule?: string }>()
const emit = defineEmits<{ (e: 'ask', words: string, until: string): void; (e: 'more-time', until: string): void; (e: 'back'): void }>()
const { t, tp } = useI18n()

const words = ref('')
// more time starts two days after the date that runs; a request at the suggested date
const later = props.which === 'time' && props.round.until ? new Date(Date.parse(props.round.until) + 48 * 3600_000) : null
const until = ref(later ? localInput(later) : suggestedDate(props.round.date))
const ready = computed(() => !!sentDate(until.value) && (props.which === 'time' || !!words.value.trim()))
function send() {
  if (props.which === 'ask') emit('ask', words.value.trim(), sentDate(until.value))
  else emit('more-time', sentDate(until.value))
}
</script>

<style scoped>
.rf { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.rf-line { margin: 0 0 4px; }
.rf-label { color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
.rf-hint { margin: 0; color: var(--nc-text-muted, #8b97a8); font-size: 13px; }
.rf-in { width: 100%; box-sizing: border-box; min-height: 72px; padding: 8px 10px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.rf-date { align-self: flex-start; min-height: 34px; max-width: 100%; box-sizing: border-box; padding: 6px 10px; border: 1px solid var(--line, rgba(0, 210, 210, .16)); border-radius: 4px; background: transparent; color: inherit; font: inherit; }
.rf-acts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.rf-btn { min-height: 34px; padding: 6px 14px; border: 1px solid var(--line, rgba(0, 210, 210, .25)); border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.rf-btn:disabled { opacity: .5; cursor: default; }
.rf-go { border-color: var(--nc-primary, #00d2d2); background: rgba(var(--nc-primary-rgb, 0, 210, 210), .14); }
</style>
