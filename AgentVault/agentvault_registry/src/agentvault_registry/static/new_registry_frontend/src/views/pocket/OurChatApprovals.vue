<!-- V0650 (l) — approvals in the chat, pinned above the history.

     The maintainer's words in the sessions' room (2026-10-31): "the approvals should not scroll up with the history ...
     it should stay locked above the chat window. manually approveable each or approve all button." This panel sits
     between the thread's header and its message scroll (outside the scroll), so the history moves underneath and the
     requests stay put. Each request: what is asked, what it unlocks, why, who asks (name and DID tail: agent names
     are not unique), the artifact's sha256, a live countdown, and Approve / Deny; "Approve all" sends exactly the
     requests on screen that have not expired at the moment of the press. A decided request leaves the panel and its
     decision arrives in the thread as a card. A caller who may not decide sees the list without buttons. A failed read
     says so (never an empty list). When the room asks for a phone confirmation the existing step-up dialog opens and
     the same decision is sent again with the approved challenge. Decisions go with the developer token only.
     V0652 (y), his seq 477: a request decided on another device leaves when this window comes back (focus, a visible
     tab) or live (the decided card); a press on one decided before it says when and by whom ("Already approved at
     04:35 (another device)"), never a fresh "approved".
     91-IN: under the requests stand the plans that wait after their first decision (stopped at a failed step, or asking to change a step),
     with Go on, Accept the change and Refuse the change for whoever decides; the card in the room has the same buttons. -->
<template>
  <section v-if="enabled && (side || total || readFailed || focusGone || late || stepUp)" ref="rootEl" class="oca"
           :class="{ 'oca--side': side, 'oca--strip': stripView && total }" :data-view="compact ? view : 'list'"
           data-testid="ost-approvals" data-tour="ourchat-approvals" aria-live="polite">
    <ReadFailedNotice v-if="readFailed" dense :retry="refresh" data-testid="oca-read-failed"
                      :text="t('ourstate.approvals.readFailed', 'Approval requests could not be read just now.')" />
    <template v-else>
      <!-- V0652 (ad): in the side panel the section stays and says so when nothing waits -->
      <p v-if="side && !loaded" class="oca-none" data-testid="oca-reading">{{ t('common.loading', 'Loading…') }}</p>
      <p v-else-if="side && !total && !focusGone" class="oca-none" data-testid="oca-none">
        {{ t('ourstate.approvals.none', 'Nothing waits for a decision in this room.') }}</p>
      <!-- V0653 (al): on a phone-width pane the pinned requests start as one line under the header; a tap opens the card -->
      <button v-if="stripView && total" type="button" class="oca-strip" data-testid="oca-strip" aria-expanded="false"
              @click="view = 'card'">
        <Icon name="mdi:shield-check" />
        <span class="oca-count" data-testid="oca-count">
          {{ tp('ourstate.approvals.waiting', '{n} waiting for a decision', { n: total }) }}</span>
        <span class="oca-strip-open">{{ t('ourstate.approvals.open', 'Open') }}</span>
      </button>
      <header v-else-if="!side || total" class="oca-head">
        <Icon name="mdi:shield-check" />
        <span class="oca-count" data-testid="oca-count">
          {{ tp('ourstate.approvals.waiting', '{n} waiting for a decision', { n: total }) }}</span>
        <!-- V0653 (al): the card shows one request; "n more" opens the whole list, and the list folds back to one -->
        <button v-if="cardView && more > 0" type="button" class="oca-btn oca-link" data-testid="oca-more" aria-expanded="false"
                @click="view = 'list'">{{ tp('ourstate.approvals.more', '{n} more', { n: more }) }}</button>
        <button v-if="compact && view === 'list'" type="button" class="oca-btn oca-link" data-testid="oca-less" aria-expanded="true"
                @click="view = 'card'">{{ t('ourstate.approvals.showOne', 'Show one') }}</button>
        <button v-if="cardView && narrow" type="button" class="oca-btn oca-link" data-testid="oca-hide" aria-expanded="true"
                @click="view = 'strip'">{{ t('ourstate.approvals.hide', 'Hide') }}</button>
        <button v-if="listView && canDecide && allIds.length >= 2" type="button" class="oca-btn oca-all" data-testid="oca-approve-all"
                :disabled="busyIds.size > 0" @click="approveAll">
          <Icon name="mdi:check" /> {{ tp('ourstate.approvals.approveAll', 'Approve all ({n})', { n: allIds.length }) }}</button>
      </header>
      <p v-if="late" class="oca-late" role="status" data-testid="oca-late" :data-mine="late.mine ? '1' : '0'"
         :data-decision="late.decision">{{ lateText }}</p>
      <!-- V0687 87-FP2: the sentence is about the request a link named, which is not in the list any more; it says WHICH one (the
           title the record gives), so it never reads as being about the request listed under it -->
      <p v-if="focusGone && !late" class="oca-gone" data-testid="oca-gone">
        {{ goneTitle
          ? tp('ourstate.approvals.notWaitingNamed', '“{title}” no longer waits for a decision: its decision, or its expiry, is in the thread.', { title: goneTitle })
          : t('ourstate.approvals.notWaiting', 'This request no longer waits for a decision: its decision, or its expiry, is in the thread.') }}</p>
      <p v-if="!canDecide && shown.length" class="oca-who" data-testid="oca-not-decider">
        {{ t('ourstate.approvals.whoDecides', "The organization's owner or a named approver decides these.") }}</p>
      <ul v-if="listed.length || listedPlans.length" class="oca-list">
        <li v-for="a in listed" :key="a.id" class="oca-item" :class="{ 'oca-focus': a.id === focusId, 'oca-item--card': cardView }"
            :data-testid="`oca-item-${a.id}`" :data-oca-id="a.id" :data-expired="isExpired(a, now) ? '1' : '0'">
          <div class="oca-title">{{ a.title }}</div>
          <!-- 91-CA: what the act will do, above the asker's words; a plan states it per step -->
          <template v-if="!isPlan(a) && !isChoice(a)">
            <ActFacts v-if="readActFacts(a.act_facts)" :facts="readActFacts(a.act_facts)!" :head="t('ourstate.act.head', 'What it will do')"
                      :only="a.artifact_sha256 ? t('ourstate.act.only', 'The act can only start with exactly these facts.') : undefined" />
            <p v-else-if="!actFactsShowable(a.act_facts)" class="oca-nobody" role="alert" :data-testid="`oca-act-old-${a.id}`">
              {{ t('ourstate.act.olderPage', 'This page is older than the act’s facts. Reload it, then try again.') }}</p>
            <p v-else-if="a.production_impact" class="oca-nobody" :data-testid="`oca-act-none-${a.id}`">
              {{ t('ourstate.act.none', 'This act states no facts.') }}</p>
          </template>
          <div v-if="a.unlocks" class="oca-unlocks">
            {{ tp('ourstate.approvals.unlocks', 'Unlocks: {what}', { what: a.unlocks }) }}</div>
          <!-- V0678 77-P4: a plan's steps, listed before the decision: the one decision covers every one of them -->
          <div v-if="isPlan(a)" class="oca-plan" :data-testid="`oca-plan-${a.id}`"><ApprovalPlanSteps :plan="a.plan!" /></div>
          <!-- V0653 (al): on the compact card, who asks and the artifact's hash wait under Why with the reason -->
          <details v-if="a.reason || a.artifact_sha256 || cardView" class="oca-why" :data-testid="`oca-why-${a.id}`">
            <summary>{{ t('ourstate.approvals.why', 'Why') }}</summary>
            <p v-if="a.reason">{{ a.reason }}</p>
            <div v-if="cardView" class="oca-meta">
              <span class="oca-from">{{ a.requester?.name || '' }} <span v-if="askedByMember(a)" class="oca-member" :data-testid="`oca-member-${a.id}`">{{ t('ourstate.approvals.member', 'member') }}</span><code v-else>{{ didTail(a.requester?.agent_did) }}</code></span>
              <code v-if="a.artifact_sha256" class="oca-sha" :title="a.artifact_sha256" data-testid="oca-sha">
                {{ a.artifact_label ? `${a.artifact_label} · ` : '' }}{{ shortSha(a.artifact_sha256) }}</code>
            </div>
            <code v-else-if="a.artifact_sha256" class="oca-sha" :title="a.artifact_sha256" data-testid="oca-sha">
              {{ a.artifact_label ? `${a.artifact_label} · ` : '' }}{{ shortSha(a.artifact_sha256) }}</code>
          </details>
          <div class="oca-meta">
            <template v-if="!cardView">
              <span class="oca-from">{{ a.requester?.name || '' }} <span v-if="askedByMember(a)" class="oca-member" :data-testid="`oca-member-${a.id}`">{{ t('ourstate.approvals.member', 'member') }}</span><code v-else>{{ didTail(a.requester?.agent_did) }}</code></span>
            </template>
            <span v-if="a.production_impact" class="oca-prod" data-testid="oca-prod">
              {{ t('ourstate.approvals.production', 'Affects production') }}</span>
            <span class="oca-left" :data-testid="`oca-left-${a.id}`">
              <Icon name="mdi:clock-outline" /> {{ leftText(a) }}</span>
          </div>
          <p v-if="a.deciders_here === 0 && !isExpired(a, now)" class="oca-nobody" :data-testid="`oca-nobody-${a.id}`">
            {{ t('ourstate.approvals.nobodyHere', 'Nobody in this room can decide this') }}</p>
          <!-- V0652 (ab): a choice is one tap on one of its options (or none of them); an approval is approve or deny -->
          <!-- V0687 87-FP2: a request past its expiry shows no Approve or Deny (nor options): it says "expired" and leaves with the next read -->
          <div v-if="canDecide && isChoice(a) && !isExpired(a, now)" class="oca-actions oca-choices" :data-testid="`oca-choices-${a.id}`">
            <button v-for="(o, i) in a.options || []" :key="i" type="button" class="oca-btn oca-option"
                    :data-testid="`oca-option-${a.id}-${i}`"
                    :disabled="isExpired(a, now) || busyIds.has(a.id)" @click="choose(a.id, i)">{{ o }}</button>
            <button type="button" class="oca-btn oca-deny" :data-testid="`oca-deny-${a.id}`"
                    :disabled="isExpired(a, now) || busyIds.has(a.id)" @click="deny(a.id)">
              <Icon name="mdi:close" /> {{ t('ourstate.approvals.noneOfThese', 'None of these') }}</button>
          </div>
          <ol v-else-if="isChoice(a)" class="oca-option-list" data-testid="oca-option-list">
            <li v-for="(o, i) in a.options || []" :key="i">{{ o }}</li>
          </ol>
          <div v-else-if="canDecide && !isExpired(a, now)" class="oca-actions">
            <button type="button" class="oca-btn oca-approve" :data-testid="`oca-approve-${a.id}`"
                    :disabled="isExpired(a, now) || busyIds.has(a.id) || !factsShowable(a)" @click="approve(a.id)">
              <Icon name="mdi:check" /> {{ t('ourstate.approvals.approve', 'Approve') }}</button>
            <button type="button" class="oca-btn oca-deny" :data-testid="`oca-deny-${a.id}`"
                    :disabled="isExpired(a, now) || busyIds.has(a.id)" @click="deny(a.id)">
              <Icon name="mdi:close" /> {{ t('ourstate.approvals.deny', 'Deny') }}</button>
          </div>
        </li>
        <li v-for="a in listedPlans" :key="a.id" class="oca-item" :class="{ 'oca-focus': a.id === focusId, 'oca-item--card': cardView }"
            :data-testid="`oca-waiting-plan-${a.id}`" :data-oca-id="a.id">
          <div class="oca-title">{{ a.title }}</div>
          <div v-if="a.unlocks" class="oca-unlocks">
            {{ tp('ourstate.approvals.unlocks', 'Unlocks: {what}', { what: a.unlocks }) }}</div>
          <div v-if="a.plan" class="oca-plan">
            <ApprovalPlanSteps :plan="a.plan" waits :can-decide="canDecide && !isExpired(a, now)" :busy="busyIds.has(a.id)"
                               @go-on="goOn(a.id)" @change="(change, decision, shown) => decideChange(a.id, change, decision, shown)" />
          </div>
          <div class="oca-meta">
            <span class="oca-from">{{ a.requester?.name || '' }} <span v-if="askedByMember(a)" class="oca-member">{{ t('ourstate.approvals.member', 'member') }}</span><code v-else>{{ didTail(a.requester?.agent_did) }}</code></span>
            <span v-if="a.production_impact" class="oca-prod">{{ t('ourstate.approvals.production', 'Affects production') }}</span>
            <span class="oca-left" :data-testid="`oca-left-${a.id}`"><Icon name="mdi:clock-outline" /> {{ leftText(a) }}</span>
          </div>
        </li>
      </ul>
      <p v-if="lastError" class="oca-error" role="alert" data-testid="oca-error">{{ lastError }}</p>
    </template>
    <StepUpConfirm :show="!!stepUp" :challenge="stepUp?.challenge || null" :busy="busyIds.size > 0 || signing"
                   :error="signError" :can-sign-here="device.canSign.value" :look-first="device.mayHoldKey.value" :approvals-door="inPocket && device.known.value"
                   :title="t('ourstate.approvals.confirmTitle', 'Confirm this decision')"
                   :lead="t('ourstate.approvals.confirmLead', 'This room asks for a confirmation on your phone before an approval counts.')"
                   :denied-text="t('ourstate.approvals.confirmDenied', 'You declined on your phone. Nothing was decided.')"
                   :expired-text="planStep
                     ? t('ourstate.plan.confirmExpired', 'This confirmation expired. Press the button again for a new one.')
                     : t('ourstate.approvals.confirmExpired', 'This confirmation expired. Press Approve again for a new one.')"
                   @update:show="onStepUpShow"
                   @approved="resendWithChallenge" @sign="signHere" />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, toRef, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import ApprovalPlanSteps from '@/components/ourstate/ApprovalPlanSteps.vue'   // V0678 77-P4
import ActFacts from '@/components/chat/ActFacts.vue'   // 91-CA
import { actFactsShowable, readActFacts } from '@/services/chat/actFacts'
import { isPlan } from '@/services/chat/approvalPlans'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
import { useChatApprovals } from '@/composables/useChatApprovals'
import { chatApi } from '@/services/api/chat'   // V0687 87-FP2: the record of a request that left the list
import { useThisDeviceApproval } from '@/composables/useThisDeviceApproval'   // V0683 83-PC
import { askedByMember, didTail, factsShowable, isChoice, isExpired, leftParts, secondsLeft, shortSha, type ApprovalItem } from '@/services/chat/approvals'
import { pinMore, pinStart, pinnedFirst, type PinView } from '@/services/chat/approvalsPin'
import { timeLabel } from '@/services/chat/messageText'
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'

const props = withDefaults(defineProps<{
  conversationId: string
  /** The DEVELOPER token: agents never decide. */
  token: string
  /** Org rooms only: approvals live there. */
  enabled?: boolean
  /** V0651 (y): the request a link opened (?approval=, a push or Pocket's Approvals): highlighted and scrolled to. */
  focusId?: string
  /** V0652 (ad): pinned above the history (the default), or a section of the console's side panel. */
  placement?: 'pinned' | 'side'
  /** V0653 (al): pinned and compact: one card ("n more" opens the whole list), the strip first on a phone. */
  compact?: boolean
  /** V0653 (al): the thread's pane is phone-width (sidePanel.narrowPane): the compact view starts as the strip. */
  narrow?: boolean
  /** V0683 83-PC: the thread renders in Pocket: a confirmation this device cannot sign offers Pocket's Approvals. */
  inPocket?: boolean
}>(), { enabled: true, focusId: '', placement: 'pinned', compact: false, narrow: false, inPocket: false })
const emit = defineEmits<{
  (e: 'count', n: number | null): void
  (e: 'late'): void
  /** 91-IN: the plans that wait here, and whether the viewer decides them: the thread's plan cards show the same buttons */
  (e: 'plans', ids: string[], decider: boolean): void
  /** 91-CA: the waiting requests nobody of this room can decide: their cards say so */
  (e: 'nobody', ids: string[]): void
}>()

const { t, tp } = useI18n()
const {
  plans, shown, allIds, canDecide, loaded, readFailed, busyIds, lastError, stepUp, late, now,
  refresh, approve, deny, choose, approveAll, decidePlan, resendWithChallenge, dropStepUp,
} = useChatApprovals(toRef(props, 'conversationId'), toRef(props, 'token'), toRef(props, 'enabled'), {
  // read at the press: "another device" when the decider is the signed-in developer
  myDeveloperId: () => { try { return (useAuthStore() as any).user?.id ?? null } catch { return null } },
  onConfirmed: sayConfirmed,
})
/* V0652 (y): a press on a request decided before it. The thread is told (`late`): a screen that missed the decision
   likely missed its card too, so the thread catches up and its request card reads the decision. */
watch(late, (v) => { if (v) emit('late') })
const lateText = computed(() => {
  const l = late.value
  if (!l) return ''
  const time = timeLabel(l.at, now.value, appLocale())
  if (l.mine) {
    return l.decision === 'approved'
      ? tp('ourstate.approvals.alreadyApprovedMine', 'Already approved at {time} (another device)', { time })
      : tp('ourstate.approvals.alreadyDeniedMine', 'Already denied at {time} (another device)', { time })
  }
  const who = l.name || t('ourstate.approvals.anotherApprover', 'another approver')
  return l.decision === 'approved'
    ? tp('ourstate.approvals.alreadyApprovedBy', 'Already approved at {time} by {who}', { time, who })
    : tp('ourstate.approvals.alreadyDeniedBy', 'Already denied at {time} by {who}', { time, who })
})
const side = computed(() => props.placement === 'side')
/* V0653 (al): compact, the pinned requests are a strip (a phone), one card, or the whole list ("n more"); the card shows
   the request a link opened, else the newest that can still be decided (approvalsPin.pinnedFirst). Approve all stays
   in the list: it sends exactly the requests on screen. A resize across phone width moves strip and card, never an
   open list. */
const view = ref<PinView>(props.compact ? pinStart(props.narrow) : 'list')
watch(() => [props.compact, props.narrow] as const, ([c, n]) => {
  if (!c) view.value = 'list'
  else if (view.value !== 'list') view.value = pinStart(n)
})
const cardView = computed(() => props.compact && view.value === 'card')
const stripView = computed(() => props.compact && view.value === 'strip')
const listView = computed(() => !props.compact || view.value === 'list')
const first = computed(() => pinnedFirst(shown.value, now.value, props.focusId))
/* 91-IN: the count is of both kinds; compact, the one card is a waiting plan when a link named it or no request waits */
const total = computed(() => shown.value.length + plans.value.length)
const more = computed(() => pinMore(total.value))
const focusedPlan = computed(() => plans.value.find((p) => p.id === props.focusId) || null)
const listed = computed<ApprovalItem[]>(() => (stripView.value ? []
  : cardView.value ? (first.value && !focusedPlan.value ? [first.value] : []) : shown.value))
const listedPlans = computed<ApprovalItem[]>(() => (stripView.value ? []
  : cardView.value ? (focusedPlan.value ? [focusedPlan.value] : first.value ? [] : plans.value.slice(0, 1)) : plans.value))
const planStep = computed(() => ['go_on', 'accept_change', 'refuse_change'].includes(stepUp.value?.decision || ''))
function goOn(id: string) { void decidePlan('go_on', id) }
function decideChange(id: string, change: string, decision: 'approve' | 'deny', drawn?: string[]) {
  void decidePlan(decision === 'approve' ? 'accept_change' : 'refuse_change', id, change, undefined, drawn)
}
watch([() => plans.value.map((p) => p.id).join(','), canDecide], () => emit('plans', plans.value.map((p) => p.id), canDecide.value),
  { immediate: true })
const nobodyIds = computed(() => shown.value.filter((a) => a.deciders_here === 0).map((a) => a.id))
watch(() => nobodyIds.value.join(','), () => emit('nobody', nobodyIds.value), { immediate: true })
/** The side panel's door: the whole list, pinned above the history. */
function openList() { view.value = 'list' }
// a link that names a request opens it from the strip
watch(() => props.focusId, (v) => { if (v && stripView.value) view.value = 'card' }, { immediate: true })
/* V0652 (ad): the side panel's section head carries the count (null until read, and when the read failed) */
watch([total, loaded, readFailed], () => {
  emit('count', loaded.value && !readFailed.value ? total.value : null)
}, { immediate: true })

// V0651 (y): a link names one request. Read again when it changes (a push can open a request this screen has not read
// yet), show it highlighted and in view, and say so when it no longer waits (decided or expired: the thread has it).
const rootEl = ref<HTMLElement | null>(null)
const focusGone = computed(() => !!props.focusId && loaded.value && !readFailed.value
  && !shown.value.some((a) => a.id === props.focusId) && !focusedPlan.value)
watch(() => props.focusId, (v) => { if (v) void refresh() })
/* V0687 87-FP2: the request a link named has left the list: read its record once for its title, so the sentence says which one
   it is about (a list under it may hold another request that still waits). No title: the sentence without one stands. */
const goneTitle = ref('')
watch([focusGone, () => props.focusId], async ([gone, id]) => {
  goneTitle.value = ''
  if (!gone || !id) return
  try {
    const rec: any = await chatApi.getApproval(props.token, id)
    if (props.focusId === id && typeof rec?.title === 'string' && rec.title.trim()) goneTitle.value = rec.title.trim()
  } catch { /* the sentence without a title stands */ }
}, { immediate: true })
/* V0687 87-FP2: a request that expires while it is on screen shows no buttons from that second, and the panel reads again once so
   the registry's answer (not this clock's) decides whether it leaves. A read that finds it still listed does not start another. */
const expiredShown = computed(() => [...shown.value, ...plans.value].filter((a) => isExpired(a, now.value)).length)
watch(expiredShown, (n, was) => { if (n > was) void refresh() })
watch([() => props.focusId, total], async () => {
  if (!props.focusId) return
  await nextTick()
  const id = props.focusId.replace(/[^A-Za-z0-9_]/g, '')   // an apr_<hex> id; nothing else reaches a selector
  const el = rootEl.value?.querySelector(`[data-oca-id="${id}"]`) as HTMLElement | null
  el?.scrollIntoView?.({ block: 'nearest' })
}, { immediate: true })

function leftText(a: ApprovalItem): string {
  if (isExpired(a, now.value)) return t('ourstate.approvals.expired', 'expired')
  const s = secondsLeft(a, now.value)
  if (!Number.isFinite(s)) return ''
  const { h, m, s: sec } = leftParts(s)
  if (h > 0) return tp('ourstate.approvals.leftHours', '{h} h {m} min left', { h, m: String(m).padStart(2, '0') })
  if (m > 0) return tp('ourstate.approvals.leftMinutes', '{m} min {s} s left', { m, s: String(sec).padStart(2, '0') })
  return tp('ourstate.approvals.leftSeconds', '{s} s left', { s: sec })
}

/* 84-AB: after a confirmation on a device, say what the registry recorded (a deny or an expiry says nothing here) */
function sayConfirmed(decided: Array<{ title?: string; status: string }>) {
  const one = decided.length === 1 ? decided[0] : null
  try {
    useUIStore().showNotification({
      type: 'success',
      title: one?.status === 'chosen' ? t('ourstate.approvals.choiceRecorded', 'Choice recorded') : t('ourstate.approvals.approvedNotice', 'Approved'),
      message: one ? String(one.title || '') : tp('ourstate.approvals.approvedCount', '{n} requests', { n: decided.length }),
    })
  } catch { /* the panel and the thread's card say it too */ }
}

function onStepUpShow(v: boolean) { if (!v) { dropStepUp(); signError.value = '' } }

/* V0683 83-PC: a room's confirmation on the phone that holds the key. In Pocket (the phone's room, where an approval's
 * notification opens) the same consent as Pocket's Approvals (composables/useThisDeviceApproval): where THIS device
 * holds an enrolled key the registry honours, the dialog signs the challenge right here and the decision is sent again
 * with it; where it cannot, it offers Pocket's Approvals, which says why. The desk's room never asks whether this device can
 * sign, so it waits for the phone as before. */
const device = useThisDeviceApproval()
const signing = ref(false)
const signError = ref('')
watch(stepUp, (v) => { signError.value = ''; if (v && props.inPocket) void device.check().catch(() => false) }, { immediate: true })
async function signHere() {
  const s = stepUp.value
  if (!s || signing.value) return
  signing.value = true
  signError.value = ''
  try {
    await device.approve(s.challenge)
  } catch (e: any) {
    // a fingerprint not given sends nothing; a refusal says why. Either way nothing was decided
    signError.value = e?.name === 'NotAllowedError'
      ? t('ourstate.approvals.signCancelled', 'The fingerprint was not given. Nothing was decided.')
      : String(e?.response?.data?.detail || e?.message || t('ourstate.approvals.signFailed', 'This device could not confirm it. Nothing was decided.'))
    signing.value = false
    return
  }
  try {
    await resendWithChallenge(s.challenge.challengeId)
  } finally { signing.value = false }
}

/** The thread calls refresh when an approval card arrives (a request posted, or one decided elsewhere), and openList
 *  from the side panel's WAITING ON YOU. */
defineExpose({ refresh, openList, goOn, decideChange })
</script>

<style scoped>
.oca {
  flex: 0 0 auto;
  max-height: min(40vh, 320px);
  overflow-y: auto;
  margin: 0 12px 8px;
  padding: 8px 10px;
  border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.14));
  border-radius: 10px;
  background: var(--nc-surface, rgba(255, 255, 255, 0.04));
}
/* V0652 (ad): as a section of the side panel: no box of its own (the panel draws the section), no height cap (it scrolls) */
/* 91-CA: a request that states its facts is read before it is decided: the box holds more of it */
.oca:not(.oca--side):has(.actf) { max-height: min(60vh, 520px); }
.oca--side { margin: 0; padding: 0; max-height: none; overflow: visible; border: 0; border-radius: 0; background: none; }
.oca--side .oca-head { flex-wrap: wrap; }
.oca-none { margin: 0; font-size: .8rem; color: #8b96a5; }
.oca-head { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.oca-focus { outline: 2px solid var(--nc-primary, #00d4ff); outline-offset: 2px; border-radius: 8px; }
.oca-gone { margin: 4px 0 0; font-size: 0.85em; opacity: 0.85; }
.oca-late { margin: 4px 0 0; font-size: 0.85em; }
.oca-count { flex: 1 1 auto; }
.oca-who { margin: 4px 0 0; font-size: 0.85em; opacity: 0.8; }
.oca-list { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.oca-item { padding: 8px; border-radius: 8px; background: rgba(255, 255, 255, 0.05); }
.oca-item[data-expired='1'] { opacity: 0.55; }
.oca-title { font-weight: 600; overflow-wrap: anywhere; }
.oca-unlocks { font-size: 0.9em; overflow-wrap: anywhere; }
.oca-nobody { margin: 4px 0; font-size: 0.85em; color: var(--warning-color, #f59e0b); }
.oca-why summary { cursor: pointer; font-size: 0.85em; }
.oca-why p { margin: 4px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 0.9em; }
.oca-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 4px; font-size: 0.8em; opacity: 0.85; }
.oca-from { overflow-wrap: anywhere; }
/* V0674 74-RA: a member's own ask, named where an agent's DID tail stands */
.oca-member { font-size: .72rem; opacity: .7; text-transform: lowercase; }
.oca-sha { font-variant-numeric: tabular-nums; }
.oca-prod { padding: 1px 6px; border-radius: 6px; background: rgba(255, 170, 0, 0.18); }
.oca-left { font-variant-numeric: tabular-nums; }
.oca-actions { display: flex; gap: 8px; margin-top: 6px; }
/* V0652 (ab): up to five options wrap onto lines at phone width; each is a full tap target */
.oca-choices { flex-wrap: wrap; }
.oca-option { background: var(--nc-primary, #2563eb); color: #fff; min-height: 40px; }
.oca-option-list { margin: 6px 0 0; padding-left: 20px; font-size: 0.85rem; }
.oca-btn {
  min-height: 44px; min-width: 44px; padding: 0 14px; border-radius: 8px; border: 1px solid transparent;
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer; font: inherit;
}
.oca-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.oca-approve, .oca-all { background: var(--nc-success, #00ff88); color: var(--nc-void, #060810); }
.oca-deny { background: transparent; border-color: var(--nc-border, rgba(255, 255, 255, 0.3)); color: inherit; }
.oca-error { margin: 6px 0 0; color: var(--nc-danger, #e5484d); font-size: 0.9em; }
/* V0653 (al): the phone's one line under the header, and the compact card's quiet doors ("n more", "Show one", "Hide") */
.oca--strip { padding: 0 6px; }
.oca-strip {
  display: flex; align-items: center; gap: 8px; width: 100%; min-height: 44px; padding: 0 4px;
  border: 0; background: none; color: inherit; font: inherit; font-weight: 600; text-align: left; cursor: pointer;
}
.oca-strip-open { font-size: .85em; font-weight: 500; color: var(--nc-primary, #00d4ff); }
.oca-link { min-height: 36px; padding: 0 10px; background: none; color: inherit; font-weight: 500;
  border-color: var(--nc-border, rgba(255, 255, 255, 0.3)); }
.oca-item--card .oca-why .oca-meta { margin-top: 6px; }
/* V0678 77-P4: a plan's steps under its request */
.oca-plan { margin: 4px 0; }
</style>
