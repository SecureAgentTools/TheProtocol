<!--
  V0674 74-RF1: issuing a regulatory certificate, walked as the registry's two-person rule has it, never shortcut:
    1. THE FACTS: what the official decides. Their sha256 is what an approval names, so these facts are frozen before anyone is asked and a changed draft is a new act.
    2. ASK: the regulator's AGENT asks an approval of those facts in the regulator organization's room. The agent that asks can never decide it.
    3. DECIDE: ANOTHER person, with the owner's or an approver's role, decides it in the Approvals, WITH PRESENCE (the approval rail's own step-up). This page only shows how it moves.
    4. ISSUE: the agent consumes the decided approval once; the registry signs the certificate and delivers it to the frame.
  Each state is shown as it moves (services/regulator/issueFlow.flowState); an approval decided without presence is said to be no way in, because the registry refuses it.
  A reload resumes: the frozen facts and the approval's id are kept in this browser (not the certificate, not any secret).
-->
<template>
  <section class="rgx" data-testid="rg-issue">
    <p class="rgx-lede">{{ t('regulator.issue.lede', 'A certificate is a two-person act. The regulator\'s agent asks for it; another person decides it with presence; the agent then issues exactly what was decided.') }}</p>

    <p v-if="!claim" class="rgx-warn" role="alert" data-testid="rg-noclaim">{{ t('regulator.issue.noClaim', 'This registry\'s licence carries no complete regulator claim, so it can issue nothing.') }}</p>
    <p v-else-if="!agent" class="rgx-warn" role="status" data-testid="rg-noagent">
      {{ t('regulator.issue.noAgent', 'Act as the regulator\'s agent (the agent switcher in the header) to ask for and issue a certificate. Deciding it is another person\'s act.') }}
    </p>

    <ol class="rgx-steps" data-testid="rg-steps" data-tour="regulator-steps">
      <li v-for="s in steps" :key="s.id" class="rgx-step" :data-step="s.id" :data-state="s.state">
        <span class="rgx-n">{{ s.n }}</span><span class="rgx-step-t">{{ s.label }}</span>
      </li>
    </ol>

    <!-- 1. the facts -->
    <form v-if="claim && !frozen" class="rgx-form" data-testid="rg-form" data-tour="regulator-form" @submit.prevent="prepare">
      <label class="rgx-f"><span>{{ t('regulator.issue.subjectTd', 'The frame it certifies (its trust domain)') }}</span>
        <input v-model="draft.subjectTrustDomain" type="text" autocomplete="off" spellcheck="false" data-testid="rg-in-subject" />
      </label>
      <label class="rgx-f"><span>{{ t('regulator.issue.subjectName', 'Its name (optional)') }}</span>
        <input v-model="draft.subjectName" type="text" autocomplete="off" data-testid="rg-in-name" />
      </label>
      <fieldset class="rgx-f rgx-fs" data-testid="rg-in-actions">
        <legend>{{ t('regulator.issue.actions', 'What it permits') }}</legend>
        <label v-for="a in REG_ACTIONS" :key="a" class="rgx-check" :title="actTitle(a)" :data-act="a"><input v-model="draft.actions" type="checkbox" :value="a" :data-testid="`rg-action-${a}`" /> {{ actLabel(a) }}</label>
      </fieldset>
      <div class="rgx-row">
        <label class="rgx-f"><span>{{ t('regulator.issue.jurisdiction', 'Jurisdiction') }}</span>
          <select v-model="draft.jurisdiction" data-testid="rg-in-jurisdiction">
            <option value="">—</option>
            <option v-for="j in claim.jurisdictions" :key="j" :value="j">{{ j }}</option>
          </select>
        </label>
        <label class="rgx-f"><span>{{ t('regulator.issue.domain', 'Domain') }}</span>
          <select v-model="draft.domain" data-testid="rg-in-domain">
            <option value="">—</option>
            <option v-for="d in actingDomains" :key="d" :value="d">{{ d }}</option>
          </select>
        </label>
        <label class="rgx-f"><span>{{ t('regulator.issue.days', 'Valid for (days, up to 366)') }}</span>
          <input v-model.number="draft.days" type="number" min="1" :max="MAX_DAYS" data-testid="rg-in-days" />
        </label>
      </div>
      <fieldset class="rgx-f rgx-fs" data-testid="rg-in-cohosted">
        <legend>{{ t('regulator.issue.coHosted', 'Does the regulator run on the same host as this frame?') }}</legend>
        <label class="rgx-check"><input v-model="draft.coHosted" type="radio" :value="true" data-testid="rg-cohosted-yes" /> {{ t('regulator.yes', 'yes') }}</label>
        <label class="rgx-check"><input v-model="draft.coHosted" type="radio" :value="false" data-testid="rg-cohosted-no" /> {{ t('regulator.no', 'no') }}</label>
      </fieldset>
      <div class="rgx-row">
        <label class="rgx-f"><span>{{ t('regulator.issue.cutSeq', 'Cut sequence (optional)') }}</span>
          <input v-model="draft.cutSeq" type="text" inputmode="numeric" autocomplete="off" data-testid="rg-in-cut" />
        </label>
        <label class="rgx-f"><span>{{ t('regulator.issue.profileHash', 'Profile hash (optional)') }}</span>
          <input v-model="draft.profileHash" type="text" autocomplete="off" spellcheck="false" data-testid="rg-in-profile" />
        </label>
      </div>
      <ul v-if="touched && issues.length" class="rgx-problems" role="alert" data-testid="rg-problems">
        <li v-for="p in issues" :key="p" :data-problem="p">{{ problemText(p) }}</li>
      </ul>
      <button type="submit" class="rgx-btn rgx-btn--go" data-testid="rg-prepare">{{ t('regulator.issue.prepare', 'Review the facts') }}</button>
    </form>

    <!-- the facts, frozen -->
    <div v-if="frozen" class="rgx-frozen" data-testid="rg-frozen">
      <h3 class="rgx-h3">{{ t('regulator.issue.factsTitle', 'The facts that will be decided') }}</h3>
      <pre class="rgx-json" data-testid="rg-facts-json">{{ pretty }}</pre>
      <p class="rgx-digest">{{ t('regulator.issue.digest', 'The approval names this sha256:') }} <code data-testid="rg-digest">{{ frozen.digest }}</code></p>

      <template v-if="!approval">
        <label class="rgx-f"><span>{{ t('regulator.issue.room', 'Ask in the regulator organization\'s room') }}</span>
          <select v-model="room" :disabled="!rooms.length" data-testid="rg-in-room">
            <option value="">—</option>
            <option v-for="r in rooms" :key="r.id" :value="r.id">{{ r.title || r.id }}</option>
          </select>
        </label>
        <p v-if="agent && roomsRead === 'ok' && !rooms.length" class="rgx-warn" data-testid="rg-noroom">{{ t('regulator.issue.noRoom', 'The acting agent is in no organization room, so there is nowhere to ask.') }}</p>
        <p v-if="roomsRead === 'failed'" class="rgx-warn" data-testid="rg-rooms-failed">{{ t('regulator.issue.roomsFailed', 'The rooms could not be read just now.') }}</p>
        <div class="rgx-actions">
          <button type="button" class="rgx-btn rgx-btn--go" :disabled="!canAsk" data-testid="rg-ask" @click="ask">
            {{ busy === 'ask' ? t('regulator.issue.asking', 'Asking…') : t('regulator.issue.ask', 'Ask for the decision') }}
          </button>
          <button type="button" class="rgx-btn" :disabled="busy !== ''" data-testid="rg-change" @click="change">{{ t('regulator.issue.change', 'Change the facts') }}</button>
        </div>
      </template>
    </div>

    <!-- 3. the decision, as it moves -->
    <div v-if="approval" class="rgx-decision" :data-flow="flow" data-testid="rg-decision">
      <h3 class="rgx-h3">{{ t('regulator.issue.decisionTitle', 'The decision') }}</h3>
      <p v-if="flow === 'waiting'" class="rgx-state rgx-state--wait" data-testid="rg-waiting">
        {{ t('regulator.issue.waiting', 'Waiting. A person with the owner\'s or an approver\'s role has to decide it, with presence, in the Approvals. The agent that asked cannot.') }}
        <router-link class="rgx-link" to="/pocket/approvals" data-testid="rg-to-approvals">{{ t('regulator.issue.toApprovals', 'Open the Approvals') }}</router-link>
      </p>
      <p v-else-if="flow === 'ready'" class="rgx-state rgx-state--ok" data-testid="rg-ready">
        {{ tp('regulator.issue.ready', 'Approved by {who} with presence ({method}). The agent can issue exactly these facts, once.', { who: decider, method: approval.presenceMethod || '' }) }}
      </p>
      <p v-else-if="flow === 'no_presence'" class="rgx-state rgx-state--bad" role="alert" data-testid="rg-nopresence">
        {{ t('regulator.issue.noPresence', 'It was approved without presence. A certificate is decided with presence, so the registry will not issue from it. Start over and ask again.') }}
      </p>
      <p v-else-if="flow === 'closed'" class="rgx-state rgx-state--bad" role="alert" data-testid="rg-closed">
        {{ tp('regulator.issue.closed', 'This approval is {status}: nothing can be issued from it. Start over and ask again.', { status: approval.status }) }}
      </p>
      <p v-else-if="flow === 'issued'" class="rgx-state rgx-state--ok" data-testid="rg-consumed">{{ t('regulator.issue.consumed', 'The approval was used: the certificate was issued.') }}</p>
      <dl class="rgx-dl">
        <dt>{{ t('regulator.issue.approval', 'Approval') }}</dt><dd><code data-testid="rg-approval-id">{{ approval.id }}</code></dd>
        <dt>{{ t('regulator.issue.askedBy', 'Asked by') }}</dt><dd>{{ approval.requester || '—' }}</dd>
        <dt>{{ t('regulator.issue.status', 'Status') }}</dt><dd data-testid="rg-approval-status">{{ approval.status }}</dd>
      </dl>
      <p v-if="!names" class="rgx-warn" role="alert" data-testid="rg-mismatch">{{ t('regulator.issue.mismatch', 'This approval names other facts than the ones above. It cannot issue them.') }}</p>

      <!-- 4. issue -->
      <div v-if="flow === 'ready' && names && !result" class="rgx-actions">
        <button type="button" class="rgx-btn rgx-btn--go" :disabled="!agent || busy !== ''" data-testid="rg-issue-now" @click="issue">
          {{ busy === 'issue' ? t('regulator.issue.issuing', 'Issuing…') : t('regulator.issue.issueNow', 'Issue the certificate') }}
        </button>
      </div>
      <p v-if="error" class="rgx-error" role="alert" data-testid="rg-error">{{ error }}</p>
      <div v-if="result" class="rgx-result" data-testid="rg-result">
        <p class="rgx-state rgx-state--ok"><Icon name="mdi:check-circle" :size="14" /> {{ t('regulator.issue.issued', 'The certificate is issued.') }}</p>
        <p class="rgx-muted" data-testid="rg-result-delivery">
          {{ result.delivered_at ? t('regulator.issue.deliveredNow', 'It was delivered to the frame.') : tp('regulator.issue.notDelivered', 'It was not delivered yet ({error}). Deliver it again from the list below.', { error: result.delivery_error || '—' }) }}
        </p>
        <code class="rgx-hash" data-testid="rg-result-hash">{{ result.hash }}</code>
      </div>
      <button type="button" class="rgx-btn" :disabled="busy !== ''" data-testid="rg-restart" @click="restart">{{ result ? t('regulator.issue.another', 'Issue another') : t('regulator.issue.restart', 'Start over') }}</button>
    </div>
    <p v-else-if="error" class="rgx-error" role="alert" data-testid="rg-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import { apiClient } from '@/services/api/client'
import { chatApi } from '@/services/api/chat'
import { useI18n } from '@/composables/useI18n'
import { useRegulatedAct } from '@/composables/useRegulatedAct'
import { useAuthStore } from '@/stores/auth'
import { factsDigest, canonicalJson } from '@/services/regulator/certificate'
import {
  ACTING_DOMAINS, MAX_DAYS, REG_ACTIONS, approvalView, askBody, buildFacts, emptyDraft, flowState, namesFacts, problems, type ApprovalView, type Draft, type ProblemId,
} from '@/services/regulator/issueFlow'
import type { IssuedCertificate, RegulatorClaim } from '@/services/regulator/regulator'

const props = withDefaults(defineProps<{ claim: RegulatorClaim | null; pollMs?: number }>(), { pollMs: 3000 })
const emit = defineEmits<{ (e: 'issued', cert: IssuedCertificate): void }>()
const { t, tp } = useI18n()
const { actLabel, actTitle } = useRegulatedAct()
const auth = useAuthStore() as any

const STORE = 'regulator.issue.v1'
const draft = reactive<Draft>(emptyDraft(props.claim))
const touched = ref(false)
const frozen = ref<{ facts: Record<string, any>; digest: string } | null>(null)
const approval = ref<ApprovalView | null>(null)
const room = ref('')
const rooms = ref<Array<{ id: string; title: string }>>([])
const roomsRead = ref<'idle' | 'ok' | 'failed'>('idle')
const busy = ref<'' | 'ask' | 'issue'>('')
const error = ref('')
const result = ref<IssuedCertificate | null>(null)
let alive = true

const agent = computed(() => auth.activeAgent ?? null)
const actingDomains = computed(() => (props.claim?.domains ?? []).filter((d) => (ACTING_DOMAINS as readonly string[]).includes(d)))
const issues = computed(() => problems(draft, props.claim))
const flow = computed(() => flowState(approval.value))
const names = computed(() => namesFacts(approval.value, frozen.value?.digest ?? null))
const canAsk = computed(() => !!frozen.value && !!agent.value && !!room.value && busy.value === '')
const pretty = computed(() => (frozen.value ? JSON.stringify(JSON.parse(canonicalJson(frozen.value.facts)), null, 2) : ''))
const decider = computed(() => [approval.value?.deciderRole, approval.value?.deciderName].filter(Boolean).join(' · ') || '—')

const steps = computed(() => {
  const f = flow.value
  const asked = !!approval.value
  return [
    { id: 'facts', n: 1, label: t('regulator.issue.stepFacts', 'The facts'), state: frozen.value ? 'done' : 'active' },
    { id: 'ask', n: 2, label: t('regulator.issue.stepAsk', 'Ask'), state: asked ? 'done' : frozen.value ? 'active' : 'todo' },
    { id: 'decide', n: 3, label: t('regulator.issue.stepDecide', 'Decide (another person, with presence)'),
      state: f === 'waiting' ? 'active' : f === 'no_presence' || f === 'closed' ? 'blocked' : f === 'ready' || f === 'issued' ? 'done' : 'todo' },
    { id: 'issue', n: 4, label: t('regulator.issue.stepIssue', 'Issue'), state: f === 'issued' || result.value ? 'done' : f === 'ready' ? 'active' : 'todo' },
  ]
})

function problemText(p: ProblemId): string {
  switch (p) {
    case 'subject': return t('regulator.problem.subject', 'Name the frame by its trust domain: its host name, in lower case, without https:// or a path.')
    case 'subject_self': return t('regulator.problem.subject_self', 'A certificate names another frame, not this regulator.')
    case 'actions': return t('regulator.problem.actions', 'Choose one or more of the permitted actions.')
    case 'jurisdiction': return t('regulator.problem.jurisdiction', 'Choose a jurisdiction this regulator\'s claim covers.')
    case 'domain': return t('regulator.problem.domain', 'Choose a domain the claim covers and a rail reads (financial).')
    case 'validity': return tp('regulator.problem.validity', 'The certificate is valid for 1 to {max} days.', { max: MAX_DAYS })
    case 'co_hosted': return t('regulator.problem.co_hosted', 'State whether the regulator runs on the same host as the frame.')
    case 'cut_seq': return t('regulator.problem.cut_seq', 'The cut sequence is a whole number.')
    case 'profile_hash': return t('regulator.problem.profile_hash', 'The profile hash is at most 128 characters.')
    default: return t('regulator.problem.claim', 'This registry\'s licence carries no complete regulator claim.')
  }
}

const sentence = (e: any): string => String(e?.detail || e?.response?.data?.detail || e?.message || t('regulator.issue.failed', 'That did not work.'))

async function prepare() {
  touched.value = true
  error.value = ''
  if (issues.value.length || !props.claim) return
  const facts = buildFacts(draft, props.claim, new Date())
  frozen.value = { facts, digest: await factsDigest(facts) }
  persist()
}

function change() { frozen.value = null; approval.value = null; result.value = null; error.value = ''; clearStore() }

function restart() {
  frozen.value = null; approval.value = null; result.value = null; error.value = ''; room.value = ''
  Object.assign(draft, emptyDraft(props.claim)); touched.value = false
  clearStore()
}

function clearStore() { try { localStorage.removeItem(STORE) } catch { /* nothing to clear */ } }

/** Keeps the frozen facts and where the approval stands. It only ever WRITES: with nothing frozen it does nothing (clearing is explicit), or choosing a room before the saved flow
 *  was read back would delete it. */
function persist() {
  if (!frozen.value) return
  try {
    localStorage.setItem(STORE, JSON.stringify({ facts: frozen.value.facts, digest: frozen.value.digest, approvalId: approval.value?.id ?? null, room: room.value }))
  } catch { /* storage is a convenience: the flow works without it */ }
}

async function token(): Promise<string | null> {
  try { await auth.ensureFreshAgentToken?.() } catch { /* the call below says the rest */ }
  return auth.agentToken ?? null
}

async function loadRooms() {
  const tk = await token()
  if (!tk) { rooms.value = []; roomsRead.value = 'idle'; return }
  try {
    const r = await chatApi.listConversations(tk, 'active', undefined, 50)   // the registry's own cap on this list is 50: a larger limit is a 422 and the page then cannot read the rooms
    rooms.value = (r?.conversations ?? []).filter((c: any) => (c.kind === 'org' || c.kind === 'room') && c.org_id).map((c: any) => ({ id: String(c.id), title: String(c.title || c.id) }))
    roomsRead.value = 'ok'
    if (!room.value && rooms.value.length === 1) room.value = rooms.value[0].id
  } catch { rooms.value = []; roomsRead.value = 'failed' }
}

async function ask() {
  if (!canAsk.value || !frozen.value) return
  busy.value = 'ask'; error.value = ''
  try {
    const tk = await token()
    const r = await chatApi.requestApproval(tk as string, room.value, askBody(frozen.value.facts, frozen.value.digest))
    approval.value = approvalView(r)
    persist()
    void follow()
  } catch (e) { error.value = sentence(e) } finally { busy.value = '' }
}

/** the approval, as it moves: read it (the server holds a read open up to 15 s for a change) until it is no longer waiting */
async function follow() {
  while (alive && approval.value && flowState(approval.value) === 'waiting') {
    await new Promise((r) => setTimeout(r, props.pollMs))
    if (!alive || !approval.value) return
    try {
      const raw = await chatApi.getApproval((await token()) ?? auth.token, approval.value.id, 15)
      const next = approvalView(raw)
      if (next) approval.value = next
    } catch { /* a read that fails is tried again */ }
  }
}

async function issue() {
  if (!frozen.value || !approval.value || flow.value !== 'ready' || !names.value) return
  busy.value = 'issue'; error.value = ''
  try {
    await token()
    const r = await apiClient.post('/regulator/certificates', { approval_id: approval.value.id, facts: frozen.value.facts })
    result.value = r.data
    const used = approvalView((await chatApi.getApproval((await token()) ?? auth.token, approval.value.id, 0).catch(() => null)))
    if (used) approval.value = used
    clearStore()
    emit('issued', r.data)
  } catch (e) { error.value = sentence(e) } finally { busy.value = '' }
}

async function resume() {
  let saved: any = null
  try { saved = JSON.parse(localStorage.getItem(STORE) || 'null') } catch { saved = null }
  if (!saved?.facts || !saved?.digest) return
  // the facts are kept as asked: their digest is checked again, so a changed store cannot name other facts
  if ((await factsDigest(saved.facts)) !== saved.digest) { clearStore(); return }
  // the approval is read back BEFORE the facts and the room are set, so the first save already carries it; asking again would return the same approval anyway (its client_ref is the digest's)
  let back: ApprovalView | null = null
  if (saved.approvalId) {
    try { back = approvalView(await chatApi.getApproval((await token()) ?? auth.token, saved.approvalId, 0)) } catch { back = null }
  }
  approval.value = back
  frozen.value = { facts: saved.facts, digest: saved.digest }
  if (saved.room) room.value = saved.room
  persist()
  if (back) void follow()
}

watch(() => props.claim, (c) => {
  if (frozen.value) return
  const d = emptyDraft(c)                                   // the claim arrived or changed: fill only what the claim fixes and the person has not chosen
  if (!draft.jurisdiction) draft.jurisdiction = d.jurisdiction
  if (!draft.domain) draft.domain = d.domain
})
watch(room, persist)
watch(agent, (a) => { if (a) void loadRooms() })

onMounted(async () => { await loadRooms(); await resume() })
onBeforeUnmount(() => { alive = false })
</script>

<style scoped>
.rgx { display: flex; flex-direction: column; gap: 12px; }
.rgx-lede, .rgx-muted { margin: 0; opacity: 0.8; }
.rgx-warn { margin: 0; font-size: 0.92em; color: #e0a24a; }
.rgx-error { margin: 0; padding: 8px 10px; border: 1px solid #e07a6a; border-radius: 8px; color: #e07a6a; overflow-wrap: anywhere; }
.rgx-steps { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 8px 18px; }
.rgx-step { display: flex; align-items: center; gap: 8px; font-size: 0.9em; opacity: 0.55; }
.rgx-step[data-state='active'], .rgx-step[data-state='done'], .rgx-step[data-state='blocked'] { opacity: 1; }
.rgx-step-t { overflow-wrap: anywhere; }
.rgx-n { display: inline-flex; width: 22px; height: 22px; align-items: center; justify-content: center; border-radius: 50%; border: 1px solid currentColor; font-size: 0.8em; }
.rgx-step[data-state='done'] { color: #7fc58a; }
.rgx-step[data-state='active'] { color: var(--nc-primary, #6fb3d9); }
.rgx-step[data-state='blocked'] { color: #e07a6a; }
.rgx-form, .rgx-frozen, .rgx-decision { display: flex; flex-direction: column; gap: 10px; padding: 12px 14px; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 10px; }
.rgx-f { display: flex; flex-direction: column; gap: 4px; font-size: 0.9em; }
.rgx-f > span, .rgx-fs legend { opacity: 0.75; }
.rgx-f input[type='text'], .rgx-f input[type='number'], .rgx-f select { min-height: 36px; padding: 0 10px; color: inherit; background: transparent; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.25)); border-radius: 8px; }
.rgx-fs { border: 0; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: 4px 16px; }
.rgx-check { display: inline-flex; align-items: center; gap: 6px; }
.rgx-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
.rgx-problems { margin: 0; padding-left: 18px; color: #e07a6a; font-size: 0.9em; }
.rgx-h3 { margin: 0; font-size: 0.95rem; font-weight: 500; letter-spacing: 0.03em; }
.rgx-json { margin: 0; padding: 10px 12px; font: 0.82em/1.45 var(--nc-mono, ui-monospace, monospace); overflow-x: auto; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.16)); border-radius: 8px; }
.rgx-digest { margin: 0; font-size: 0.88em; overflow-wrap: anywhere; }
.rgx-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.rgx-btn { min-height: 36px; padding: 0 14px; border-radius: 8px; cursor: pointer; color: inherit; background: transparent; border: 1px solid var(--nc-border, rgba(255, 255, 255, 0.3)); align-self: flex-start; }
.rgx-btn--go { border-color: var(--nc-primary, #6fb3d9); color: var(--nc-primary, #6fb3d9); }
.rgx-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.rgx-state { margin: 0; padding: 8px 10px; border: 1px solid currentColor; border-radius: 8px; display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; }
.rgx-state--wait { color: #e0a24a; }
.rgx-state--ok { color: #7fc58a; }
.rgx-state--bad { color: #e07a6a; }
.rgx-link { color: var(--nc-primary, #6fb3d9); }
.rgx-dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 14px; margin: 0; font-size: 0.9em; }
.rgx-dl dt { opacity: 0.7; }
.rgx-dl dd { margin: 0; overflow-wrap: anywhere; }
.rgx-result { display: flex; flex-direction: column; gap: 6px; }
.rgx-hash { font: 0.8em var(--nc-mono, ui-monospace, monospace); opacity: 0.8; overflow-wrap: anywhere; }
</style>
