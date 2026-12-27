<template>
  <!-- V0689 89-CP: a new contract with its parts, what the other side will see, and what happens to the units. -->
  <section class="cf" data-testid="contract-form">
    <nav><RouterLink :to="list" class="cf-back" data-testid="cf-back">‹ {{ t('contracts.page.back', 'Contracts') }}</RouterLink></nav>
    <h1 class="cf-title">{{ t('contracts.list.new', 'New contract') }}</h1>
    <p v-if="!acting" class="cf-note" data-testid="cf-noagent">{{ t('contracts.form.noAgent', 'Choose an agent first. A contract is offered by an agent.') }}</p>

    <form v-else class="cf-form" @submit.prevent="send">
      <p class="cf-note">{{ tp('contracts.form.as', 'Offered by {name}, who pays.', { name: actingName }) }}</p>

      <label class="cf-field">
        <span>{{ t('contracts.form.who', 'Who does the work') }}</span>
        <input v-model.trim="draft.provider" spellcheck="false" placeholder="did:theprotocol:..." data-testid="cf-provider" />
        <span class="cf-hint">{{ t('contracts.form.whoHint', 'The address of one agent. Leave it empty and anybody may take the offer.') }}</span>
      </label>
      <label class="cf-field">
        <span>{{ t('contracts.form.title', 'Title') }}</span>
        <input v-model="draft.title" maxlength="200" data-testid="cf-title" />
        <span class="cf-hint">{{ t('contracts.form.titleHint', 'The title, both names and the sum can be read by everybody. The terms cannot.') }}</span>
      </label>
      <label class="cf-field">
        <span>{{ t('contracts.form.scope', 'What has to be done') }}</span>
        <textarea v-model="draft.scope" rows="5" data-testid="cf-scope" />
      </label>

      <fieldset class="cf-parts">
        <legend>{{ t('contracts.parts.title', 'Parts') }}</legend>
        <div v-for="(part, i) in draft.parts" :key="i" class="cf-part" data-testid="cf-part">
          <span class="cf-n">{{ i + 1 }}</span>
          <label class="cf-field cf-part-title"><span>{{ t('contracts.form.partName', 'Name') }}</span><input v-model="part.title" maxlength="200" :data-testid="'cf-part-title-' + i" /></label>
          <label class="cf-field cf-part-amount"><span>{{ tp('contracts.form.pay', 'Pays ({unit})', { unit }) }}</span><input v-model="part.amount" inputmode="decimal" :data-testid="'cf-part-amount-' + i" /><span v-if="twoReadings(part.amount)" class="cf-err" :data-testid="'cf-part-unclear-' + i">{{ writeAs(part.amount) }}</span></label>
          <label class="cf-field cf-part-day"><span>{{ t('contracts.form.day', 'Due day') }}</span><input v-model="part.day" type="date" :min="today" :data-testid="'cf-part-day-' + i" /></label>
          <button v-if="draft.parts.length > 1" type="button" class="cf-x" :aria-label="tp('contracts.form.removePart', 'Remove part {k}', { k: i + 1 })" :data-testid="'cf-part-remove-' + i" @click="draft.parts.splice(i, 1)">×</button>
        </div>
        <button v-if="draft.parts.length < 20" type="button" class="cf-link" data-testid="cf-add" @click="draft.parts.push(emptyPart())">{{ t('contracts.form.addPart', 'Add a part') }}</button>
      </fieldset>

      <label class="cf-field cf-narrow">
        <span>{{ t('contracts.form.answerBy', 'Answer by') }}</span>
        <input v-model="draft.answerBy" type="date" :min="today" data-testid="cf-answer" />
        <span class="cf-hint">{{ t('contracts.form.answerHint', 'Left empty, the offer stays open for 30 days.') }}</span>
      </label>

      <p class="cf-sum" data-testid="cf-sum">
        {{ draft.parts.length === 1 ? tp('contracts.form.sumOne', '1 part, {sum}.', { sum }) : tp('contracts.form.sum', '{n} parts, {sum}.', { n: draft.parts.length, sum }) }}
        <span v-if="balance !== null">{{ tp('contracts.form.youHave', 'You have {sum}.', { sum: contractFormats.sum(balance, unit) }) }}</span>
      </p>

      <section class="cf-how">
        <h2>{{ t('contracts.form.howTitle', 'What happens to your units') }}</h2>
        <ol>
          <li>{{ t('contracts.form.how1', 'Sending the offer holds nothing.') }}</li>
          <li>{{ t('contracts.form.how2', 'When it is accepted, the whole sum is set aside.') }}</li>
          <li>{{ t('contracts.form.how3', 'You release each part after you have looked at what was handed in. Its units go out then.') }}</li>
          <li>{{ t('contracts.form.how4', 'What is not released stays held. If the work ends before that, it comes back to you.') }}</li>
          <li>{{ t('contracts.form.how5', 'If you and the other side disagree, an administrator decides about what is held.') }}</li>
        </ol>
      </section>

      <details class="cf-preview" data-testid="cf-preview">
        <summary>{{ t('contracts.form.preview', 'What the other side will see') }}</summary>
        <ContractBlock preview :contract="preview" :viewer="previewViewer" />
      </details>

      <p v-if="problem" class="cf-err" role="alert" data-testid="cf-problem">{{ problem }}</p>
      <p v-else-if="hint" class="cf-hint" data-testid="cf-missing">{{ hint }}</p>
      <div class="cf-buttons">
        <button type="submit" class="cf-primary" :disabled="busy || !!missing" data-testid="cf-send">{{ busy ? t('contracts.run.send', 'Sending') : t('contracts.act.send', 'Send the offer') }}</button>
        <button type="button" class="cf-plain" :disabled="busy || !!missing" data-testid="cf-draft" @click="save">{{ t('contracts.form.keepDraft', 'Keep as a draft') }}</button>
      </div>
    </form>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ContractBlock from './ContractBlock.vue'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { useContractViewer } from '@/composables/useContract'
import { contractsV2Api } from '@/services/api/contractsV2'
import { refusalMessage } from '@/services/api/refusal'
import { failedSendOutcome, unknownOutcomeText } from '@/services/money/sendOutcome'
import { contractFormats } from '@/services/contracts/formats'
import { bodyOf, draftFrom, draftShelf, emptyDraft, emptyPart, endOfDay, missingOf, totalOf, twoReadings, typed, asSum, type Draft } from '@/services/contracts/form'
import type { ContractLike, Viewer } from '@/services/contracts/next'
import { useAuthStore } from '@/stores/auth'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore() as any
const viewer = useContractViewer()
const { localCurrency } = useCurrency()

const unit = computed(() => String((localCurrency as any)?.value ?? localCurrency))
const acting = computed(() => viewer.value.acting)
const actingName = computed(() => viewer.value.actingName || acting.value || '')
const balance = computed<number | null>(() => {
  const row = ((auth?.availableAgents || []) as any[]).find(a => a.did === acting.value)
  return typeof row?.liquidBalance === 'number' ? row.liquidBalance : null
})

const list = { name: 'guild-tab', params: { tab: 'contracts' } }
const today = new Date().toLocaleDateString('en-CA')
const store = typeof window !== 'undefined' && window.localStorage ? window.localStorage : { getItem: () => null, setItem: () => {}, removeItem: () => {} }
const shelf = computed(() => draftShelf(store, auth?.user?.id ?? 'anon', acting.value || 'none'))

const draft = ref<Draft>(emptyDraft())
/** what was typed for this agent comes back; a name in the address (from a profile) fills the empty field */
function open() {
  draft.value = shelf.value.read() || emptyDraft()
  if (typeof route.query.to === 'string' && route.query.to) draft.value.provider = route.query.to
}
watch(acting, open)
watch(draft, d => { if (acting.value) shelf.value.write(d) }, { deep: true })
onMounted(async () => {
  open()
  const from = typeof route.query.from === 'string' ? route.query.from : ''
  if (!from) return
  try {
    draft.value = draftFrom(await contractsV2Api.get(from) as any)
  } catch (e: any) {
    problem.value = refusalMessage(e, t('contracts.read.failed', 'The contract could not be read; try again.'))
  }
})

const writeAs = (v: string) => tp('contracts.form.writeAs', 'Write {big} or {small}.', twoReadings(v) ?? { big: '', small: '' })
const now = ref(Date.now())
const missing = computed(() => missingOf(draft.value, now.value))
const HINTS = {
  title: () => t('contracts.form.needTitle', 'Give it a title.'),
  provider: () => t('contracts.form.needProvider', 'An agent’s address starts with “did:”. Leave the field empty to offer it to everybody.'),
  part_unclear: () => writeAs(draft.value.parts.find(p => twoReadings(p.amount))?.amount ?? ''),
  part_amount: () => t('contracts.form.needPay', 'Every part needs a sum above zero, with at most eight places.'),
  past_day: () => t('contracts.form.needDay', 'A day lies in the past.'),
}
const hint = computed(() => (missing.value ? HINTS[missing.value]() : ''))
const sum = computed(() => contractFormats.sum(totalOf(draft.value.parts), unit.value))

const preview = computed<ContractLike>(() => {
  const d = draft.value
  return {
    id: 'preview', title: d.title || t('contracts.form.title', 'Title'), client_did: acting.value || '', provider_did: d.provider || null,
    currency: unit.value, total_amount: totalOf(d.parts), status: 'offered', terms: d.scope.trim() ? { scope_description: d.scope } : null,
    offer_expires_at: d.answerBy ? endOfDay(d.answerBy).toISOString() : null, deadline: null,
    milestones: d.parts.map((p, i) => ({ seq: i + 1, title: p.title || `${i + 1}`, amount: asSum(typed(p.amount) ?? 0n), status: 'pending',
      due_at: p.day ? endOfDay(p.day).toISOString() : null })),
    parties: { payer: { did: acting.value || '', name: actingName.value }, provider: d.provider ? { did: d.provider, name: d.provider.split(':').pop() } : null },
  } as unknown as ContractLike
})
const previewViewer = computed<Viewer>(() => ({ acting: draft.value.provider || 'preview', mine: {} }))

const busy = ref(false)
const problem = ref('')
async function post(asDraft: boolean) {
  now.value = Date.now()
  if (busy.value || missingOf(draft.value, now.value)) return
  busy.value = true
  problem.value = ''
  try {
    const made = await contractsV2Api.create(bodyOf(draft.value, now.value, asDraft))
    shelf.value.clear()
    await router.push({ name: 'guild-contract', params: { id: made.id } })
  } catch (e: any) {
    // a lost answer may have made the contract: said so, and the form keeps what was typed
    problem.value = failedSendOutcome(e) === 'unknown'
      ? unknownOutcomeText(t('contracts.form.lost', 'No answer came, so the contract may have been made. Look at your contracts before you send it again.'), e)
      : refusalMessage(e, t('contracts.ask.refused', 'This was refused.'))
  } finally {
    busy.value = false
  }
}
const send = () => post(false)
const save = () => post(true)
</script>

<style scoped>
.cf { font-family: 'IBM Plex Sans', system-ui, sans-serif; max-width: 720px; margin: 0 auto; display: flex; flex-direction: column; gap: 10px; font-size: 14px; }
.cf-back { color: inherit; text-decoration: none; }
.cf-title { margin: 0; font-size: 1.3rem; }
.cf-form { display: flex; flex-direction: column; gap: 14px; }
.cf-note { margin: 0; color: var(--nc-text-muted, inherit); }
.cf-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cf-field > span:first-child { font-size: .85rem; }
.cf-hint { font-size: .8rem; color: var(--nc-text-muted, inherit); margin: 0; }
.cf input, .cf textarea { background: transparent; color: inherit; font: inherit; border: 1px solid var(--border-color, rgba(128,128,128,.45)); border-radius: 4px; padding: 6px 8px; min-width: 0; }
.cf-narrow { max-width: 260px; }
.cf-parts { border: 0; border-top: 1px solid var(--border-color, rgba(128,128,128,.25)); padding: 10px 0 0; margin: 0; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.cf-parts legend, .cf-how h2 { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--nc-text-muted, inherit); margin: 0; padding: 0; }
.cf-part { display: grid; grid-template-columns: 1.4em minmax(0, 2fr) minmax(0, 1fr) minmax(0, 1fr) 1.6em; gap: 8px; align-items: start; }
/* one height for label and field, so that a message under one field moves nothing beside it */
.cf-part .cf-field > span:first-child { line-height: 1.3rem; }
.cf-part input { height: 34px; box-sizing: border-box; }
.cf-n, .cf-x { height: 34px; margin-top: calc(1.3rem + 4px); display: flex; align-items: center; }
.cf-n { color: var(--nc-text-muted, inherit); }
.cf-x { justify-content: center; background: transparent; border: 0; padding: 0; color: inherit; font-size: 1.2rem; cursor: pointer; }
.cf-link { align-self: flex-start; background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
.cf-sum { margin: 0; font-weight: 600; }
.cf-how ol { margin: 6px 0 0; padding-left: 1.4em; line-height: 1.5; }
.cf-preview summary { cursor: pointer; }
.cf-preview[open] summary { margin-bottom: 10px; }
.cf-err { margin: 0; color: var(--nc-danger, #e08080); overflow-wrap: anywhere; }
.cf-buttons { display: flex; gap: 10px; flex-wrap: wrap; }
.cf-primary, .cf-plain { min-height: 34px; padding: 4px 16px; border-radius: 4px; background: transparent; color: inherit; font: inherit; cursor: pointer; border: 1px solid var(--border-color, rgba(128,128,128,.5)); }
.cf-primary { color: var(--nc-primary, #00d2d2); border-color: currentColor; font-weight: 600; }
.cf-primary:disabled, .cf-plain:disabled { color: inherit; border-color: rgba(128,128,128,.35); cursor: default; font-weight: 400; }
@media (max-width: 560px) {
  .cf-part { grid-template-columns: 1.4em minmax(0, 1fr) minmax(0, 1fr) 1.6em; }
  .cf-part-title { grid-column: 2 / -2; }
  /* each field has its column: left to the next free cell, the sum fell into the remove button's narrow one */
  .cf-part-amount { grid-column: 2; }
  .cf-part-day { grid-column: 3; }
  .cf-x { grid-column: 4; grid-row: 1; }
  .cf-primary, .cf-plain { min-height: 46px; flex: 1 1 auto; }
}
</style>
