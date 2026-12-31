/**
 * V0650 (l) — approvals in the chat: the pinned panel's state and its two actions.
 *
 * Reads the room's pending requests (GET /chat/conversations/{id}/approvals) and decides them
 * (POST .../approvals/decide) with the DEVELOPER token the caller passes: agents never decide. Every answer is for the
 * room on screen when it arrives (a thread switch mid-read drops the earlier answer). A failed read is a failed read,
 * never an empty list. A 428 answer (the room asks for a phone confirmation) becomes `stepUp`, which the panel hands
 * to the existing step-up dialog; the same decision is sent again with the approved challenge.
 *
 * V0652 (y), his seq 477: he approved on the desktop and his phone still offered Approve on the same request (the server
 * was right: an idempotent 200, "already decided this way"). The panel re-reads when its window regains focus or its
 * tab becomes visible (the thread re-reads it live on a decided card), only the newest read applies (a read started
 * before a decision never brings the decided request back), and a press on a request decided before it reads the
 * record and says when and by whom (`late`), never a fresh "approved".
 */
import { noteWaitingAct } from '@/services/waiting/number'
import { computed, onUnmounted, ref, watch, type Ref } from 'vue'
import { chatApi } from '@/services/api/chat'
import { parseStepUp, type StepUpChallenge } from '@/services/membership/membership'
import { alreadyDecidedIds, approveAllIds, decidedElsewhere, factsShowable, pendingShown, statesFacts, type ApprovalItem, type DecidedElsewhere } from '@/services/chat/approvals'

/** 91-IN: what is decided about a plan after its first decision. */
export type PlanAct = 'go_on' | 'accept_change' | 'refuse_change'

export interface PendingStepUp {
  decision: 'approve' | 'deny' | 'choose' | PlanAct
  ids: string[]
  challenge: StepUpChallenge
  option?: number   // V0652 (ab): the option a choose is resent with
  amendmentId?: string   // 91-IN: the change a confirmation is for
  shown?: string[]       // 91-CA: the digests of what was drawn when it was pressed
}

/* V0683 83-PC: a confirmation the room asked for is kept for this tab while it waits (sessionStorage, per room). A
 * phone that leaves the room to confirm it in Pocket's Approvals finds the dialog waiting again when it comes back, and
 * the decision is sent once the challenge is approved. Only the challenge's reference is kept: the server takes a
 * challenge an enrolled device approved, and only for this decision on these requests. */
const KEPT_STEP_UP = 'oca-step-up:'
function keepStepUp(cid: string, s: PendingStepUp | null): void {
  try {
    if (s) sessionStorage.setItem(KEPT_STEP_UP + cid, JSON.stringify(s))
    else sessionStorage.removeItem(KEPT_STEP_UP + cid)
  } catch { /* no storage: the dialog does not come back, and the decision is asked again */ }
}
function keptStepUp(cid: string): PendingStepUp | null {
  try {
    const raw = sessionStorage.getItem(KEPT_STEP_UP + cid)
    if (!raw) return null
    const s = JSON.parse(raw) as PendingStepUp
    const until = Date.parse(String(s?.challenge?.expiresAt || ''))
    if (!s?.challenge?.challengeId || !Array.isArray(s?.ids) || !s.ids.length || !Number.isFinite(until) || until <= Date.now()) {
      sessionStorage.removeItem(KEPT_STEP_UP + cid)
      return null
    }
    return s
  } catch { return null }
}

export interface ChatApprovalsOptions {
  /** The signed-in developer's id, read when a late press is explained ("another device" when it is theirs). */
  myDeveloperId?: () => number | string | null | undefined
  /** 84-AB: the requests the registry recorded as approved or chosen after a confirmation on a device. */
  onConfirmed?: (decided: Array<{ id: string; title?: string; status: string }>) => void
}

export function useChatApprovals(conversationId: Ref<string>, token: Ref<string>, enabled: Ref<boolean>,
                                 options: ChatApprovalsOptions = {}) {
  const items = ref<ApprovalItem[]>([])
  const plans = ref<ApprovalItem[]>([])   // 91-IN: plans stopped at a failed step, or asking to change one
  const canDecide = ref(false)
  const presence = ref('off')
  const loaded = ref(false)
  const readFailed = ref(false)
  const busyIds = ref<Set<string>>(new Set())
  const lastError = ref('')
  const stepUp = ref<PendingStepUp | null>(null)
  const late = ref<DecidedElsewhere | null>(null)
  const now = ref(Date.now())
  let timer: ReturnType<typeof setInterval> | null = null
  let readSeq = 0

  function tick() { now.value = Date.now() }
  function startClock() { if (!timer) timer = setInterval(tick, 1000) }
  function stopClock() { if (timer) { clearInterval(timer); timer = null } }

  async function refresh(): Promise<void> {
    const cid = conversationId.value
    const mine = ++readSeq
    if (!enabled.value || !cid || !token.value) { items.value = []; plans.value = []; loaded.value = false; return }
    try {
      const r = await chatApi.listApprovals(token.value, cid, 'pending')
      if (cid !== conversationId.value || mine !== readSeq) return
      items.value = Array.isArray(r?.items) ? r.items : []
      plans.value = Array.isArray(r?.plans_waiting) ? r.plans_waiting : []
      canDecide.value = !!r?.can_decide
      presence.value = String(r?.presence || 'off')
      readFailed.value = false
      loaded.value = true
    } catch (e: any) {
      if (cid !== conversationId.value || mine !== readSeq) return
      // 501 = switched off on this registry, 409 = not a room approvals live in: there is nothing to show, by name
      if (e?.status === 501 || e?.status === 409 || e?.status === 404) {
        items.value = []; plans.value = []; readFailed.value = false; loaded.value = true
        return
      }
      readFailed.value = true
    }
    if (items.value.length || plans.value.length) startClock(); else stopClock()
  }

  /** A press on requests decided before it: read the first one's record and keep what it says for the panel. */
  async function explainLate(cid: string, ids: string[]): Promise<boolean> {
    let myId: number | string | null | undefined = null
    try { myId = options.myDeveloperId?.() } catch { myId = null }
    for (const id of ids.slice(0, 3)) {
      try {
        const rec = await chatApi.getApproval(token.value, id)
        if (cid !== conversationId.value) return false
        const said = decidedElsewhere(rec, myId)
        if (said) { late.value = said; return true }
      } catch { /* the next id, or nothing to say */ }
    }
    return false
  }

  /** 91-CA: of the requests pressed, those whose facts this page drew: the registry approves one that states facts only when named. */
  function drawnOf(ids: string[]): string[] {
    return items.value.filter((i) => ids.includes(i.id) && statesFacts(i) && factsShowable(i) && i.request_digest).map((i) => i.request_digest!)
  }

  async function decide(decision: 'approve' | 'deny' | 'choose', ids: string[], challengeId?: string,
                        option?: number): Promise<boolean> {
    const cid = conversationId.value
    if (!ids.length || !cid) return false
    const marking = new Set(busyIds.value)
    ids.forEach((i) => marking.add(i))
    busyIds.value = marking
    lastError.value = ''
    late.value = null
    const drawn = decision !== 'approve' ? [] : (challengeId && stepUp.value?.shown) || drawnOf(ids)
    try {
      const r: any = await chatApi.decideApprovals(token.value, cid, {
        decision, approval_ids: ids, surface: 'console',
        ...(drawn.length ? { shown: drawn } : {}),
        ...(challengeId ? { challenge_id: challengeId } : {}),
        ...(decision === 'choose' && typeof option === 'number' ? { option } : {}),
      })
      stepUp.value = null
      keepStepUp(cid, null)
      noteWaitingAct()
      // decided ones leave the panel now; the next read confirms it
      items.value = items.value.filter((i) => !ids.includes(i.id))
      const before = alreadyDecidedIds(r, ids)
      if (before.length) await explainLate(cid, before)
      // 84-AB: a decision that was confirmed on a device is announced from what the registry recorded, never from the
      // press: a request the answer does not name as approved or chosen is not announced
      if (challengeId) {
        const done = (Array.isArray(r?.decided) ? r.decided : []).filter((x: any) => x?.status === 'approved' || x?.status === 'chosen')
        if (done.length) options.onConfirmed?.(done)
      }
      void refresh()
      return true
    } catch (e: any) {
      const ch = e?.status === 428 ? parseStepUp(e?.body) : null
      if (ch) {
        stepUp.value = { decision, ids, challenge: ch, ...(typeof option === 'number' ? { option } : {}), ...(drawn.length ? { shown: drawn } : {}) }
        keepStepUp(cid, stepUp.value)
        return false
      }
      // 409: decided the other way before this press; the record says when and by whom (the server's sentence stays
      // the fallback when the record cannot be read)
      if (e?.status === 409 && await explainLate(cid, ids)) {
        items.value = items.value.filter((i) => !ids.includes(i.id))
      } else {
        lastError.value = String(e?.detail || e?.message || 'The decision was not recorded.')
      }
      void refresh()
      return false
    } finally {
      const left = new Set(busyIds.value)
      ids.forEach((i) => left.delete(i))
      busyIds.value = left
    }
  }

  /* 91-IN: a stopped plan goes on, or a change of one step is accepted or refused. A press while the same plan's decision is on its
     way does nothing; a 428 keeps the confirmation as for an approval, and the same act is sent again with it. */
  async function decidePlan(act: PlanAct, id: string, amendmentId = '', challengeId?: string, shown?: string[]): Promise<boolean> {
    const cid = conversationId.value
    if (!id || !cid || busyIds.value.has(id)) return false
    busyIds.value = new Set(busyIds.value).add(id)
    lastError.value = ''
    late.value = null
    const body = { surface: 'console', ...(challengeId ? { challenge_id: challengeId } : {}) }
    try {
      const r: any = act === 'go_on'
        ? await chatApi.resumePlan(token.value, id, body)
        : await chatApi.decideAmendment(token.value, id, amendmentId, { ...body, decision: act === 'accept_change' ? 'approve' : 'deny',
          ...(act === 'accept_change' && shown?.length ? { shown } : {}) })
      stepUp.value = null
      keepStepUp(cid, null)
      noteWaitingAct()
      if (challengeId) options.onConfirmed?.([{ id, title: r?.approval?.title, status: 'approved' }])
      void refresh()
      return true
    } catch (e: any) {
      const ch = e?.status === 428 ? parseStepUp(e?.body) : null
      if (ch) {
        stepUp.value = { decision: act, ids: [id], challenge: ch, ...(amendmentId ? { amendmentId } : {}), ...(shown?.length ? { shown } : {}) }
        keepStepUp(cid, stepUp.value)
        return false
      }
      lastError.value = String(e?.detail || e?.message || 'The decision was not recorded.')
      void refresh()
      return false
    } finally {
      const left = new Set(busyIds.value)
      left.delete(id)
      busyIds.value = left
    }
  }

  const shown = computed(() => pendingShown(items.value, now.value))
  const allIds = computed(() => approveAllIds(items.value, now.value))

  function approve(id: string) { return decide('approve', [id]) }
  function deny(id: string) { return decide('deny', [id]) }
  /** V0652 (ab): a choice is decided by one of its options, one request at a time (deny declines them all). */
  function choose(id: string, option: number) { return decide('choose', [id], undefined, option) }
  /** Exactly the requests on screen that are pending and unexpired at the moment of the press. */
  function approveAll() { return decide('approve', approveAllIds(items.value, Date.now())) }
  function resendWithChallenge(challengeId: string) {
    const s = stepUp.value
    if (!s) return Promise.resolve(false)
    if (s.decision === 'go_on' || s.decision === 'accept_change' || s.decision === 'refuse_change') {
      return decidePlan(s.decision, s.ids[0], s.amendmentId, challengeId, s.shown)
    }
    return decide(s.decision, s.ids, challengeId, s.option)
  }
  /** The dialog was closed: the confirmation is not waited for any more, here or after a return. */
  function dropStepUp() {
    stepUp.value = null
    if (conversationId.value) keepStepUp(conversationId.value, null)
  }

  watch([conversationId, enabled], () => {
    items.value = []; plans.value = []; lastError.value = ''; late.value = null
    // V0683 83-PC: a confirmation this tab still waits for in this room comes back with the room
    stepUp.value = enabled.value && conversationId.value ? keptStepUp(conversationId.value) : null
    void refresh()
  }, { immediate: true })

  // V0652 (y): back on screen, read again (a request decided on another device leaves without a reload)
  function onBack() {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    void refresh()
  }
  if (typeof window !== 'undefined') window.addEventListener('focus', onBack)
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onBack)
  onUnmounted(() => {
    stopClock()
    if (typeof window !== 'undefined') window.removeEventListener('focus', onBack)
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onBack)
  })

  return {
    items, plans, shown, allIds, canDecide, presence, loaded, readFailed, busyIds, lastError, stepUp, late, now,
    refresh, approve, deny, choose, approveAll, decidePlan, resendWithChallenge, dropStepUp,
  }
}
