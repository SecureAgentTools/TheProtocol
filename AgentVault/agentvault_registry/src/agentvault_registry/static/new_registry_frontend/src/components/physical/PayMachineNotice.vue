<template>
  <!-- V0683 83-PB: before the biometric step, a payment to a machine names the machine as this registry knows it (its
       registered name, never a word from the tag or the link), what its owner declares about where it works, whether it
       is available now, and the permit or plan the payment request says it pays under. A sticker swapped for another
       machine's address then shows another name here. Only where the frame serves physical profiles; a recipient whose
       card carries no physical profile shows nothing. -->
  <section v-if="served && shown" class="pmn" data-testid="pay-machine" :data-state="state" role="note">
    <h3 class="pmn-h">{{ t('physicalCard.pay.title', 'You are paying a machine') }}</h3>
    <template v-if="state === 'ok' && read">
      <p class="pmn-name" data-testid="pay-machine-name">{{ read.name || t('physicalCard.pay.noName', 'a machine with no registered name') }}</p>
      <p class="pmn-line" data-testid="pay-machine-where">
        {{ read.is_local
          ? t('physicalCard.pay.registeredHere', 'Its name as registered on this registry.')
          : tp('physicalCard.pay.registeredAt', 'Its name as registered at {o}, mirrored here.', { o: read.origin || '?' }) }}
        <span v-if="declared">{{ declared }}</span>
      </p>
      <p class="pmn-line" data-testid="pay-machine-available" :data-available="availableKind">{{ availableText }}</p>
      <p class="pmn-line pmn-under" data-testid="pay-machine-under" :data-under="under.kind">{{ under.text }}</p>
      <p class="pmn-check">{{ t('physicalCard.pay.check', 'Check that this name and site are the machine in front of you before you confirm.') }}</p>
    </template>
    <p v-else-if="state === 'reading'" class="pmn-line">{{ t('physicalCard.pay.reading', 'Reading which machine this address belongs to…') }}</p>
    <p v-else class="pmn-line pmn-warn" data-testid="pay-machine-unread">
      {{ t('physicalCard.pay.unread', 'Which machine this address belongs to could not be read just now. Check the recipient before you confirm.') }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { usePhysicalProfiles } from '@/composables/usePhysicalProfiles'
import { useI18n } from '@/composables/useI18n'
import { readPhysicalAgent } from '@/services/api/physical'
import { machineWord, type PhysicalRead } from '@/services/physical/physicalCard'

const props = defineProps<{ did: string; plan?: string | null; permit?: string | null }>()
const emit = defineEmits<{ (e: 'machine', isMachine: boolean): void }>()

const { t, tp } = useI18n()
const { served } = usePhysicalProfiles()

const state = ref<'idle' | 'reading' | 'ok' | 'none' | 'failed'>('idle')
const read = ref<PhysicalRead | null>(null)
let seq = 0
// V0683 83-PB: an address typed by hand changes on every keystroke, so the notice reads only once the address has stood
// unchanged for PAUSE_MS: typing an address asks once, not once per character (every 404 counts toward the host's limit
// on refused calls). A pasted or scanned address reads once, after the same pause; nothing shows while it stands.
const PAUSE_MS = 600
let pause: ReturnType<typeof setTimeout> | undefined

watch(() => [props.did, served.value] as const, ([did, on]) => {
  const mine = ++seq
  clearTimeout(pause)
  read.value = null
  if (!on || !did || !did.startsWith('did:')) { state.value = 'idle'; emit('machine', false); return }
  state.value = 'idle'
  pause = setTimeout(async () => {
    if (mine !== seq) return
    state.value = 'reading'
    const r = await readPhysicalAgent(did)
    if (mine !== seq) return
    state.value = r.state
    read.value = r.state === 'ok' ? r.read : null
    emit('machine', r.state === 'ok')
  }, PAUSE_MS)
}, { immediate: true })

onBeforeUnmount(() => { seq += 1; clearTimeout(pause) })

/** a recipient that is not a machine shows nothing; an unread one says so (the payer cannot tell either way) */
const shown = computed(() => state.value === 'ok' || state.value === 'reading' || state.value === 'failed')

const declared = computed(() => {
  const rows = read.value?.declared?.rows || []
  const v = (f: string) => rows.find((r) => r.field === f)?.value
  const parts: string[] = []
  const kc = v('kinematic_class'); if (typeof kc === 'string') parts.push(kc.replace(/_/g, ' '))
  const site = v('site_id'); if (typeof site === 'string') parts.push(tp('physicalCard.pay.site', 'site {s}', { s: site }))
  const zones = v('zone_ids'); if (Array.isArray(zones) && zones.length) parts.push(zones.filter((z) => typeof z === 'string').join(', '))
  const j = v('jurisdiction'); if (typeof j === 'string') parts.push(j)
  return parts.length ? tp('physicalCard.pay.declared', 'Its owner declares: {d}.', { d: parts.join(' · ') }) : ''
})

const availableKind = computed(() => machineWord(read.value?.machine).kind)
const availableText = computed(() => {
  const k = availableKind.value
  if (k === 'available') return t('physicalCard.pay.available', 'Available now, as this registry reads its status report.')
  if (k === 'unavailable') return t('physicalCard.pay.unavailable', 'Not available now, as this registry reads its status report.')
  return t('physicalCard.pay.availabilityElsewhere', 'Its availability is read at its home registry.')
})

const under = computed<{ kind: 'permit' | 'plan' | 'none'; text: string }>(() => {
  const permit = (props.permit || '').trim()
  const plan = (props.plan || '').trim()
  if (permit) return { kind: 'permit', text: tp('physicalCard.pay.permit', 'Pays under the permit {p}, as the payment request names it.', { p: permit }) }
  if (plan) return { kind: 'plan', text: tp('physicalCard.pay.plan', 'Pays under the plan {p}, as the payment request names it.', { p: plan }) }
  return { kind: 'none', text: t('physicalCard.pay.noPermit', 'The payment request names no permit or plan: this pays the machine\'s agent directly.') }
})
</script>

<style scoped>
.pmn { margin: 0.7rem 0 0; padding: 0.6rem 0.75rem; border: 1px solid rgba(239, 201, 138, 0.55); border-radius: 12px; background: rgba(239, 201, 138, 0.06); }
.pmn-h { margin: 0 0 0.3rem; font-size: 0.7rem; letter-spacing: 0.08em; text-transform: uppercase; color: #efc98a; font-weight: 600; }
.pmn-name { margin: 0 0 0.2rem; font-size: 1.02rem; font-weight: 700; color: #f3efe4; overflow-wrap: anywhere; }
.pmn-line { margin: 0.15rem 0 0; font-size: 0.8rem; color: #dfe7f1; line-height: 1.4; }
.pmn-under { color: #f3efe4; }
.pmn-warn { color: #fbbf24; }
.pmn-check { margin: 0.4rem 0 0; font-size: 0.74rem; color: #c9d3e0; }
</style>
