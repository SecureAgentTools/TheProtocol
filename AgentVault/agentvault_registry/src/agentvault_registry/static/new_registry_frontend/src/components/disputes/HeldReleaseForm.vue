<template>
  <!-- V0686 86-DS: a release to another registry that stopped without a clear answer is held, and an administrator ends it. The registry
       asks its records first; what it answers when they contradict the ending is shown here, and nothing has changed then. Where they settle
       nothing it names what may have carried the units, and the ending is made once the administrator says that they have looked. -->
  <form class="dsp-held" data-testid="held-release" @submit.prevent="end">
    <fieldset class="dsp-held__choices" :disabled="busy">
      <legend>{{ t('disputesView.v2.heldHow', 'How did it end? Look at the provider\'s account first.') }}</legend>
      <label v-for="o in options" :key="o.value" class="dsp-held__choice" :data-ending="o.value">
        <input v-model="ending" type="radio" :name="`held-${item.id}`" :value="o.value" />
        <span><strong>{{ o.label }}</strong> {{ o.what }}</span>
      </label>
    </fieldset>
    <label class="dsp-held__why">
      <span>{{ t('disputesView.v2.heldWhy', 'Why (kept in the contract\'s history, where its parties read it)') }}</span>
      <textarea v-model="reason" rows="2" maxlength="300" :disabled="busy" data-testid="held-release-reason" />
    </label>
    <p v-if="said" class="dsp-held__said" role="alert" data-testid="held-release-said">{{ said }}</p>
    <label v-if="unsettled" class="dsp-held__choice">
      <input v-model="checked" type="checkbox" :disabled="busy" data-testid="held-release-checked" />
      <span>{{ t('disputesView.v2.heldChecked', 'I have looked at the provider\'s account on its own registry.') }}</span>
    </label>
    <footer class="dsp-held__foot">
      <button type="button" class="tp-btn tp-btn--ghost" :disabled="busy" @click="emit('cancel')">{{ t('disputesView.rulingModal.cancel', 'Cancel') }}</button>
      <button type="submit" class="tp-btn tp-btn--success" :disabled="!ready" data-testid="held-release-confirm">
        {{ busy ? t('disputesView.v2.heldBusy', 'Asking the records…') : t('disputesView.v2.endRelease', 'End the release') }}
      </button>
    </footer>
  </form>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useUIStore } from '@/stores/ui'
import { disputesApi, type HeldEnding, type QueueItem } from '@/services/api/disputes'
import { refusalMessage, serverRefusal } from '@/services/api/refusal'

const props = defineProps<{ item: QueueItem }>()
const emit = defineEmits<{ (e: 'done'): void; (e: 'cancel'): void }>()
const { t } = useI18n()

const ending = ref<HeldEnding | ''>('')
const reason = ref('')
const said = ref('')
const busy = ref(false)
const unsettled = ref(false)      // no record settles whether the provider has the units
const checked = ref(false)
const ready = computed(() => !!ending.value && reason.value.trim().length >= 3 && !busy.value && (!unsettled.value || checked.value))
watch(ending, () => { checked.value = false })
const options = computed(() => [
  { value: 'paid' as HeldEnding, label: t('disputesView.v2.heldPaid', 'Paid.'),
    what: t('disputesView.v2.heldPaidWhat', 'The provider has the units. The milestone is released, and nothing more goes to the provider.') },
  { value: 'not_paid' as HeldEnding, label: t('disputesView.v2.heldNotPaid', 'Not paid.'),
    what: t('disputesView.v2.heldNotPaidWhat', 'The provider has none of them. They go from the client back to the escrow, and the milestone can be released again.') },
].filter((o) => props.item.endings?.includes(o.value)))

async function end() {
  if (!ready.value) return
  busy.value = true
  said.value = ''
  try {
    const out = await disputesApi.endHeldRelease(String(props.item.contract_ref), Number(props.item.seq), ending.value as HeldEnding, reason.value.trim(), checked.value)
    useUIStore().showSuccess(t('disputesView.v2.heldDone', 'The release has ended'), out.records)
    emit('done')
  } catch (e: any) {
    unsettled.value = serverRefusal(e).error === 'held_release_unchecked'
    checked.value = false
    said.value = refusalMessage(e, t('disputesView.v2.heldFailed', 'The release was not ended.'))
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
