<!--
  91-IN A7: the place to decide one spend request, on the phone and the desk: who asks, how much, to whom by name and the end of the
  DID, why it was stopped, how long it is open; "Allow this payment once" and "No". The push opens this sheet. The registry decides who
  may press what: an organization's owner never allows a payment to their own side, and whoever is second hears who was first.
  The sum always stands here, whatever the list hides: it is what is being decided.
-->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { useI18n } from '@/composables/useI18n'
import { agentAuthzApi, type SpendRequest } from '@/services/api/agentAuthz'
import { humanLeft } from '@/services/bridge/attention'
import { noteWaitingAct } from '@/services/waiting/number'
import { appLocale } from '@/services/appLocale'

const props = defineProps<{ id: string }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const { t, tp } = useI18n()

const req = ref<SpendRequest | null>(null)
const failed = ref<'' | 'none' | 'read'>('')
const said = ref('')                 // the registry's own sentence where it refused a press
const busy = ref(false)
const now = ref(Date.now())
let clock: ReturnType<typeof setInterval> | null = null
let reads = 0

async function read() {
  const mine = ++reads
  try {
    const got = await agentAuthzApi.spendRequest(props.id)
    if (mine === reads) { req.value = got; failed.value = '' }
  } catch (e: any) {
    if (mine !== reads) return
    failed.value = e?.response?.status === 404 ? 'none' : 'read'
  }
}

async function decide(allow: boolean) {
  if (busy.value || !req.value) return
  busy.value = true
  said.value = ''
  try {
    if (allow) await agentAuthzApi.approveSpend(req.value.id)
    else await agentAuthzApi.denySpend(req.value.id)
    noteWaitingAct()
  } catch (e: any) {
    said.value = String(e?.response?.data?.detail || t('waiting.spend.failed', 'The decision was not recorded.'))
  } finally {
    await read()              // what the registry holds now is what the sheet shows, also where somebody else was first
    busy.value = false
  }
}

const didEnd = (did: string) => `…${did.slice(-8)}`
const left = computed(() => {
  const ms = req.value ? Date.parse(req.value.expires_at) - now.value : NaN
  return Number.isFinite(ms) && ms > 0 ? tp('waiting.left', '{time} left', { time: humanLeft(ms) || '1m' }) : ''
})
const open = computed(() => req.value?.status === 'pending' && !!left.value)
const who = (as: string) => as === 'maker' ? t('waiting.spend.byMaker', 'the person who made the agent')
  : as === 'organization_owner' ? t('waiting.spend.byOwner', "the organization's owner") : t('waiting.spend.byAdmin', 'an administrator')
const when = (at: string) => new Date(at).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit' })
const outcome = computed(() => {
  const r = req.value
  if (!r || open.value) return ''
  if (r.status === 'approved') return tp('waiting.spend.allowed', 'Allowed. The agent may use it for {n} minutes.', { n: r.usable_for_minutes })
  if (r.status === 'consumed') return t('waiting.spend.used', 'Allowed, and the payment used it.')
  if (r.status === 'denied') return t('waiting.spend.refused', 'Refused. Nothing was paid.')
  return t('waiting.spend.expired', 'The time is up and nothing was paid. The agent can ask again.')
})

watch(() => props.id, () => { req.value = null; failed.value = ''; said.value = ''; void read() })
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
onMounted(() => {
  void read()
  clock = setInterval(() => { now.value = Date.now() }, 1000)
  window.addEventListener('keydown', onKey)
})
onUnmounted(() => { if (clock) clearInterval(clock); window.removeEventListener('keydown', onKey) })
</script>

<template>
  <Teleport to="body">
    <div class="sps-scrim" data-testid="spend-sheet" @click.self="emit('close')">
      <div class="sps" role="dialog" aria-modal="true" aria-labelledby="sps-title">
        <header class="sps-head">
          <h2 id="sps-title"><Icon name="mdi:cash" /> {{ t('waiting.kind.spend', 'Spend request') }}</h2>
          <button type="button" class="sps-x" data-testid="sps-close" :aria-label="t('common.close', 'Close')" @click="emit('close')">
            <Icon name="mdi:close" /></button>
        </header>

        <p v-if="failed === 'none'" class="sps-note" data-testid="sps-none">
          {{ t('waiting.spend.none', 'This request is not yours to decide, or it no longer exists.') }}</p>
        <p v-else-if="failed === 'read' && !req" class="sps-note" role="alert" data-testid="sps-read-failed">
          {{ t('waiting.spend.readFailed', 'The request could not be read.') }}
          <button type="button" class="sps-again" @click="read">{{ t('waiting.spend.again', 'Ask again') }}</button></p>
        <p v-else-if="!req" class="sps-note" role="status">{{ t('waiting.spend.reading', 'Reading the request') }}</p>

        <template v-else>
          <p class="sps-sum" data-testid="sps-sum">{{ req.amount }}&#32;{{ req.currency }}</p>
          <p v-if="req.about" class="sps-about" data-testid="sps-about">{{ req.agent.name || didEnd(req.agent.did) }} {{ req.about }}</p>
          <dl class="sps-facts">
            <dt>{{ t('waiting.spend.who', 'Who asks') }}</dt>
            <dd data-testid="sps-agent">{{ req.agent.name || didEnd(req.agent.did) }}
              <code :title="req.agent.did">{{ didEnd(req.agent.did) }}</code>
              <span v-if="req.organization" class="sps-org">{{ tp('waiting.spend.in', 'in {org}', { org: req.organization.name }) }}</span></dd>
            <dt>{{ t('waiting.spend.to', 'To') }}</dt>
            <dd data-testid="sps-to">
              <template v-if="req.to">{{ req.to.name || '' }} <code :title="req.to.did">{{ didEnd(req.to.did) }}</code></template>
              <template v-else>{{ t('waiting.spend.nobody', 'No receiver is named yet.') }}</template></dd>
            <dt>{{ t('waiting.spend.why', 'Why it waits') }}</dt>
            <dd>{{ t('waiting.spend.overThreshold', 'It is above the amount from which this agent has to ask.') }}</dd>
            <template v-if="open"><dt>{{ t('waiting.spend.open', 'Open') }}</dt><dd data-testid="sps-left">{{ left }}</dd></template>
          </dl>

          <template v-if="open">
            <p v-if="!req.may_allow" class="sps-warn" data-testid="sps-own-side">
              {{ t('waiting.spend.ownSide', 'This payment goes to your own side, so the person who made the agent decides it.') }}</p>
            <div class="sps-actions">
              <button type="button" class="sps-btn" data-testid="sps-no" :disabled="busy" @click="decide(false)">
                {{ t('waiting.spend.no', 'No') }}</button>
              <button v-if="req.may_allow" type="button" class="sps-btn sps-yes" data-testid="sps-allow" :disabled="busy" @click="decide(true)">
                {{ t('waiting.spend.allow', 'Allow this payment once') }}</button>
            </div>
          </template>
          <template v-else>
            <p class="sps-outcome" role="status" data-testid="sps-outcome">{{ outcome }}</p>
            <p v-if="req.decided" class="sps-note" data-testid="sps-decided">
              {{ tp('waiting.spend.decidedBy', 'Decided by {who} at {time}.', { who: who(req.decided.as), time: when(req.decided.at) }) }}</p>
          </template>
          <p v-if="said" class="sps-warn" role="alert" data-testid="sps-said">{{ said }}</p>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.sps-scrim { position: fixed; inset: 0; z-index: 1200; display: flex; align-items: flex-end; justify-content: center; background: rgba(0, 0, 0, 0.6); }
.sps { width: 100%; max-width: 30rem; max-height: 92vh; overflow-y: auto; padding: 1rem 1rem calc(1rem + env(safe-area-inset-bottom)); border-radius: 16px 16px 0 0; background: var(--nc-surface, #131825); color: var(--nc-text-primary, #e6edf3); border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.12)); }
.sps-head { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
.sps-head h2 { margin: 0; font-size: 1.05rem; display: flex; align-items: center; gap: 0.4rem; }
.sps-x { min-width: 44px; min-height: 44px; background: transparent; border: 0; color: inherit; cursor: pointer; font-size: 1.2rem; }
.sps-sum { margin: 0.4rem 0 0.6rem; font-size: 1.8rem; font-weight: 700; overflow-wrap: anywhere; }
.sps-about { margin: 0 0 0.7rem; font-size: 0.95rem; overflow-wrap: anywhere; }
.sps-facts { display: grid; grid-template-columns: auto 1fr; gap: 0.35rem 0.8rem; margin: 0 0 0.8rem; font-size: 0.9rem; }
.sps-facts dt { color: var(--nc-text-muted, #8b98a9); }
.sps-facts dd { margin: 0; overflow-wrap: anywhere; }
.sps-facts code { font-size: 0.8rem; opacity: 0.8; }
.sps-org { display: block; color: var(--nc-text-muted, #8b98a9); }
.sps-actions { display: flex; flex-wrap: wrap; gap: 0.6rem; }
.sps-btn { flex: 1 1 10rem; min-height: 48px; padding: 0 1rem; border-radius: 10px; border: 1px solid color-mix(in srgb, currentColor 45%, transparent); background: transparent; color: inherit; font: inherit; cursor: pointer; }
.sps-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.sps-yes { background: var(--nc-success, #00ff88); border-color: transparent; color: var(--nc-void, #060810); font-weight: 700; }
.sps-note { margin: 0.6rem 0; font-size: 0.9rem; color: var(--nc-text-muted, #8b98a9); }
.sps-again { background: transparent; border: 0; color: inherit; text-decoration: underline; cursor: pointer; min-height: 44px; }
.sps-outcome { margin: 0.4rem 0; font-size: 1rem; font-weight: 600; }
.sps-warn { margin: 0 0 0.6rem; padding: 0.5rem 0.7rem; border-radius: 8px; background: rgba(255, 170, 0, 0.14); font-size: 0.9rem; }
@media (min-width: 640px) { .sps-scrim { align-items: center; } .sps { border-radius: 16px; } .sps-yes { flex: 1 0 auto; white-space: nowrap; } }
</style>
