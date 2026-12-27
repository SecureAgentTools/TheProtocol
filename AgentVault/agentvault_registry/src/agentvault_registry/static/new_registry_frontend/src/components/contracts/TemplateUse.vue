<template>
  <!-- V0689 89-CP: a template shows its terms and its own form before it is used; a paid one is bought first, by its own button -->
  <BaseModal :show="true" :title="tp('contracts.tpl.useTitle', 'Use “{title}”', { title: template.title })" @update:show="emit('close')">
    <div class="tu" data-testid="tpl-use">
      <p v-if="state === 'loading'" class="tu-note" role="status">{{ t('contracts.tpl.reading', 'Reading the template…') }}</p>
      <div v-else-if="state === 'failed'" class="tu-note" role="alert">
        <p>{{ said || t('contracts.tpl.readFailed', 'The template could not be read; try again.') }}</p>
        <button type="button" class="tu-btn" data-testid="tpl-use-retry" @click="load">{{ t('contracts.ask.lookAgain', 'Look again') }}</button>
      </div>
      <p v-else-if="state === 'none'" class="tu-note">{{ t('contracts.tpl.noVersion', 'This template has no published version yet.') }}</p>

      <template v-else-if="state === 'buy'">
        <p>{{ template.summary }}</p>
        <p class="tu-note">{{ t('contracts.tpl.buyNote', 'Its terms can be read after buying it. The units go to its author now, and buying again costs nothing.') }}</p>
        <p v-if="said" class="tu-err" role="alert">{{ said }}</p>
        <button type="button" class="tu-btn tu-main" :disabled="busy" data-testid="tpl-use-buy" @click="buy">
          {{ tp('contracts.tpl.buy', 'Buy it for {price}', { price: price }) }}
        </button>
      </template>

      <form v-else class="tu-form" @submit.prevent="offer">
        <section v-if="fixed.length || stages.length" data-testid="tpl-use-agreed">
          <h3 class="tu-h">{{ t('contracts.tpl.agreed', 'What both sides agree to') }}</h3>
          <dl class="tu-terms">
            <template v-for="f in fixed" :key="f.name">
              <dt>{{ f.name }}</dt>
              <dd>{{ f.value }}</dd>
            </template>
          </dl>
          <ol v-if="stages.length" class="tu-stages">
            <li v-for="(m, i) in stages" :key="i">{{ stageLine(m, i) }}</li>
          </ol>
        </section>

        <section v-if="fields.length" data-testid="tpl-use-fields">
          <h3 class="tu-h">{{ t('contracts.tpl.youFill', 'What you fill in') }}</h3>
          <label v-for="f in fields" :key="f.name" class="tu-field" :class="{ 'tu-check': f.kind === 'yesno' }">
            <span>{{ f.label }}<template v-if="f.required && f.kind !== 'yesno'"> *</template></span>
            <input v-if="f.kind === 'yesno'" type="checkbox" :checked="values[f.name] === true" :data-testid="'tpl-f-' + f.name"
              @change="values[f.name] = ($event.target as HTMLInputElement).checked" />
            <select v-else-if="f.kind === 'choice'" v-model="values[f.name]" :data-testid="'tpl-f-' + f.name">
              <option value="">{{ t('contracts.tpl.choose', 'Choose') }}</option>
              <option v-for="c in f.choices" :key="String(c)" :value="String(c)">{{ c }}</option>
            </select>
            <textarea v-else-if="f.kind === 'long' || f.kind === 'lines' || f.kind === 'json'" v-model="values[f.name]" rows="3"
              :data-testid="'tpl-f-' + f.name"></textarea>
            <input v-else v-model="values[f.name]" :type="f.kind === 'date' ? 'date' : 'text'"
              :inputmode="f.kind === 'number' ? 'decimal' : f.kind === 'integer' ? 'numeric' : undefined" :data-testid="'tpl-f-' + f.name" />
            <small v-if="f.help" class="tu-note">{{ f.help }}</small>
            <small v-if="f.kind === 'lines'" class="tu-note">{{ t('contracts.tpl.onePerLine', 'One per line.') }}</small>
          </label>
        </section>

        <label class="tu-field">
          <span>{{ tp('contracts.tpl.sum', 'Sum ({unit})', { unit: ccy }) }} *</span>
          <input v-model="sum" inputmode="decimal" data-testid="tpl-use-sum" />
        </label>
        <label class="tu-field">
          <span>{{ t('contracts.form.who', 'Who does the work') }}</span>
          <input v-model="provider" placeholder="did:theprotocol:…" data-testid="tpl-use-provider" />
          <small class="tu-note">{{ t('contracts.form.whoHint', 'The address of one agent. Leave it empty and anybody may take the offer.') }}</small>
        </label>
        <p class="tu-note">{{ t('contracts.form.how1', 'Sending the offer holds nothing.') }} {{ t('contracts.form.how2', 'When it is accepted, the whole sum is set aside.') }}</p>

        <p v-if="hint" class="tu-note" data-testid="tpl-use-hint">{{ hint }}</p>
        <p v-if="said" class="tu-err" role="alert" data-testid="tpl-use-said">{{ said }}</p>
        <div class="tu-buttons">
          <button type="submit" class="tu-btn tu-main" :disabled="busy || !!hint" data-testid="tpl-use-offer">{{ t('contracts.tpl.offer', 'Offer the contract') }}</button>
          <button type="button" class="tu-btn" @click="emit('close')">{{ t('contracts.ask.back', 'Back') }}</button>
        </div>
      </form>
    </div>
  </BaseModal>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import { useI18n } from '@/composables/useI18n'
import { contractsV2Api, type ContractTemplate } from '@/services/api/contractsV2'
import { refusalMessage } from '@/services/api/refusal'
import { failedSendOutcome, unknownOutcomeText } from '@/services/money/sendOutcome'
import { asSum, oneReading, twoReadings, units } from '@/services/contracts/form'
import { fieldsOf, fixedOf, overridesOf, startValues, wrongOf, type Field } from '@/services/contracts/templates'

const props = defineProps<{ template: ContractTemplate; ccy: string; price: string }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'minted', contract: any): void }>()
const { t, tp } = useI18n()

interface Stage { title?: string; amount_pct?: number; due_days?: number }

const state = ref<'loading' | 'failed' | 'none' | 'buy' | 'form'>('loading')
const said = ref('')
const busy = ref(false)
const version = ref<number | null>(null)
const fields = ref<Field[]>([])
const fixed = ref<Array<{ name: string; value: string }>>([])
const stages = ref<Stage[]>([])
const values = reactive<Record<string, any>>({})
const sum = ref('')
const provider = ref('')

async function load() {
  state.value = 'loading'
  said.value = ''
  try {
    const tpl = await contractsV2Api.getTemplate(props.template.id)
    const published = (tpl.versions || []).filter(v => v.published_at)
    const current = published.find(v => v.id === tpl.current_version_id) || published[0]
    if (!current) { state.value = 'none'; return }
    version.value = current.version
    const v: any = await contractsV2Api.getTemplateVersion(props.template.id, current.version)
    fields.value = fieldsOf(v.terms_schema)
    fixed.value = fixedOf(v.terms, fields.value)
    stages.value = Array.isArray(v.milestones) ? v.milestones : []
    Object.assign(values, startValues(fields.value, v.terms))
    // the server writes a sum as a decimal string ("2.0000000000"): only zeros behind a point may go
    const written = String(v.suggested_amount ?? '')
    const suggested = units(written.includes('.') ? written.replace(/0+$/, '').replace(/\.$/, '') : written)
    sum.value = suggested ? oneReading(asSum(suggested)) : ''
    state.value = 'form'
  } catch (e: any) {
    if (e?.response?.status === 402) { state.value = 'buy'; return }
    said.value = refusalMessage(e, '')
    state.value = 'failed'
  }
}
onMounted(load)

async function buy() {
  busy.value = true
  said.value = ''
  try {
    await contractsV2Api.purchaseTemplate(props.template.id)
    await load()
  } catch (e: any) {
    said.value = failedSendOutcome(e) === 'unknown'
      ? unknownOutcomeText(t('contracts.tpl.buyLost', 'No answer came. Press again: it is bought once.'), e)
      : refusalMessage(e, t('contracts.ask.refused', 'This was refused.'))
  } finally {
    busy.value = false
  }
}

const stageLine = (m: Stage, i: number) => {
  const name = m.title || tp('contracts.tpl.stage', 'Part {k}', { k: i + 1 })
  const share = tp('contracts.tpl.share', '{pct} % of the sum', { pct: Number(m.amount_pct || 0) })
  return m.due_days ? tp('contracts.tpl.stageDue', '{part}: {share}, within {days} days', { part: name, share, days: m.due_days }) : `${name}: ${share}`
}

const hint = computed(() => {
  const wrong = wrongOf(fields.value, values)
  if (wrong.empty.length) return tp('contracts.tpl.fillIn', 'Still to fill in: {names}', { names: wrong.empty.join(', ') })
  const writeAs = (two: { big: string; small: string }) => tp('contracts.form.writeAs', 'Write {big} or {small}.', two)
  if (wrong.unclear.length) return `${wrong.unclear[0].label}: ${writeAs(wrong.unclear[0])}`
  if (wrong.unreadable.length) return tp('contracts.tpl.unreadable', 'Check: {names}', { names: wrong.unreadable.join(', ') })
  const two = twoReadings(sum.value)
  if (two) return writeAs(two)
  const n = units(sum.value)
  if (!n || n <= 0n) return t('contracts.tpl.needSum', 'Give a sum above zero.')
  if (provider.value.trim() && !provider.value.trim().startsWith('did:')) return t('contracts.form.needProvider', 'An agent’s address starts with “did:”. Leave the field empty to offer it to everybody.')
  return ''
})

async function offer() {
  if (busy.value || hint.value) return
  busy.value = true
  said.value = ''
  try {
    const body: any = { version: version.value ?? undefined, total_amount: asSum(units(sum.value)!) }
    const overrides = overridesOf(fields.value, values)
    if (Object.keys(overrides).length) body.terms_overrides = overrides
    if (provider.value.trim()) body.provider_did = provider.value.trim()
    emit('minted', await contractsV2Api.instantiateTemplate(props.template.id, body))
  } catch (e: any) {
    said.value = failedSendOutcome(e) === 'unknown'
      ? unknownOutcomeText(t('contracts.form.lost', 'No answer came, so the contract may have been made. Look at your contracts before you send it again.'), e)
      : refusalMessage(e, t('contracts.ask.refused', 'This was refused.'))
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.tu { font-family: 'IBM Plex Sans', system-ui, sans-serif; display: flex; flex-direction: column; gap: 10px; font-size: 14px; }
.tu-form { display: flex; flex-direction: column; gap: 14px; }
.tu-h { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: .72rem; letter-spacing: .08em; text-transform: uppercase; color: var(--nc-text-muted, inherit); margin: 0 0 6px; }
.tu-note { margin: 0; color: var(--nc-text-muted, inherit); }
.tu-terms { display: grid; grid-template-columns: minmax(0, auto) minmax(0, 1fr); gap: 4px 12px; margin: 0; }
.tu-terms dt { color: var(--nc-text-muted, inherit); }
.tu-terms dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
.tu-stages { margin: 8px 0 0; padding-left: 1.4em; line-height: 1.5; }
.tu-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; margin-bottom: 8px; }
.tu-check { flex-direction: row; align-items: center; gap: 8px; flex-wrap: wrap; }
.tu input:not([type='checkbox']), .tu select, .tu textarea { background: transparent; color: inherit; font: inherit; border: 1px solid var(--border-color, rgba(128,128,128,.45)); border-radius: 4px; padding: 6px 8px; min-width: 0; }
.tu select option { color: initial; }
.tu-buttons { display: flex; gap: 10px; flex-wrap: wrap; }
.tu-btn { min-height: 36px; padding: 6px 14px; border-radius: 4px; border: 1px solid var(--border-color, rgba(128,128,128,.45)); background: transparent; color: inherit; font: inherit; cursor: pointer; }
.tu-main { border-color: var(--nc-primary, #00d2d2); color: var(--nc-primary, #00d2d2); }
.tu-btn:disabled { cursor: not-allowed; border-style: dashed; }
.tu-err { margin: 0; color: var(--nc-danger, #e08080); overflow-wrap: anywhere; }
</style>
