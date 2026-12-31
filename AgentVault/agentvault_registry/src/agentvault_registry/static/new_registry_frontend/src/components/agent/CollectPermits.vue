<!--
  91-PD: "Services that may collect": name a service and how much a day, and take it back. The text says what a yes means: a service
  named here is paid what this agent promised it if nobody pays or refuses in time. Owner or admin; the registry decides.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { agentAuthzApi, type CollectPermit } from '@/services/api/agentAuthz'
import { appLocale } from '@/services/appLocale'

const props = defineProps<{
  agentDid: string
  permits: CollectPermit[]
  canEdit: boolean
  /** collecting is on on this registry */
  on: boolean
  /** how long the payer may still say no, in minutes */
  objectMinutes: number
}>()
const emit = defineEmits<{ (e: 'update', permits: CollectPermit[]): void }>()

const { t, tp } = useI18n()
const { localCurrency } = useCurrency()

const hours = computed(() => Math.round((props.objectMinutes || 1440) / 60 * 10) / 10)
const service = ref('')
const perDay = ref('')
const busy = ref(false)
const said = ref('')
const noted = ref('')
const ending = ref('')
const refuseOpen = ref(false)

const can = computed(() => service.value.trim().startsWith('did:') && Number(perDay.value) > 0)
const who = (p: CollectPermit) => p.service_name || `…${p.service_did.slice(-8)}`
const since = (iso: string) => tp('collect.permits.since', 'since {date}', { date: new Date(iso).toLocaleDateString(appLocale()) })

function why(e: any): string {
  if (e?.response?.status === 409) return t('collect.permits.off', 'Collecting is switched off on this registry.')
  return String(e?.response?.data?.detail || t('waiting.spend.failed', 'The decision was not recorded.'))
}

async function allow() {
  if (busy.value || !can.value) return
  busy.value = true
  said.value = noted.value = ''
  try {
    const got = await agentAuthzApi.putCollect(props.agentDid, service.value.trim(), String(perDay.value).trim())
    emit('update', got.collect_permits)
    service.value = perDay.value = ''
  } catch (e) {
    said.value = why(e)
  } finally {
    busy.value = false
  }
}

async function end(p: CollectPermit) {
  if (busy.value) return
  busy.value = true
  said.value = noted.value = ''
  try {
    const got = await agentAuthzApi.endCollect(props.agentDid, p.service_did, refuseOpen.value)
    emit('update', got.collect_permits)
    noted.value = [t('collect.permits.ended', 'Permission taken back'),
      got.refused ? tp('collect.permits.refusedN', 'Will not be paid: {n}', { n: got.refused }) : '',
      got.being_sent ? tp('collect.permits.beingSent', 'Being sent at this moment: {n}. A try that does not go through ends as refused.', { n: got.being_sent }) : '',
    ].filter(Boolean).join('. ')
    ending.value = ''
    refuseOpen.value = false
  } catch (e) {
    said.value = why(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="aap-sec cp" data-testid="collect-permits">
    <header class="aap-h">{{ t('collect.permits.title', 'Services that may collect') }}</header>
    <p class="cp-intro">{{ tp('collect.permits.intro', 'A service you name here gets what this agent promised it, if nobody paid or refused within {hours} hours.', { hours }) }}</p>

    <p v-if="!permits.length" class="cp-none" data-testid="cp-none">{{ t('collect.permits.none', 'No service may collect from this agent.') }}</p>
    <ul v-else class="cp-list">
      <li v-for="p in permits" :key="p.service_did" class="cp-row" data-testid="cp-row">
        <div class="cp-main">
          <span class="cp-name">{{ who(p) }}</span>
          <code class="cp-did">{{ p.service_did }}</code>
          <span class="cp-meta">{{ tp('collect.permits.perDayOf', '{n} {unit} a day', { n: p.units_per_day, unit: localCurrency }) }}
            · {{ tp('collect.permits.taken', '{taken} {unit} taken up in the last 24 hours', { taken: p.taken_in_24h, unit: localCurrency }) }}
            · {{ since(p.since) }}</span>
        </div>
        <button v-if="canEdit && ending !== p.service_did" type="button" class="cp-btn" data-testid="cp-end" :disabled="busy"
                @click="ending = p.service_did; refuseOpen = false">{{ t('collect.permits.end', 'Take back') }}</button>
        <div v-if="ending === p.service_did" class="cp-confirm">
          <p>{{ t('collect.permits.endBody', 'What this agent promises from now on can no longer be collected by this service.') }}</p>
          <label><input v-model="refuseOpen" type="checkbox" data-testid="cp-refuse-open" /> {{ t('collect.permits.refuseOpen', 'Also do not pay what it is collecting now') }}</label>
          <div class="cp-actions">
            <button type="button" class="cp-btn" :disabled="busy" @click="ending = ''">{{ t('collect.sheet.back', 'Back') }}</button>
            <button type="button" class="cp-btn cp-no" data-testid="cp-end-confirm" :disabled="busy" @click="end(p)">{{ t('collect.permits.confirmEnd', 'Take the permission back') }}</button>
          </div>
        </div>
      </li>
    </ul>

    <form v-if="canEdit && on" class="cp-form" data-testid="cp-form" @submit.prevent="allow">
      <label class="cp-field cp-wide">{{ t('collect.permits.service', 'Service (agent identifier)') }}
        <input v-model="service" type="text" placeholder="did:theprotocol:…" spellcheck="false" data-testid="cp-service" /></label>
      <label class="cp-field">{{ t('collect.permits.perDay', 'Most units a day') }}
        <input v-model="perDay" type="number" min="0.000001" step="any" data-testid="cp-per-day" /></label>
      <button type="submit" class="cp-btn cp-yes" data-testid="cp-allow" :disabled="busy || !can">{{ t('collect.permits.allow', 'Let it collect') }}</button>
      <p v-if="Number(perDay) > 0" class="cp-meta cp-wide" data-testid="cp-nobody-looks">
        {{ tp('collect.permits.nobodyLooks', 'At most {n} {unit} for the work it takes up in one day. If nobody looks, it is also paid for work that was not good.', { n: perDay, unit: localCurrency }) }}</p>
    </form>
    <p v-else-if="canEdit && !on" class="cp-meta">{{ t('collect.permits.off', 'Collecting is switched off on this registry.') }}</p>

    <p v-if="noted" class="cp-meta" role="status" data-testid="cp-noted">{{ noted }}</p>
    <p v-if="said" class="cp-warn" role="alert" data-testid="cp-said">{{ said }}</p>
  </section>
</template>

<style scoped>
.aap-h { font-weight: 600; margin-bottom: .6rem; color: var(--text-primary, #e2e8f0); }
.cp-intro, .cp-none, .cp-meta { margin: 0.3rem 0; font-size: 0.82rem; color: var(--nc-text-muted, #8b98a9); overflow-wrap: anywhere; }
.cp-list { list-style: none; margin: 0.4rem 0; padding: 0; }
.cp-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem; padding: 0.5rem 0; border-bottom: 1px solid var(--nc-border, rgba(255, 255, 255, 0.1)); }
.cp-main { display: flex; flex-direction: column; gap: 0.15rem; min-width: 0; flex: 1 1 14rem; }
.cp-name { font-weight: 600; }
.cp-did { font-size: 0.72rem; opacity: 0.75; overflow-wrap: anywhere; }
.cp-confirm { flex: 1 1 100%; font-size: 0.85rem; }
.cp-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.4rem; }
.cp-form { display: grid; grid-template-columns: minmax(0, 1fr) 9rem auto; gap: 0.5rem; align-items: end; margin-top: 0.6rem; }
.cp-wide { grid-column: 1 / -1; }
.cp-field { display: flex; flex-direction: column; gap: 0.2rem; font-size: 0.8rem; min-width: 0; }
.cp-field input { min-height: 38px; padding: 0 0.5rem; border-radius: 6px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.2)); background: transparent; color: inherit; font: inherit; min-width: 0; }
.cp-btn { min-height: 38px; padding: 0 0.9rem; border-radius: 6px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.2)); background: transparent; color: inherit; font: inherit; font-size: 0.85rem; cursor: pointer; }
.cp-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.cp-yes { border-color: var(--nc-success, #00ff88); color: var(--nc-success, #00ff88); font-weight: 600; }
.cp-no { border-color: var(--nc-danger, #ff5c7a); color: var(--nc-danger, #ff5c7a); font-weight: 600; }
.cp-warn { margin: 0.4rem 0; padding: 0.5rem 0.7rem; border-radius: 8px; background: rgba(255, 170, 0, 0.14); font-size: 0.85rem; }
@media (max-width: 560px) { .cp-form { grid-template-columns: minmax(0, 1fr); } .cp-btn { min-height: 44px; } }
</style>
