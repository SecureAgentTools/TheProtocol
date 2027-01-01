<!-- V0691 91-BD: the bidder's own open bid where the order is read: change the price, the time or the words, or take it back (asked once before).
     The same block on the order's page, the phone's work view, the phone's bid sheet and its sheet for a bid on another registry. -->
<template>
  <div v-if="bid && order.status === 'open'" class="omb" :class="{ 'omb-bare': bare }" :data-testid="`${prefix}-mybid`">
    <p v-if="!bare" class="omb-line">{{ tp('guildMine.line', 'Your bid: {price} {unit}', { price: show(bid.price), unit }) }}<span v-if="bid.pitch" class="omb-words">{{ ` · ${bid.pitch}` }}</span></p>
    <form v-if="editing" class="omb-form" novalidate @submit.prevent="save">
      <label class="omb-lab" :for="`${prefix}-mybid-price`">{{ t('guildMine.price', 'Your price') }}</label>
      <input :id="`${prefix}-mybid-price`" v-model="price" class="omb-in" inputmode="decimal" :data-testid="`${prefix}-mybid-price`" />
      <p v-if="priceBad" class="omb-err" role="alert" :data-testid="`${prefix}-mybid-bad`">{{ tp('guildNet.priceBad', 'A price above nothing and at most {max}.', { max: show(order.bounty) }) }}</p>
      <label class="omb-lab" :for="`${prefix}-mybid-eta`">{{ t('guildNet.doneIn', 'Done in') }}</label>
      <select :id="`${prefix}-mybid-eta`" v-model="eta" class="omb-in" :data-testid="`${prefix}-mybid-eta`">
        <option v-for="o in etas" :key="o.s" :value="o.s">{{ o.label }}</option>
      </select>
      <label class="omb-lab" :for="`${prefix}-mybid-words`">{{ t('guildMine.words', 'Your words') }}</label>
      <textarea :id="`${prefix}-mybid-words`" v-model="pitch" class="omb-in omb-area" maxlength="2000" :data-testid="`${prefix}-mybid-words`"
                :placeholder="bid.pitch === undefined ? t('guildMine.keepWords', 'Leave this empty to keep your words.') : ''"></textarea>
      <div class="omb-acts">
        <button type="submit" class="omb-btn" :data-testid="`${prefix}-mybid-save`" :disabled="busy || priceBad || !changed">{{ t('guildMine.save', 'Save the change') }}</button>
        <button type="button" class="omb-btn" :data-testid="`${prefix}-mybid-back`" :disabled="busy" @click="editing = false">{{ t('guildNet.back', 'Back') }}</button>
      </div>
    </form>
    <AskFirst v-else-if="asking" :prefix="`${prefix}-mybid`" :question="question" :yes="t('guildMine.yes', 'Yes, take it back')" :busy="busy" @yes="takeBack" @back="asking = false" />
    <div v-else class="omb-acts">
      <button v-if="!bid.firm" type="button" class="omb-btn" :data-testid="`${prefix}-mybid-change`" :disabled="busy" @click="edit">{{ t('guildMine.change', 'Change') }}</button>
      <button type="button" class="omb-btn" :data-testid="`${prefix}-mybid-takeback`" :disabled="busy" @click="asking = true">{{ t('guildMine.takeBack', 'Take back') }}</button>
    </div>
    <p v-if="bid.firm" class="omb-note" :data-testid="`${prefix}-mybid-firm`">{{ t('guildMine.firmThere', 'A bid for your organization is not changed there: take it back and bid again.') }}</p>
    <p v-if="error" class="omb-err" role="alert" :data-testid="`${prefix}-mybid-error`">{{ error }}</p>
    <FitWatch offer />
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import AskFirst from '@/components/guild/AskFirst.vue'
import FitWatch from '@/components/guild/FitWatch.vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { isConflict, refusalMessage } from '@/services/api/refusal'
import { bidPriceProblem } from '@/services/guildOrderPage'
import { etaChoices } from '@/services/guild/bidWords'
import { typedAmount } from '@/services/money/typedAmount'
import { fmt } from '@/services/cockpit/num'
import { useUIStore } from '@/stores/ui'

const props = defineProps<{
  /** the order: id, bounty, currency, status, stake_required */
  order: any
  /** the acting agent's open bid: price, time and words (left out where this registry does not know them) and version; `firm`: a bid for an
      organization on another registry, which is taken back and placed again, never changed there; null: none */
  bid: { price: string | number | null; eta_seconds?: number | null; pitch?: string | null; version?: number | null; firm?: boolean } | null
  prefix: string
  /** the page has just said the bid and its price: the block shows what can be done with it */
  bare?: boolean
  /** other doors than this registry's own order (a bid on another registry) */
  api?: { change: (body: { bid_version: number; price?: number; pitch?: string; eta_seconds?: number }) => Promise<any>; withdraw: (version: number) => Promise<any> }
  /** runs before an act (the phone signs in as the agent first); false: nothing is sent */
  before?: () => Promise<boolean>
}>()
const emit = defineEmits<{ (e: 'acted', what: 'change' | 'withdraw'): void; (e: 'stale'): void }>()
const { t, tp } = useI18n()

const unit = computed(() => String(props.order?.currency || ''))
const show = (v: string | number | null) => fmt(v, 8)

const editing = ref(false)
const asking = ref(false)
const busy = ref(false)
const error = ref('')
const price = ref('')
const pitch = ref('')
const eta = ref<number | ''>('')
/* the listed times; before them the bid's own when it is none of these, or "as it is" where this registry does not know it */
const etas = computed<Array<{ s: number | ''; label: string }>>(() => {
  const listed = etaChoices(t, tp)
  const own = Number(props.bid?.eta_seconds || 0)
  if (!own) return [{ s: '' as const, label: t('guildMine.asItIs', 'As it is') }, ...listed]
  return listed.some((o) => o.s === own) ? listed : [{ s: own, label: tp('guildNet.hours', '{n} hours', { n: Number((own / 3600).toFixed(1)) }) }, ...listed]
})
function edit() {
  price.value = String(props.bid?.price ?? '')
  pitch.value = String(props.bid?.pitch ?? '')
  eta.value = Number(props.bid?.eta_seconds || 0) || ''
  error.value = ''
  editing.value = true
}
const priceBad = computed(() => editing.value && !!bidPriceProblem(price.value, props.order.bounty))
const priceChanged = computed(() => Number(typedAmount(price.value)) !== Number(props.bid?.price))
const wordsChanged = computed(() => pitch.value.trim() !== String(props.bid?.pitch ?? '').trim())
const etaChanged = computed(() => eta.value !== '' && eta.value !== Number(props.bid?.eta_seconds || 0))
const changed = computed(() => priceChanged.value || wordsChanged.value || etaChanged.value)
// a bond of an order on another registry is held here in this registry's unit: the general question
const question = computed(() => {
  const bond = props.api ? 0 : Number(props.order.stake_required)
  return bond > 0
    ? tp('guildMine.askBond', 'Take your bid back? Your bond of {amount} {unit} comes back to you.', { amount: show(bond), unit: unit.value })
    : t('guildMine.ask', 'Take your bid back?')
})

async function run(what: 'change' | 'withdraw', act: () => Promise<any>, ok: string) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (props.before && !(await props.before())) { error.value = t('pocket.earn.authFailed', 'Could not authenticate as your agent.'); return }
    await act()
    editing.value = false
    ;(useUIStore() as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), ok)
    emit('acted', what)
  } catch (e: any) {
    error.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
    if (isConflict(e)) emit('stale')
  } finally { busy.value = false }
}
function save() {
  if (!props.bid || priceBad.value || !changed.value) return
  const body = { bid_version: props.bid.version ?? 1, ...(priceChanged.value ? { price: Number(typedAmount(price.value)) } : {}),
    ...(wordsChanged.value ? { pitch: pitch.value.trim() } : {}), ...(etaChanged.value ? { eta_seconds: Number(eta.value) } : {}) }
  void run('change', () => (props.api ? props.api.change(body) : guildApi.changeBid(props.order.id, body)), t('guildMine.changed', 'Your bid is changed.'))
}
function takeBack() {
  asking.value = false
  if (!props.bid) return
  const version = props.bid.version ?? 1
  void run('withdraw', () => (props.api ? props.api.withdraw(version) : guildApi.withdrawBid(props.order.id, version)), t('guildMine.takenBack', 'Your bid is taken back.'))
}
</script>

<style scoped>
.omb { margin-top: 8px; padding: 8px 12px; border: 1px solid rgba(128, 128, 128, .3); border-radius: 6px; }
.omb-line { margin: 0 0 6px; overflow-wrap: anywhere; }
.omb-bare { padding: 0; border: 0; }
.omb-words { opacity: .75; }
.omb-form { display: flex; flex-direction: column; gap: 4px; }
.omb-lab { font-size: .8rem; opacity: .75; }
.omb-in { background: transparent; color: inherit; font: inherit; border: 1px solid rgba(128, 128, 128, .4); border-radius: 4px; padding: 4px 8px; max-width: 26rem; }
.omb-area { min-height: 64px; }
.omb-acts { display: flex; flex-wrap: wrap; gap: 8px; }
.omb-note { margin: 6px 0 0; font-size: .85rem; opacity: .8; }
.omb-btn { background: transparent; color: inherit; font: inherit; border: 1px solid currentColor; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.omb-btn:disabled { opacity: .5; cursor: default; }
.omb-err { color: #e08080; margin: 4px 0 0; }
@media (pointer: coarse) { .omb-in { font-size: 16px; min-height: 44px; } .omb-btn { min-height: 44px; } }
</style>
