<template>
  <section v-if="error || done || (list && list.count > 0)" class="otp" data-testid="otp-root">
    <div class="otp-head">
      <h3 class="otp-title">{{ t('openTransfers.title') }}</h3>
      <span v-if="list" class="otp-count">{{ list.count }}</span>
    </div>
    <p class="otp-lede">{{ t('openTransfers.lede') }}</p>
    <p v-if="done" class="otp-done" role="status" data-testid="otp-done">{{ done }}</p>
    <div v-if="error" class="otp-error" data-testid="otp-error">
      <span>{{ t('openTransfers.failed') }}</span>
      <button type="button" class="otp-btn" data-testid="otp-retry" @click="load">{{ t('openTransfers.retry') }}</button>
    </div>
    <ul v-else-if="list" class="otp-list">
      <li v-for="r in list.rows" :key="r.transfer_id" class="otp-row" :data-testid="`otp-row-${r.transfer_id}`">
        <div class="otp-line">
          <strong class="otp-amount">{{ r.amount ? `${r.amount} ${localCurrency}` : '?' }}</strong>
          <span class="otp-said">{{ t(SAID[r.said ?? ''] ?? 'openTransfers.saidNotKnown') }}</span>
        </div>
        <dl class="otp-facts">
          <dt>{{ t('openTransfers.sent') }}</dt><dd>{{ when(r.sent_at) }}</dd>
          <dt>{{ t('openTransfers.from') }}</dt><dd><code>{{ r.payer_did }}</code></dd>
          <dt>{{ t('openTransfers.to') }}</dt><dd><code>{{ r.receiver_did ?? '?' }}</code></dd>
          <dt>{{ t('openTransfers.asked') }}</dt><dd>{{ when(r.asked_at) }}</dd>
          <dt>{{ t('openTransfers.transfer') }}</dt><dd><code>{{ r.transfer_id }}</code></dd>
        </dl>
        <!-- 90-HL, 91-SI: only a send to another network can be given back by hand; a payment inside this network and an exchange
             between two units are ended by the registry itself from what its ledgers say -->
        <template v-if="r.said !== 'arrived_unrecorded' && (r.rail ?? '2pc') === '2pc'">
          <button v-if="open !== r.transfer_id" type="button" class="otp-btn otp-act" :disabled="busy" :data-testid="`otp-return-${r.transfer_id}`"
                  @click="ask(r.transfer_id)">{{ t('openTransfers.returnOpen') }}</button>
          <form v-else class="otp-form" :data-testid="`otp-form-${r.transfer_id}`" @submit.prevent="giveBack(r.transfer_id)">
            <p class="otp-explain">{{ t('openTransfers.returnExplain') }}</p>
            <label class="otp-label">{{ t('openTransfers.returnReason') }}
              <input v-model="reason" type="text" maxlength="300" :disabled="busy" data-testid="otp-reason" /></label>
            <div class="otp-buttons">
              <button type="submit" class="otp-btn otp-act" :disabled="busy" data-testid="otp-confirm">{{ busy ? t('common.loading') : t('openTransfers.returnConfirm') }}</button>
              <button type="button" class="otp-btn" :disabled="busy" data-testid="otp-cancel" @click="open = null">{{ t('common.cancel') }}</button>
            </div>
          </form>
          <p v-if="refusal && refusal.id === r.transfer_id" class="otp-refusal" role="alert" data-testid="otp-refusal">{{ refusal.text }}</p>
        </template>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
/**
 * 90-HS: the sends of THIS registry whose end nobody knows for more than an hour. Shown only when there is one (or when the list
 * cannot be read, or after an act here). The registry's job keeps asking its ledger; the one act is to have a send's units given back
 * where the other network will never credit it.
 */
import { onMounted, ref } from 'vue'
import { useCurrency } from '@/composables/useCurrency'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { openTransfersAdminService, returnRefusalOf, type OpenTransferList, type ReturnRefusal } from '@/services/api/openTransfersAdmin'

const { t } = useI18n()
const { localCurrency } = useCurrency()       // a two-phase send moves the registry's own unit
const list = ref<OpenTransferList | null>(null)
const error = ref(false)
const open = ref<string | null>(null)                              // the row whose form is open
const reason = ref('')
const busy = ref(false)
const done = ref('')                                               // what the last act did; it stays when its row has gone
const refusal = ref<{ id: string, text: string } | null>(null)

const SAID: Record<string, string> = {
  arrived_unrecorded: 'openTransfers.saidUnrecorded', other_move: 'openTransfers.saidOtherMove',
}

const REFUSALS: Record<ReturnRefusal, string> = {
  not_open: 'openTransfers.notOpen', no_word: 'openTransfers.noWord', not_known: 'openTransfers.notKnown', refused: 'openTransfers.refused',
}

function ask(id: string) {
  open.value = id; reason.value = ''; refusal.value = null; done.value = ''
}

async function giveBack(id: string) {
  const why = reason.value.split(/\s+/).filter(Boolean).join(' ')
  if (why.length < 3) {
    refusal.value = { id, text: t('openTransfers.returnReasonShort') }
    return
  }
  busy.value = true; refusal.value = null
  try {
    const outcome = await openTransfersAdminService.giveBack(id, why)
    done.value = t(outcome === 'returned' ? 'openTransfers.returnedDone' : 'openTransfers.arrivedDone')
    open.value = null
    await load()
  } catch (e) {
    refusal.value = { id, text: t(REFUSALS[returnRefusalOf(e)]) }
  } finally { busy.value = false }
}

function when(iso: string | null): string {
  if (!iso) return '?'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '?' : d.toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'short' })
}

async function load() {
  error.value = false
  try {
    list.value = await openTransfersAdminService.list()
  } catch {
    list.value = null
    error.value = true
  }
}

onMounted(load)
</script>

<style scoped>
.otp { display: flex; flex-direction: column; gap: 0.6rem; margin-bottom: 1.25rem; border: 1px solid rgba(245, 158, 11, 0.35); background: rgba(245, 158, 11, 0.05); border-radius: 0.75rem; padding: 0.9rem 1rem; }
.otp-head { display: flex; align-items: center; gap: 0.6rem; }
.otp-title { margin: 0; font-size: 0.95rem; font-weight: 700; color: #fcd34d; }
.otp-count { font-size: 0.75rem; font-weight: 700; color: #111827; background: #fbbf24; border-radius: 999px; padding: 0.05rem 0.55rem; }
.otp-lede { margin: 0; font-size: 0.8rem; color: #d1d5db; line-height: 1.45; }
.otp-error { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; font-size: 0.8rem; color: #fca5a5; }
.otp-done { margin: 0; font-size: 0.82rem; color: #86efac; }
.otp-act { margin-top: 0.5rem; }
.otp-form { display: flex; flex-direction: column; gap: 0.5rem; margin-top: 0.5rem; }
.otp-explain { margin: 0; font-size: 0.78rem; color: #d1d5db; line-height: 1.45; }
.otp-label { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.75rem; color: #9ca3af; }
.otp-label input { font: inherit; font-size: 0.82rem; min-height: 2.25rem; padding: 0.35rem 0.6rem; border-radius: 0.4rem; border: 1px solid rgba(255, 255, 255, 0.18); background: rgba(0, 0, 0, 0.25); color: #f3f4f6; }
.otp-buttons { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.otp-buttons .otp-act { margin-top: 0; }
.otp-refusal { margin: 0.4rem 0 0; font-size: 0.78rem; color: #fca5a5; }
.otp-btn:disabled { opacity: 0.6; cursor: default; }
.otp-btn { font: inherit; font-size: 0.8rem; min-height: 2.25rem; padding: 0.35rem 0.8rem; border-radius: 0.4rem; border: 1px solid rgba(255, 255, 255, 0.18); background: transparent; color: #e5e7eb; cursor: pointer; }
.otp-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.6rem; }
.otp-row { border-top: 1px solid rgba(255, 255, 255, 0.08); padding-top: 0.6rem; }
.otp-line { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: baseline; }
.otp-amount { font-size: 1rem; color: #f9fafb; }
.otp-said { font-size: 0.78rem; color: #fcd34d; }
.otp-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 0.1rem 0.75rem; margin: 0.35rem 0 0; font-size: 0.75rem; }
.otp-facts dt { color: #9ca3af; }
.otp-facts dd { margin: 0; color: #d1d5db; overflow-wrap: anywhere; }
</style>
