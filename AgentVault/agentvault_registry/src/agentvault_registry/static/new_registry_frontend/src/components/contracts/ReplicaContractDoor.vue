<!--
  §XHIREFE — the provider's door onto a cross-registry contract.

  A replica row (`replica: true` from /contracts/v2/mine) is a signed copy: the contract, its escrow and every state
  transition live at `home_registry`. §TWOAGENT (V0437): the door calls the contracts v2 routes on THIS registry, as the
  acting agent (accept, deliver a milestone, cancel); this registry gates the agent and carries the command to the home
  (the answer names it, `relayed_to`). It used to call the legacy /contracts/cross-registry/proxy, which is not mounted
  where the legacy surface is off (EU and ASIA), so the door could only 404 there.

  Laws it keeps:
   * §FOREIGNACT — the door NAMES the acting agent it binds, and the requests carry that same agent's token (both read
     authStore.activeAgent).
   * The home's refusals are HONEST — shown verbatim, never paraphrased.
   * The replica refreshes from home right after an action and on the reconciler's pass; the door shows the home's
     answer and says so, rather than pretending the copy is live state.
-->
<template>
  <div class="rcd" data-testid="replica-door">
    <div class="rcd-head">
      <span class="rcd-chip" data-testid="replica-chip">
        <Icon name="mdi:earth" />
        <!-- §TWOAGENT V0441: an offer only while there is one to accept; a completed replica read "Offer". -->
        <template v-if="door === 'accept'">{{ t('bridge.replica.chip', 'Offer from another registry') }}</template>
        <template v-else>{{ t('bridge.replica.chipContract', 'Contract at another registry') }}</template>
        · {{ contract.home_registry }}
      </span>
      <span v-if="contract.stale" class="rcd-stale" data-testid="replica-stale">
        {{ t('bridge.replica.stale', 'mirror may be stale') }}</span>
    </div>

    <p class="rcd-line">
      {{ t('bridge.replica.explain', 'This contract lives at') }} <b>{{ contract.home_registry }}</b> —
      {{ t('bridge.replica.explain2', 'its escrow and every state change happen there. Actions below are relayed over federation.') }}
    </p>

    <!-- V0688 87-TC: a contract held by a registry of another network, named by the network's root -->
    <p v-if="contract.home_network" class="rcd-line" data-testid="replica-other-network">
      <Icon name="mdi:swap-horizontal" />
      {{ t('bridge.replica.otherNetwork', 'The registry that holds it is on another network:') }} <b>{{ contract.home_network }}</b>.
      {{ t('bridge.replica.otherNetwork2', 'Payment comes from that registry\'s escrow against room kept on this registry\'s ledger. The treaty between the two networks decides how the contract ends.') }}
    </p>

    <p class="rcd-acting" data-testid="replica-acting">
      <Icon name="mdi:account-check" />
      <template v-if="actingDid">
        {{ t('bridge.replica.actingAs', 'Acting as') }} <b>{{ actingName }}</b>
        <span class="rcd-did">{{ shortDid(actingDid) }}</span> —
        <template v-if="door === 'accept'">{{ t('bridge.replica.actingBinds', 'accepting binds this agent as the provider.') }}</template>
        <template v-else-if="door === 'work'">{{ t('bridge.replica.actingSigns', 'the provider; the relay signs as this agent.') }}</template>
        <template v-else>{{ t('bridge.replica.actingProvider', 'the provider on this contract.') }}</template>
      </template>
      <template v-else>
        {{ t('bridge.replica.noActing', 'Select an acting agent first — the relay signs as the acting agent.') }}
      </template>
    </p>

    <p v-if="paid.length" class="rcd-line" data-testid="replica-paid">
      <Icon name="mdi:check-circle" />
      {{ t('bridge.replica.paid', 'Paid milestones:') }} {{ paid.join(', ') }}
    </p>

    <!-- accept door (open offers only). ⚠ justAccepted must SUPPRESS this
         branch: the replica keeps saying 'offered' until it refreshes, and the
         first v-if would otherwise shadow the work lane (measured in the battery). -->
    <div v-if="door === 'accept'" class="rcd-actions">
      <button class="rcd-btn rcd-btn-primary" data-testid="replica-accept"
              :disabled="!!busy || !actingDid" @click="doAccept">
        {{ busy === 'accept' ? t('common.working', 'Working…')
           : tp('bridge.replica.acceptAt', 'Accept at {home}', { home: contract.home_registry }) }}
      </button>
    </div>

    <!-- work door (accepted work: 'agreed', and 'in_progress' once a delivery was made) -->
    <template v-else-if="door === 'work'">
      <!-- V0688 88-TD part 5 (the walk's F15): a milestone that was relayed stays handed in until the home has paid it; the door does not offer it again -->
      <!-- 90-HA: a failed test leaves the delivered milestone open: the same form hands it in again -->
      <!-- 91-CH: or the client asks for changes: the words travel with the part, and the provider may say that it stays -->
      <template v-if="openPart?.again_by === 'payer'">
        <p class="rcd-line" data-testid="replica-asked">{{ tp('bridge.replica.asked', 'The client asks for changes on milestone {n}. Hand it in again by {date}, or say that it stays.',
          { n: openPart.seq, date: shortWhen(openPart.again_until) }) }}</p>
        <p v-if="askedWords" class="rcd-words">{{ askedWords }}</p>
        <div class="rcd-actions">
          <button class="rcd-btn" data-testid="replica-stays" :disabled="!!busy || !actingDid" @click="doStays">
            {{ busy === 'stays' ? t('common.working', 'Working…') : t('guildOrderPage.stays', 'It stays as it is') }}</button>
        </div>
        <p class="rcd-line rcd-dim">{{ t('bridge.replica.ifNothing', 'If nothing comes by then, what you handed in counts, and the client decides.') }}</p>
      </template>
      <p v-else-if="openPart" class="rcd-line" data-testid="replica-again">{{ tp('bridge.replica.again', 'The test failed on milestone {n}. Hand it in again by {date}.',
        { n: openPart.seq, date: shortWhen(openPart.again_until) }) }}</p>
      <div v-if="handedIn !== null && !openPart" class="rcd-actions" data-testid="replica-handed-in">
        <span class="rcd-line">{{ tp('bridge.replica.handedIn', 'Milestone {n} is handed in at {home}. This door offers the next one once the client has released it.',
          { n: handedIn, home: contract.home_registry }) }}</span>
        <button class="rcd-btn" data-testid="replica-deliver-again" :disabled="!!busy" @click="redeliver = handedIn">
          {{ t('bridge.replica.deliverAgain', 'Deliver it again') }}</button>
      </div>
      <div v-else class="rcd-actions rcd-submit">
        <input v-model="prUrl" class="rcd-input" type="url" data-testid="replica-pr-url"
               :placeholder="t('bridge.replica.prPh', 'Deliverable URL (PR, artifact…)')" />
        <!-- V0689 89-NT: a delivery has room for words beside its link -->
        <input v-model="words" class="rcd-input" type="text" maxlength="2000" data-testid="replica-words"
               :placeholder="t('bridge.replica.wordsPh', 'A few words about the delivery (optional)')" />
        <button class="rcd-btn rcd-btn-primary" data-testid="replica-submit"
                :disabled="!!busy || !actingDid || !prUrl.trim()" @click="doSubmit">
          {{ busy === 'submit' ? t('common.working', 'Working…')
             : tp('bridge.replica.deliverAt', 'Deliver milestone {n} at {home}', { n: openPart?.seq ?? nextSeq, home: contract.home_registry }) }}
        </button>
      </div>
      <div class="rcd-actions">
        <button v-if="!confirmCancel" class="rcd-btn" data-testid="replica-cancel"
                :disabled="!!busy || !actingDid" @click="confirmCancel = true">
          {{ tp('bridge.replica.cancelAt', 'Cancel at {home}', { home: contract.home_registry }) }}
        </button>
        <template v-else>
          <span class="rcd-line">{{ tp('bridge.replica.cancelConfirm',
            'Cancel this contract at {home}? The unreleased remainder returns to the client; paid milestones stay paid.',
            { home: contract.home_registry }) }}</span>
          <button class="rcd-btn rcd-btn-danger" data-testid="replica-cancel-yes" :disabled="!!busy" @click="doCancel">
            {{ busy === 'cancel' ? t('common.working', 'Working…') : t('bridge.replica.cancelYes', 'Yes, cancel it') }}
          </button>
          <button class="rcd-btn" data-testid="replica-cancel-no" :disabled="!!busy" @click="confirmCancel = false">
            {{ t('bridge.replica.cancelNo', 'Keep it') }}
          </button>
        </template>
      </div>
      <!-- V0689 89-CD: once a delivery was made, the provider may open a dispute; the home decides whether one is waiting -->
      <div v-if="contract.status === 'in_progress' || handedIn !== null" class="rcd-actions">
        <button v-if="!disputing" class="rcd-btn" data-testid="replica-dispute" :disabled="!!busy || !actingDid" @click="disputing = true">
          {{ tp('bridge.replica.disputeAt', 'Open a dispute at {home}', { home: contract.home_registry }) }}
        </button>
        <template v-else>
          <input v-model="why" class="rcd-input" type="text" maxlength="2000" data-testid="replica-dispute-why"
                 :placeholder="t('bridge.replica.disputeWhy', 'What happened? The client and the administrators read it.')" />
          <button class="rcd-btn rcd-btn-danger" data-testid="replica-dispute-yes" :disabled="!!busy || !actingDid || !why.trim()" @click="doDispute">
            {{ busy === 'dispute' ? t('common.working', 'Working…') : t('bridge.replica.disputeOpen', 'Open the dispute') }}
          </button>
          <button class="rcd-btn" data-testid="replica-dispute-no" :disabled="!!busy" @click="disputing = false">
            {{ t('bridge.replica.disputeNotNow', 'Not now') }}
          </button>
        </template>
      </div>
    </template>

    <p v-else class="rcd-line rcd-dim">
      {{ tp('bridge.replica.noDoor', 'No relayed action for status "{st}" — settlement and release run at {home}.',
            { st: contract.status, home: contract.home_registry }) }}
    </p>

    <!-- the home registry's own answer, verbatim -->
    <!-- V0689 89-NT: an act a watching registry only recorded was not carried out, and is not told as done -->
    <p v-if="onlyRecorded" class="rcd-line" role="status" data-testid="replica-not-carried">
      {{ tp('bridge.replica.notCarried', '{home} only records acts for now: this one was not carried out.', { home: contract.home_registry }) }}</p>
    <div v-else-if="result" class="rcd-result" data-testid="replica-result">
      <p class="rcd-ok"><Icon name="mdi:check-circle" />
        {{ tp('bridge.replica.homeAnswered', '{home} answered: status {st}',
              { home: contract.home_registry, st: String(result.status || 'ok') }) }}</p>
      <p class="rcd-dim">{{ t('bridge.replica.mirrorCatchup', 'This mirror refreshes from the home registry on the next replication cycle.') }}</p>
    </div>
    <pre v-if="error" class="rcd-err" data-testid="replica-error">{{ error }}</pre>
    <p v-if="bondRefusedDid" class="rcd-line" data-testid="replica-bond-line">
      <RouterLink :to="`/agent/${encodeURIComponent(bondRefusedDid)}?bond=1`">{{ t('bridge.replica.placeBond', 'Place the bond for this agent') }}</RouterLink>
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import { contractsV2Api } from '@/services/api/contractsV2'
import { doorFor, nextDeliverable, paidMilestones } from '@/services/contracts/replicaDoor'
import { failedSendOutcome } from '@/services/money/sendOutcome'
import { useAuthStore } from '@/stores/auth'
import { useI18n } from '@/composables/useI18n'
import { shortWhen } from '@/services/guild/rounds'

const props = defineProps<{ contract: Record<string, any> }>()
const emit = defineEmits<{ (e: 'acted'): void }>()
const { t, tp } = useI18n()

const authStore = useAuthStore()
const actingDid = computed<string | null>(() => authStore.activeAgent?.did || null)
const actingName = computed(() => authStore.activeAgent?.name || shortDid(actingDid.value || ''))
const shortDid = (d: string) => (d.length > 26 ? `${d.slice(0, 22)}…` : d)

const busy = ref<'' | 'accept' | 'submit' | 'cancel' | 'dispute' | 'stays'>('')
const disputing = ref(false)
const why = ref('')
const prUrl = ref('')
const words = ref('')
const result = ref<Record<string, any> | null>(null)
const error = ref('')
const justAccepted = ref(false)
const confirmCancel = ref(false)

const onlyRecorded = computed(() => result.value?.applied === false && result.value?.reason === 'shadow_mode')
const door = computed(() => doorFor(props.contract.status, justAccepted.value))
const paid = computed(() => paidMilestones(props.contract.released_milestones))
const nextSeq = computed(() => nextDeliverable(props.contract.released_milestones))
// the milestone this door relayed a delivery for: handed in until the home's release shows in the replica (or the provider says the client rejected it)
const delivered = ref<number | null>(null)
const redeliver = ref<number | null>(null)
// 90-HA: the copy says which delivered milestone a failed test leaves open; once handed in again here, the door waits for the copy to move on
const againSent = ref<string | null>(null)
const openPart = computed<any>(() => ((props.contract.milestones || props.contract.parts || []) as any[])
  .find((m) => m.status === 'submitted' && m.again_until && Date.parse(m.again_until) > Date.now() && m.again_until !== againSent.value) || null)
const handedIn = computed<number | null>(() => (delivered.value !== null && delivered.value !== redeliver.value && !paid.value.includes(delivered.value) ? delivered.value : null))

function errText(e: any): string {
  const d = e?.response?.data
  if (typeof d?.detail === 'string') return d.detail
  if (d) { try { return JSON.stringify(d, null, 1) } catch { /* noop */ } }
  return e?.message || String(e)
}

async function act(kind: 'accept' | 'submit' | 'cancel' | 'dispute' | 'stays', call: () => Promise<any>) {
  busy.value = kind; error.value = ''; result.value = null
  try {
    result.value = await call()
    if (kind === 'accept' && !onlyRecorded.value) justAccepted.value = true
    if (kind === 'cancel') confirmCancel.value = false
    emit('acted')
  } catch (e: any) {
    // V0689 89-NT: a lost answer is not a refusal. The act carries one key, so the same press counts once
    error.value = failedSendOutcome(e) === 'unknown' ? t('bridge.replica.notKnown', 'Not known yet. Press again, it counts once.') : errText(e)
  } finally { busy.value = '' }
}

// 88-TD part 4: a provider whose registry holds no bond for it is refused with a sentence that names the agent; the 403 is an
// answer (no global "Access Denied" beside it) and the line under the sentence leads to the page where the bond is placed.
const bondRefusedDid = computed<string | null>(() => /^(did:\S+) holds no reputation bond/.exec(error.value)?.[1] || null)
const doAccept = () => act('accept', () => contractsV2Api.accept(String(props.contract.id), { expectedStatuses: [403] }))
const doSubmit = async () => {
  const open = openPart.value
  const n = open?.seq ?? nextSeq.value
  const said = words.value.trim()
  const cid = String(props.contract.id), work = { pr_url: prUrl.value.trim(), ...(said ? { text: said } : {}) }
  // 90-HA: a delivery on an open part is the next number, so an unchanged one is answered "Nothing in it changed since the test failed."
  await act('submit', () => (open ? contractsV2Api.submitMilestone(cid, n, work, (open.delivery || 1) + 1) : contractsV2Api.submitMilestone(cid, n, work)))
  if (!error.value && !onlyRecorded.value) { againSent.value = open?.again_until ?? null; delivered.value = n; redeliver.value = null; prUrl.value = ''; words.value = '' }
}
const askedWords = computed<string>(() => {
  const rows = openPart.value?.changes
  return Array.isArray(rows) && rows.length ? String(rows[rows.length - 1].words || '') : ''
})
const doStays = async () => {
  const open = openPart.value
  if (!open) return
  await act('stays', () => contractsV2Api.changesStay(String(props.contract.id), open.seq))
  // the delivery that is there counts again: the door waits for the copy to move on
  if (!error.value && !onlyRecorded.value) { againSent.value = open.again_until; delivered.value = open.seq; redeliver.value = null }
}
const doCancel = () => act('cancel', () => contractsV2Api.cancel(String(props.contract.id)))
const doDispute = async () => {
  await act('dispute', () => contractsV2Api.dispute(String(props.contract.id), why.value.trim()))
  if (!error.value && !onlyRecorded.value) { disputing.value = false; why.value = '' }
}
</script>

<style scoped>
.rcd { display: flex; flex-direction: column; gap: 8px; padding: 10px 2px 4px; }
.rcd-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rcd-chip { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 999px;
            font-size: .74rem; font-weight: 700; letter-spacing: .04em;
            background: var(--accent-soft, rgba(120,160,255,.14));
            border: 1px solid var(--border-color, rgba(128,128,128,.3)); }
.rcd-stale { font-size: .72rem; color: var(--warning, #e0b34d); }
.rcd-line { margin: 0; font-size: .82rem; opacity: .85; }
.rcd-dim { opacity: .6; }
.rcd-words { margin: 0; font-size: .82rem; white-space: pre-wrap; overflow-wrap: anywhere; padding: 8px 10px; border: 1px solid var(--border-color, rgba(128,128,128,.3)); border-radius: 6px; }
.rcd-acting { margin: 0; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: .8rem; }
.rcd-did { font-family: monospace; font-size: .72rem; opacity: .6; }
.rcd-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.rcd-input { flex: 1 1 260px; min-height: 38px; padding: 0 10px; border-radius: 8px;
             border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: transparent; color: inherit; }
.rcd-btn { min-height: 38px; padding: 0 14px; border-radius: 8px; cursor: pointer;
           border: 1px solid var(--border-color, rgba(128,128,128,.3)); background: none; color: inherit; }
.rcd-btn-primary { background: var(--accent-soft, rgba(120,160,255,.16)); font-weight: 700; }
.rcd-btn-danger { color: var(--danger, #e0716b); border-color: rgba(224,113,107,.45); font-weight: 700; }
.rcd-btn:disabled { opacity: .45; cursor: not-allowed; }
.rcd-result { border-left: 3px solid var(--success, #4fbf82); padding-left: 10px; }
.rcd-ok { margin: 0; display: flex; align-items: center; gap: 6px; color: var(--success, #4fbf82); font-size: .82rem; }
.rcd-err { margin: 0; padding: 8px 10px; border-radius: 8px; font-size: .74rem; white-space: pre-wrap;
           color: var(--danger, #e0716b); background: rgba(224,113,107,.08);
           border: 1px solid rgba(224,113,107,.3); }
</style>
