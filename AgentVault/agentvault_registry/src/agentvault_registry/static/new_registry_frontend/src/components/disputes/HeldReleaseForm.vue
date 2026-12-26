<template>
  <!-- V0686 86-DS: a release to another registry that stopped without a clear answer is held, and an administrator ends it. The registry
       asks its records first; what it answers when they contradict the ending is shown here, and nothing has changed then. Where they settle
       nothing it names what may have carried the units, and the ending is made once the administrator says that they have looked.
       V0687 87-SP: a held payout of a Guild order is ended the same way. V0687 87-TG: so is delivered work of another network's agent that its
       parties can not decide any more: its bounty goes back, or to the worker once a treaty runs; after a ruling it is paid as it was ruled. -->
  <form class="dsp-held" data-testid="held-release" @submit.prevent="end">
    <fieldset class="dsp-held__choices" :disabled="busy">
      <legend>{{ words.how }}</legend>
      <label v-for="o in options" :key="o.value" class="dsp-held__choice" :data-ending="o.value">
        <input v-model="ending" type="radio" :name="`held-${item.id}`" :value="o.value" />
        <span><strong>{{ o.label }}</strong> {{ o.what }}</span>
      </label>
    </fieldset>
    <label class="dsp-held__why">
      <span>{{ words.why }}</span>
      <textarea v-model="reason" rows="2" maxlength="300" :disabled="busy" data-testid="held-release-reason" />
    </label>
    <p v-if="said" class="dsp-held__said" role="alert" data-testid="held-release-said">{{ said }}</p>
    <label v-if="unsettled" class="dsp-held__choice">
      <input v-model="checked" type="checkbox" :disabled="busy" data-testid="held-release-checked" />
      <span>{{ words.looked }}</span>
    </label>
    <footer class="dsp-held__foot">
      <button type="button" class="tp-btn tp-btn--ghost" :disabled="busy" @click="emit('cancel')">{{ t('disputesView.rulingModal.cancel', 'Cancel') }}</button>
      <button type="submit" class="tp-btn tp-btn--success" :disabled="!ready" data-testid="held-release-confirm">
        {{ busy ? t('disputesView.v2.heldBusy', 'Asking the records…') : words.end }}
      </button>
    </footer>
  </form>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useUIStore } from '@/stores/ui'
import { appLocale } from '@/services/appLocale'
import { disputesApi, type HeldEnding, type QueueItem } from '@/services/api/disputes'
import { refusalMessage, serverRefusal } from '@/services/api/refusal'

const props = defineProps<{ item: QueueItem }>()
const emit = defineEmits<{ (e: 'done'): void; (e: 'cancel'): void }>()
const { t, tp } = useI18n()

const ending = ref<HeldEnding | ''>('')
const reason = ref('')
const said = ref('')
const busy = ref(false)
const unsettled = ref(false)      // no record settles whether the provider (the worker of an order) has the units
const checked = ref(false)
const ready = computed(() => !!ending.value && reason.value.trim().length >= 3 && !busy.value && (!unsettled.value || checked.value))
watch(ending, () => { checked.value = false })
function asRuled(ruled: NonNullable<QueueItem['ruled']>): string {
  const shown = (pct: number) => pct.toLocaleString(appLocale(), { maximumFractionDigits: 2 })
  const pct = Number(ruled.worker_share) * 100
  return tp('disputesView.v2.treatyPaidRuled', 'Paid now as dispute #{id} was ruled: worker {pct}%, poster {rest}%. If the payment is refused, nothing changes.',
    { id: ruled.dispute_id, pct: shown(pct), rest: shown(100 - pct) })
}
const words = computed(() => props.item.treaty_act === 'contracts' ? {
  how: t('disputesView.v2.treatyContractHow', 'Who gets the units of the work that was handed in?'),
  why: t('disputesView.v2.treatyContractWhy', 'Why (kept in the contract\'s history, where its parties read it)'),
  looked: '',
  paid: t('disputesView.v2.treatyContractPaidWhat', 'The milestones that were handed in are paid now, if a treaty with the provider\'s network runs. Otherwise this is refused and nothing changes.'),
  notPaid: '',
  end: t('disputesView.v2.endContract', 'End the contract'),
  done: t('disputesView.v2.treatyContractDone', 'The contract has ended'),
  failed: t('disputesView.v2.treatyContractFailed', 'The contract was not ended.'),
} : props.item.treaty_act ? {
  how: t('disputesView.v2.treatyHow', 'Who gets the bounty?'),
  why: t('disputesView.v2.heldOrderWhy', 'Why (kept in the order\'s history, which anyone can read)'),
  looked: '',
  paid: props.item.ruled ? asRuled(props.item.ruled)
    : t('disputesView.v2.treatyPaidWhat', 'It is paid now, if a treaty with its network runs. Otherwise this is refused and nothing changes.'),
  notPaid: '',
  end: t('disputesView.v2.endOrder', 'End the order'),
  done: t('disputesView.v2.treatyDone', 'The order has ended'),
  failed: t('disputesView.v2.treatyFailed', 'The order was not ended.'),
} : props.item.guild_order_id ? {
  how: t('disputesView.v2.heldOrderHow', 'How did it end? Look at the worker\'s account first.'),
  why: t('disputesView.v2.heldOrderWhy', 'Why (kept in the order\'s history, which anyone can read)'),
  looked: t('disputesView.v2.heldOrderChecked', 'I have looked at the worker\'s account on its own registry.'),
  paid: t('disputesView.v2.heldOrderPaidWhat', 'The worker has the units. The order is settled, and nothing more goes to the worker.'),
  notPaid: t('disputesView.v2.heldOrderNotPaidWhat', 'The worker has none of them. They go back to the escrow from the account they were sent through, and the order can be split.'),
  end: t('disputesView.v2.endPayout', 'End the payout'),
  done: t('disputesView.v2.heldOrderDone', 'The payout has ended'),
  failed: t('disputesView.v2.heldOrderFailed', 'The payout was not ended.'),
} : {
  how: t('disputesView.v2.heldHow', 'How did it end? Look at the provider\'s account first.'),
  why: t('disputesView.v2.heldWhy', 'Why (kept in the contract\'s history, where its parties read it)'),
  looked: t('disputesView.v2.heldChecked', 'I have looked at the provider\'s account on its own registry.'),
  paid: t('disputesView.v2.heldPaidWhat', 'The provider has the units. The milestone is released, and nothing more goes to the provider.'),
  notPaid: t('disputesView.v2.heldNotPaidWhat', 'The provider has none of them. They go from the client back to the escrow, and the milestone can be released again.'),
  end: t('disputesView.v2.endRelease', 'End the release'),
  done: t('disputesView.v2.heldDone', 'The release has ended'),
  failed: t('disputesView.v2.heldFailed', 'The release was not ended.'),
})
const ofContract = computed(() => props.item.treaty_act === 'contracts')
const options = computed(() => [
  { value: 'returned' as HeldEnding, label: ofContract.value ? t('disputesView.v2.treatyContractReturned', 'The client.') : t('disputesView.v2.treatyReturned', 'The poster.'),
    what: ofContract.value ? t('disputesView.v2.treatyContractReturnedWhat', 'All that is left in the contract\'s escrow goes back. The provider gets nothing more.')
      : t('disputesView.v2.treatyReturnedWhat', 'The whole bounty goes back. The worker gets nothing.') },
  { value: 'paid' as HeldEnding, label: ofContract.value ? t('disputesView.v2.treatyContractPaid', 'The provider.') : props.item.treaty_act ? t('disputesView.v2.treatyPaid', 'The worker.') : t('disputesView.v2.heldPaid', 'Paid.'), what: words.value.paid },
  { value: 'not_paid' as HeldEnding, label: t('disputesView.v2.heldNotPaid', 'Not paid.'), what: words.value.notPaid },
].filter((o) => props.item.endings?.includes(o.value)))

async function end() {
  if (!ready.value) return
  busy.value = true
  said.value = ''
  const order = props.item.guild_order_id
  const how = [ending.value as HeldEnding, reason.value.trim(), checked.value] as const
  try {
    const records = props.item.treaty_act ? (await disputesApi.endTreatyWork(props.item.treaty_act, String(props.item.id), how[0], how[1]), '')
      : (order ? await disputesApi.endHeldPayout(order, ...how)
        : await disputesApi.endHeldRelease(String(props.item.contract_ref), Number(props.item.seq), ...how)).records
    useUIStore().showSuccess(words.value.done, records)
    emit('done')
  } catch (e: any) {
    unsettled.value = serverRefusal(e).error === 'held_release_unchecked'
    checked.value = false
    said.value = refusalMessage(e, words.value.failed)
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.dsp-held { display: flex; flex-direction: column; gap: 10px; border-top: 1px solid var(--drc-line, rgba(255, 255, 255, .12)); padding-top: 10px; }
.dsp-held__choices { border: 0; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 6px; }
.dsp-held__choices legend { margin-bottom: 4px; }
.dsp-held__choice { display: flex; gap: 8px; align-items: baseline; cursor: pointer; }
.dsp-held__why { display: flex; flex-direction: column; gap: 6px; }
.dsp-held__why textarea { width: 100%; }
.dsp-held__said { margin: 0; color: var(--drc-red, #f87171); }
.dsp-held__foot { display: flex; justify-content: flex-end; gap: 8px; }
</style>
