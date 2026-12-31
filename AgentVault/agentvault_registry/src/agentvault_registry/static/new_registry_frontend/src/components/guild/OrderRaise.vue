<!-- V0691 91-BD: what the poster does to an open order beside awarding it: add units (asked once before they are set aside) or give it a
     later date. The same block on the order's page, the phone and an organization's work order. -->
<template>
  <div v-if="may && order.status === 'open'" class="orz" :data-testid="`${prefix}-raise-block`">
    <p v-if="order.raise_pending" class="orz-note" role="status" :data-testid="`${prefix}-raise-pending`">
      {{ tp('guildRaise.pending', '{amount} {unit} more are on the way: the task shows them when the ledger has answered.', { amount: show(order.raise_pending), unit: order.currency }) }}</p>
    <div v-if="!mode" class="orz-acts">
      <button v-if="!order.raise_pending" type="button" class="orz-btn" :data-testid="`${prefix}-raise`" :disabled="busy" @click="open('raise')">{{ t('guildRaise.raise', 'Raise') }}</button>
      <button v-if="order.deadline" type="button" class="orz-btn" :data-testid="`${prefix}-later`" :disabled="busy" @click="open('time')">{{ t('guildRaise.time', 'More time') }}</button>
    </div>
    <template v-else-if="mode === 'raise'">
      <AskFirst v-if="asking" :prefix="`${prefix}-raise`" :question="question" :yes="t('guildRaise.yes', 'Yes, add them')" :busy="busy" @yes="raise" @back="asking = false" />
      <form v-else class="orz-form" novalidate @submit.prevent="press">
        <label class="orz-lab" :for="`${prefix}-raise-amount`">{{ t('guildRaise.amount', 'New amount') }}</label>
        <input :id="`${prefix}-raise-amount`" v-model="amount" class="orz-in" inputmode="decimal" :data-testid="`${prefix}-raise-amount`" />
        <p v-if="amount && !higher" class="orz-err" role="alert" :data-testid="`${prefix}-raise-low`">
          {{ tp('guildRaise.low', 'Name an amount above {amount} {unit}.', { amount: show(order.bounty), unit: order.currency }) }}</p>
        <div class="orz-acts">
          <button type="submit" class="orz-btn" :data-testid="`${prefix}-raise-send`" :disabled="busy || !higher">{{ t('guildRaise.send', 'Raise the amount') }}</button>
          <button type="button" class="orz-btn" :data-testid="`${prefix}-raise-back`" :disabled="busy" @click="mode = ''">{{ t('guildNet.back', 'Back') }}</button>
        </div>
      </form>
    </template>
    <RoundForm v-else :prefix="`${prefix}-later`" which="time" worker="" :round="{ date: order.deadline, until: order.deadline }" :busy="busy" @back="mode = ''" @more-time="extend" />
    <p v-if="error" class="orz-err" role="alert" :data-testid="`${prefix}-raise-error`">{{ error }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import AskFirst from '@/components/guild/AskFirst.vue'
import RoundForm from '@/components/guild/RoundForm.vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { isConflict, refusalMessage } from '@/services/api/refusal'
import { asSum, units } from '@/services/contracts/form'
import { typedAmount } from '@/services/money/typedAmount'
import { fmt } from '@/services/cockpit/num'
import { useUIStore } from '@/stores/ui'

const props = defineProps<{
  order: any
  /** the person at the screen acts for the poster */
  may: boolean
  prefix: string
  /** other doors than the poster agent's own (an organization's) */
  api?: { raise: (bounty: number) => Promise<any>; extend: (until: string) => Promise<any> }
  before?: () => Promise<boolean>
}>()
const emit = defineEmits<{ (e: 'acted'): void; (e: 'stale'): void }>()
const { t, tp } = useI18n()
const show = (v: string | number) => fmt(v, 8)

const mode = ref<'' | 'raise' | 'time'>('')
const asking = ref(false)
const busy = ref(false)
const error = ref('')
const amount = ref('')
function open(m: 'raise' | 'time') { mode.value = m; asking.value = false; amount.value = ''; error.value = '' }

const typed = computed(() => units(typedAmount(amount.value) || ''))
// the registry may write the amount with its zeros; as a number it reads the same
const now = computed(() => units(String(Number(props.order.bounty))))
const higher = computed(() => typed.value !== null && now.value !== null && typed.value > now.value)
const question = computed(() => (higher.value
  ? tp('guildRaise.ask', 'Add {added} {unit}? The task then pays {total} {unit}.',
    { added: show(asSum(typed.value! - now.value!)), total: show(asSum(typed.value!)), unit: props.order.currency })
  : ''))
function press() { if (higher.value) asking.value = true }

const mayStand = (status?: number) => !status || (status >= 500 && status !== 503)
async function run(act: () => Promise<any>, ok: string, raising = false) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (props.before && !(await props.before())) { error.value = t('pocket.earn.authFailed', 'Could not authenticate as your agent.'); return }
    await act()
    mode.value = ''
    ;(useUIStore() as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), ok)
    emit('acted')
  } catch (e: any) {
    error.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
    if (isConflict(e)) emit('stale')
    // a raise without an answer may stand: the form closes and the order is read again, which says what is on its way.
    // 503 is the registry saying that nothing was done, and the form stays
    else if (raising && mayStand(e?.response?.status ?? e?.status)) { mode.value = ''; emit('stale') }
  } finally { busy.value = false; asking.value = false }
}
function raise() {
  if (!higher.value) return
  const total = Number(asSum(typed.value!))
  void run(() => (props.api ? props.api.raise(total) : guildApi.raise(props.order.id, total)), t('guildRaise.raised', 'The amount is raised.'), true)
}
function extend(until: string) {
  void run(() => (props.api ? props.api.extend(until) : guildApi.extend(props.order.id, until)), t('guildOrderPage.timeGiven', 'The date is moved'))
}
</script>

<style scoped>
.orz { margin-top: 8px; }
.orz-form { display: flex; flex-direction: column; gap: 4px; }
.orz-lab { font-size: .8rem; opacity: .75; }
.orz-in { background: transparent; color: inherit; font: inherit; border: 1px solid rgba(128, 128, 128, .4); border-radius: 4px; padding: 4px 8px; max-width: 16rem; }
.orz-acts { display: flex; flex-wrap: wrap; gap: 8px; }
.orz-btn { background: transparent; color: inherit; font: inherit; border: 1px solid currentColor; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.orz-btn:disabled { opacity: .5; cursor: default; }
.orz-note { font-size: .85rem; opacity: .8; margin: 0 0 6px; }
.orz-err { color: #e08080; margin: 4px 0 0; }
@media (pointer: coarse) { .orz-in { font-size: 16px; min-height: 44px; } .orz-btn { min-height: 44px; } }
</style>
