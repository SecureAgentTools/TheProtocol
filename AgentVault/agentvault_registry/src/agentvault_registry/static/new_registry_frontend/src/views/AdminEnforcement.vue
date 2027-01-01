<template>
  <div class="enf-page">
    <header class="enf-hero">
      <div>
        <div class="enf-eyebrow"><Icon name="mdi:gavel" :size="14" /> WATCHTOWER · ENFORCEMENT</div>
        <h1 class="enf-h1">Economic Enforcement</h1>
        <p class="enf-sub">
          Per-agent levers: slashing locked units, the offense ladder{{ stakingRewardsOn ? ', payout pauses' : '' }} and suspension —
          plus the registry policy and the pending queue, where one admin decides each action the policy holds for
          review, after the ruling. Every action but two (recording an offense and approving a held action) requires a reason, and the reason lands in the audit trail.
        </p>
      </div>
    </header>

    <div v-if="banner" class="enf-banner" :class="banner.ok ? 'enf-banner--ok' : 'enf-banner--err'">
      <Icon :name="banner.ok ? 'mdi:check-circle' : 'mdi:alert'" :size="14" /> {{ banner.text }}
    </div>

    <!-- ═══ Agent console ═══ -->
    <section class="enf-card" data-tour="enf-agent">
      <div class="enf-card-head"><Icon name="mdi:robot" :size="15" /> AGENT CONSOLE</div>
      <div class="enf-did-row">
        <input v-model.trim="did" class="enf-input" placeholder="did:theprotocol:… (agent DID)" @keydown.enter="loadStatus" />
        <button class="enf-btn" :disabled="!did || loading" @click="loadStatus">{{ loading ? 'Loading…' : 'Load status' }}</button>
      </div>

      <div v-if="agentStatus" class="enf-status">
        <span class="enf-pill" :class="statusTone">{{ agentStatus.enforcement_status || agentStatus.status || 'unknown' }}</span>
        <span class="enf-meta" v-for="(v, k) in scalarStatus" :key="k">{{ k }}: <strong>{{ v }}</strong></span>
      </div>
      <p v-else-if="statusError" class="enf-err">{{ statusError }}</p>

      <div v-if="agentStatus" class="enf-actions">
        <!-- Slash (with mandatory preview) -->
        <div class="enf-action">
          <div class="enf-action-title"><Icon name="mdi:alert-octagon" :size="13" /> Slash locked units</div>
          <div class="enf-action-row">
            <input v-model.number="slashAmount" type="number" min="1" class="enf-input enf-input--sm" placeholder="amount" />
            <button class="enf-btn enf-btn--ghost" :disabled="!validSlashAmount || busy" @click="previewSlash">Preview</button>
            <button class="enf-btn enf-btn--danger" :disabled="!slashPreview || busy" @click="ask('slash')">Slash…</button>
          </div>
          <div v-if="slashPreview" class="enf-preview">
            locked {{ slashPreview.staked_balance ?? '—' }} → slash {{ slashPreview.slash_amount ?? slashAmount }} → remaining {{ slashPreview.resulting_stake ?? '—' }}
          </div>
        </div>

        <!-- Record offense -->
        <div class="enf-action">
          <div class="enf-action-title"><Icon name="mdi:file-document-edit" :size="13" /> Record offense</div>
          <div class="enf-action-row">
            <select v-model="offenseType" class="enf-input enf-input--sm" aria-label="Offense type">
              <option value="dispute_lost">dispute_lost</option>
              <option value="malpractice">malpractice</option>
              <option value="policy_violation">policy_violation</option>
              <option value="other">other</option>
            </select>
            <select v-model.number="offenseSeverity" class="enf-input enf-input--xs" title="Severity 1–4">
              <option :value="1">sev 1</option><option :value="2">sev 2</option><option :value="3">sev 3</option><option :value="4">sev 4</option>
            </select>
            <input v-model.trim="offenseRef" class="enf-input enf-input--sm" placeholder="reference (dispute id…)" />
            <button class="enf-btn enf-btn--warn" :disabled="busy" @click="ask('offense')">Record…</button>
          </div>
        </div>

        <!-- Payout pause / resume: only where the registry pays on locked units (registry-config's staking_rewards_enabled) -->
        <div v-if="stakingRewardsOn" class="enf-action">
          <div class="enf-action-title"><Icon name="mdi:pause" :size="13" /> Payouts</div>
          <div class="enf-action-row">
            <input v-model.number="pauseDays" type="number" min="1" max="365" class="enf-input enf-input--xs" title="days" />
            <span class="enf-hint">days</span>
            <button class="enf-btn enf-btn--warn" :disabled="busy" @click="ask('pause')">Pause…</button>
            <button class="enf-btn enf-btn--ghost" :disabled="busy" @click="ask('resume')">Resume…</button>
          </div>
        </div>

        <!-- Suspend / reinstate -->
        <div class="enf-action">
          <div class="enf-action-title"><Icon name="mdi:cancel" :size="13" /> Account</div>
          <div class="enf-action-row">
            <button class="enf-btn enf-btn--danger" :disabled="busy" @click="ask('suspend')">Suspend…</button>
            <button class="enf-btn enf-btn--ghost" :disabled="busy" @click="ask('reinstate')">Reinstate…</button>
          </div>
        </div>
      </div>

      <!-- V0682 82-FH: the funds hold. The money stays in the account while a person looks at it; each act takes a
           person's presence (placing and renewing: a code or the phone; ending and escalating: the phone's fingerprint),
           and the owner is told at once with the statement of reasons. -->
      <div v-if="agentStatus" class="enf-action enf-hold" data-testid="enf-hold">
        <div class="enf-action-title"><Icon name="mdi:lock" :size="13" /> Funds hold</div>
        <p v-if="holdsError" class="enf-err" data-testid="enf-hold-error">{{ holdsError }}</p>
        <p v-else-if="holds && holds.mode === 'off' && !activeHolds.length" class="enf-hint enf-hint--block" data-testid="enf-hold-off">
          The funds hold is off on this registry (FUNDS_HOLD_MODE): nothing can be held here.
        </p>
        <template v-else-if="holds">
          <!-- V0683 83-FF: what a hold stops follows the mode it was placed in, not the switch as it stands now -->
          <p v-if="holds.mode === 'off'" class="enf-hint enf-hint--block" data-testid="enf-hold-off">
            The funds hold is off on this registry (FUNDS_HOLD_MODE): nothing new can be held. A hold placed before still binds until it is ended here: one placed in enforce still stops what it holds (money leaving the account, payouts, slashes), one placed in trial is only counted.
          </p>
          <p v-else class="enf-hint enf-hint--block" data-testid="enf-hold-mode">
            {{ holds.mode === 'shadow'
              ? 'Trial mode on this registry: a new hold is recorded and its owner told, and what it would stop is counted; it stops nothing. A hold placed in enforce still stops what it holds until it is ended.'
              : 'A hold stops money leaving the account; money still arrives, and stays held.' }}
            <template v-if="holds.held_on_purse"> This agent spends another account, so a hold lands on <code>{{ holds.purse_did }}</code>.</template>
          </p>
          <div v-for="h in activeHolds" :key="h.hold_id" class="enf-pending-row" data-testid="enf-hold-row" :data-hold="h.hold_id">
            <span class="enf-pill" :class="h.mode === 'enforce' ? 'enf-pill--danger' : 'enf-pill--warn'">{{ h.mode }}</span>
            <span class="enf-meta"><strong>{{ h.hold_id }}</strong></span>
            <span class="enf-meta">{{ h.whole_account ? 'the whole account' : `${h.amount} held` }} · {{ h.source }} · ends {{ fmtTime(h.expires_at) }}</span>
            <span class="enf-pending-reason">“{{ h.reason }}”</span>
            <span v-if="h.teg_gone" class="enf-err" data-testid="enf-hold-teg-gone">{{ tegGoneWords(h) }}</span>
            <span class="enf-pending-spacer"></span>
            <button v-if="holds.mode !== 'off' && !h.teg_gone" class="enf-btn enf-btn--ghost" :disabled="busy" @click="holdAct('renew', h)">Renew</button>
            <select v-model="endReason[h.hold_id]" class="enf-input enf-input--xs" :aria-label="`Why hold ${h.hold_id} ends`">
              <option value="released">released</option>
              <option value="resolved">resolved</option>
            </select>
            <button class="enf-btn enf-btn--ghost" :disabled="busy" @click="holdAct('release', h)">End hold</button>
            <template v-if="holds.mode !== 'off' && h.mode === 'enforce' && !h.teg_gone">
              <!-- V0683 83-FF: the reference as it is typed: the registry reads it so (a settlement id may hold spaces) -->
              <input v-model="escalateSlash[h.hold_id]" class="enf-input enf-input--sm" placeholder="slash-… or settlement-approve-…"
                     data-testid="enf-hold-escalate-slash" :aria-label="`The slash waiting for approval that hold ${h.hold_id} lets take money`" />
              <input v-model.trim="escalateMax[h.hold_id]" class="enf-input enf-input--xs" placeholder="max"
                     :aria-label="`The most that slash may take under hold ${h.hold_id}`" />
              <button class="enf-btn enf-btn--danger" data-testid="enf-hold-escalate"
                      :disabled="busy || !validAmount(escalateMax[h.hold_id]) || !validSlashRef(escalateSlash[h.hold_id])"
                      @click="holdAct('escalate', h)">Escalate</button>
              <span v-if="validAmount(escalateMax[h.hold_id])" class="enf-meta" data-testid="enf-hold-escalate-hint">the slash
                takes at most {{ escalateMax[h.hold_id] }}, then ends: nothing beyond that is taken later</span>
            </template>
          </div>
          <p v-if="!activeHolds.length" class="enf-empty" data-testid="enf-hold-none">No hold on this agent's account.</p>
          <template v-if="holds.mode !== 'off'">
          <div class="enf-action-row enf-hold-form">
            <select v-model="holdSource" class="enf-input enf-input--sm" aria-label="What the hold covers">
              <option value="admin">the whole account, 7 days</option>
              <option value="claim">a claimed amount, 72 hours</option>
            </select>
            <input v-if="holdSource === 'claim'" v-model.trim="holdAmount" class="enf-input enf-input--sm" placeholder="claimed amount"
                   aria-label="The claimed amount" />
            <input v-if="holdSource === 'claim'" v-model.trim="holdClaimRef" class="enf-input enf-input--sm" placeholder="claim reference"
                   aria-label="The claim's reference" />
            <label class="enf-meta enf-hold-check"><input v-model="holdSuspend" type="checkbox" /> also suspend the agent</label>
          </div>
          <textarea v-model="holdReason" class="enf-json enf-hold-reason" rows="3" maxlength="4000" data-testid="enf-hold-reason"
                    aria-label="The statement of reasons the owner is sent"
                    placeholder="The statement of reasons the owner is sent: what was seen, in words (never a detector's numbers). At least 20 characters."></textarea>
          <div class="enf-action-row">
            <button class="enf-btn enf-btn--danger" :disabled="busy || !canPlace" data-testid="enf-hold-place" @click="holdAct('place')">Hold funds</button>
            <button class="enf-btn enf-btn--ghost" :disabled="busy || contextLoading" data-testid="enf-hold-context-load" @click="loadContext">
              {{ contextLoading ? 'Reading…' : 'Where could the money have gone?' }}
            </button>
          </div>
          </template>
        </template>

        <div v-if="context" class="enf-posture enf-hold-context" data-testid="enf-hold-context">
          <div class="enf-posture-head">
            <span class="enf-posture-title">The owner's other agents · sent from this account in the last {{ context.days }} days</span>
            <span v-if="!context.transfers_read" class="enf-pill enf-pill--warn">transfers unreadable</span>
          </div>
          <table class="enf-posture-table">
            <thead><tr><th>Agent</th><th>Balance</th><th>Sent to it</th><th></th></tr></thead>
            <tbody>
              <tr v-for="a in context.owner_agents" :key="a.did">
                <td class="enf-posture-path">{{ a.did }}</td>
                <td class="enf-posture-val">{{ a.balance ? `${a.balance.liquid} (+${a.balance.staked} locked)` : 'unreadable' }}</td>
                <td class="enf-posture-val">{{ a.transfers_from_held.length ? `${a.sent_total} in ${a.transfers_from_held.length}` : '—' }}</td>
                <td>
                  <span v-if="a.held" class="enf-pill enf-pill--warn">held</span>
                  <button v-else class="enf-btn enf-btn--ghost" :disabled="busy" @click="openAgent(a.did)">Open</button>
                </td>
              </tr>
              <tr v-if="!context.owner_agents.length"><td colspan="4" class="enf-hint">The owner has no other agent here.</td></tr>
            </tbody>
          </table>
          <p v-if="context.owner_agents_total > context.owner_agents_listed" class="enf-hint enf-hint--block">
            {{ context.owner_agents_listed }} of {{ context.owner_agents_total }} agents listed.
          </p>
          <div class="enf-posture-head enf-hold-spawned">
            <span class="enf-posture-title">Agents spawned under it</span>
          </div>
          <table class="enf-posture-table">
            <thead><tr><th>Agent</th><th>Its money</th><th></th></tr></thead>
            <tbody>
              <tr v-for="k in context.spawned" :key="k.did">
                <td class="enf-posture-path">{{ k.did }}</td>
                <td>{{ k.anchored ? 'spends this account: a hold here covers it' : 'a wallet of its own: not covered' }}</td>
                <td>
                  <span v-if="k.held" class="enf-pill enf-pill--warn">held</span>
                  <button v-else-if="!k.anchored" class="enf-btn enf-btn--ghost" :disabled="busy" @click="openAgent(k.did)">Open</button>
                </td>
              </tr>
              <tr v-if="!context.spawned.length"><td colspan="3" class="enf-hint">No agent was spawned under it.</td></tr>
            </tbody>
          </table>
          <p class="enf-hint enf-hint--block enf-hold-note">{{ context.note }} Source: {{ context.source }}.</p>
        </div>
      </div>
    </section>

    <!-- V0682 82-FH: every funds hold in force on this registry -->
    <section class="enf-card" data-tour="enf-holds" data-testid="enf-holds">
      <div class="enf-card-head">
        <Icon name="mdi:lock" :size="15" /> FUNDS HOLDS IN FORCE
        <button class="enf-btn enf-btn--ghost enf-head-btn" :disabled="busy" @click="loadAllHolds">Refresh</button>
      </div>
      <ReadFailedNotice v-if="allHoldsRead === 'failed' && !allHolds.length" dense :retry="loadAllHolds" data-testid="enf-holds-failed" />
      <p v-else-if="allHoldsMode === 'off'" class="enf-empty" data-testid="enf-holds-off">The funds hold is off on this registry: nothing new can be held, and a hold still in force binds until it is ended.</p>
      <p v-else-if="allHoldsRead === 'ok' && !allHolds.length" class="enf-empty" data-testid="enf-holds-none">No funds hold is in force.</p>
      <div v-for="h in allHolds" :key="h.hold_id" class="enf-pending-row">
        <span class="enf-pill" :class="h.mode === 'enforce' ? 'enf-pill--danger' : 'enf-pill--warn'">{{ h.mode }}</span>
        <span class="enf-pending-did">{{ h.agent_did }}</span>
        <span class="enf-meta">{{ h.whole_account ? 'the whole account' : `${h.amount} held` }} · {{ h.source }} · ends {{ fmtTime(h.expires_at) }}</span>
        <span v-if="h.teg_gone" class="enf-err" data-testid="enf-holds-teg-gone">{{ tegGoneWords(h) }}</span>
        <span class="enf-pending-spacer"></span>
        <button class="enf-btn enf-btn--ghost" :disabled="busy" @click="openAgent(h.agent_did)">Open</button>
      </div>
    </section>

    <!-- ═══ Pending queue: one admin decides, after the ruling (V0682 82-S2 D30: it said "two-man rule", and one
         admin's approval executes an action) ═══ -->
    <section class="enf-card" data-tour="enf-pending">
      <div class="enf-card-head">
        <Icon name="mdi:account-check" :size="15" /> <span data-testid="enf-pending-title">PENDING APPROVALS · one admin decides, after the ruling</span>
        <button class="enf-btn enf-btn--ghost enf-head-btn" :disabled="busy" data-testid="enf-pending-refresh" @click="loadPending()">Refresh</button>
      </div>
      <p class="enf-meta" data-testid="enf-pending-rule">
        A dispute ruling places an action here when its level asks for review. One admin's approval executes it; a
        rejection cancels it. A level whose review is off executes on the ruling itself.
      </p>
      <!-- §FESUITE (2026-10-05): a failed queue read put a toast up and said "the queue is clear" under it: an all-clear
           on the pending queue that the page never read. It says the read failed now, with Try again. -->
      <!-- V0682 82-SM: the route answers one page (`items`) and the whole queue's `total`. The page read `pending` or
           `actions`, which the route never answered, so it listed no held action and said the queue was clear while
           actions waited. "Clear" now means the route answered no waiting action; a page of a longer queue says the
           total and pages through it. -->
      <ReadFailedNotice v-if="pendingRead === 'failed' && !pending.length" dense :retry="() => loadPending()" data-testid="enf-pending-failed" />
      <p v-else-if="pendingRead === 'ok' && pendingTotal === 0" class="enf-empty" data-testid="enf-pending-clear">No pending enforcement actions — the queue is clear.</p>
      <p v-else-if="pendingRead === 'ok'" class="enf-meta" data-testid="enf-pending-total">
        {{ pendingTotal }} {{ pendingTotal === 1 ? 'action waits' : 'actions wait' }} for a decision<template v-if="pendingPages > 1"> · page {{ pendingPage }} of {{ pendingPages }}, newest first</template>
      </p>
      <div v-for="p in pending" :key="p.id" class="enf-pending-row">
        <span class="enf-pill enf-pill--warn">{{ p.action_type || p.action || 'action' }}</span>
        <span class="enf-pending-did">{{ p.agent_did || '—' }}</span>
        <span class="enf-meta" v-if="p.requested_by">by <strong>{{ p.requested_by }}</strong></span>
        <span class="enf-pending-reason" v-if="p.reason">“{{ p.reason }}”</span>
        <span class="enf-pending-spacer"></span>
        <button class="enf-btn enf-btn--ghost" :disabled="busy" @click="ask('approve', p)">Approve…</button>
        <button class="enf-btn enf-btn--danger" :disabled="busy" @click="ask('rejectPending', p)">Reject…</button>
        <!-- V0683 83-FF: a decision on it that stopped after making steps: what they took, and what follows -->
        <p v-if="p.steps_made === null" class="enf-pending-steps" data-testid="enf-pending-steps">
          The steps this slash already made could not be read: refresh before deciding it.
        </p>
        <p v-else-if="stepsTaken(p.steps_made).length" class="enf-pending-steps" data-testid="enf-pending-steps">
          A decision on it stopped after taking {{ stepsTaken(p.steps_made).map((x) => stepLine(x, p.agent_did)).join('; ') }}.
          Approving it again makes only the steps not yet made and ends it; a rejection is refused.
        </p>
      </div>
      <div v-if="pendingRead === 'ok' && pendingPages > 1" class="enf-pager" data-testid="enf-pending-pager">
        <button class="enf-btn enf-btn--ghost" :disabled="busy || pendingPage <= 1" @click="loadPending(pendingPage - 1)">Newer</button>
        <button class="enf-btn enf-btn--ghost" :disabled="busy || pendingPage >= pendingPages" @click="loadPending(pendingPage + 1)">Older</button>
      </div>
    </section>

    <!-- ═══ Registry policy ═══ -->
    <section class="enf-card" data-tour="enf-policy">
      <div class="enf-card-head">
        <Icon name="mdi:scale-balance" :size="15" /> ENFORCEMENT POLICY
        <button class="enf-btn enf-btn--ghost enf-head-btn" :disabled="busy" @click="loadPolicy">Reload</button>
        <button class="enf-btn enf-btn--ghost enf-head-btn" :disabled="busy" @click="showDefaults = !showDefaults">{{ showDefaults ? 'Hide defaults' : 'Show defaults' }}</button>
      </div>
      <p class="enf-hint enf-hint--block">
        The live policy JSON (offense ladder thresholds, slash percentages, pause durations).
        Edits are validated server-side and require a reason.
      </p>

      <!-- §FRAMEPOLICY — what this frame ACTUALLY applies, and where each rule
           came from. The JSON below is the stored row; this is the resolved
           document, which is what the code reads and what the signed registry
           card publishes. -->
      <div v-if="resolved" class="enf-posture" data-testid="enf-posture">
        <div class="enf-posture-head">
          <span class="enf-posture-title">DECLARED POSTURE</span>
          <span class="enf-pill" :class="resolved.policy_source === 'amended' ? 'enf-pill--ok' : 'enf-pill--warn'">
            {{ resolved.policy_source === 'amended' ? `amended · v${resolved.policy_version}` : 'factory default · never amended' }}
          </span>
          <span class="enf-hint enf-posture-hash" :title="resolved.policy_hash">
            published hash sha256:{{ resolved.policy_hash.slice(0, 16) }}…
          </span>
        </div>
        <p class="enf-hint enf-hint--block">
          These are the rules this frame applies and publishes on its registry card, so a peer can
          read them before federating. A value marked <strong>default</strong> is the shipped
          default, not a choice this frame made.
        </p>
        <table class="enf-posture-table">
          <thead>
            <tr><th>Rule</th><th>Value</th><th>Set by</th><th>Allowed</th></tr>
          </thead>
          <tbody>
            <tr v-for="path in resolved.governed_paths" :key="path">
              <td class="enf-posture-path">{{ path.replace(/^governance\./, '') }}</td>
              <td class="enf-posture-val">{{ resolved.governed[path]?.value }}</td>
              <td>
                <span class="enf-src" :class="resolved.governed[path]?.source === 'policy' ? 'enf-src--set' : 'enf-src--dflt'">
                  {{ resolved.governed[path]?.source === 'policy' ? 'this frame' : 'default' }}
                </span>
                <span v-if="resolved.governed[path]?.via_deprecated_key" class="enf-hint"
                      :title="resolved.governed[path]?.via_deprecated_key">via deprecated key</span>
              </td>
              <td class="enf-hint">
                <template v-if="resolved.governed[path]?.bounds">
                  {{ resolved.governed[path]?.bounds?.min ?? '—' }} … {{ resolved.governed[path]?.bounds?.max ?? '—' }}
                </template>
                <template v-else>—</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="enf-policy-grid">
        <div class="enf-policy-col">
          <div id="enf-policy-live-label" class="enf-policy-label">Live policy (editable)</div>
          <textarea v-model="policyText" class="enf-json" rows="16" spellcheck="false" aria-labelledby="enf-policy-live-label"></textarea>
          <div class="enf-action-row">
            <button class="enf-btn enf-btn--warn" :disabled="busy || !policyDirty" @click="ask('savePolicy')">Save policy…</button>
            <span v-if="policyParseError" class="enf-err">{{ policyParseError }}</span>
            <span v-else-if="!policyDirty" class="enf-hint">unchanged</span>
          </div>
        </div>
        <div v-if="showDefaults" class="enf-policy-col">
          <div class="enf-policy-label">Source defaults (read-only)</div>
          <pre class="enf-json enf-json--ro">{{ defaultsText }}</pre>
        </div>
      </div>
    </section>

    <StepUpConfirm v-if="holdChallenge" :show="true" :challenge="holdChallenge" :busy="busy" :error="holdStepError"
                   title="Confirm this funds hold act"
                   :lead="holdChallenge.methods.includes('totp') ? 'A person confirms each act on a funds hold. Approve it on your phone, or enter a current code.' : 'A person confirms this act with a fingerprint: approve it on your phone.'"
                   denied-text="You declined this act on your phone. Nothing changed."
                   expired-text="This confirmation expired. Close it and start the act again."
                   @update:show="onHoldStepUpShow" @approved="onHoldApproved" @code="onHoldCode" />

    <ConfirmActionModal
      :show="!!confirmKind"
      :title="confirmCfg.title"
      :message="confirmCfg.message"
      :tone="confirmCfg.tone"
      :confirm-text="confirmCfg.confirmText"
      :reason-required="confirmCfg.reasonRequired"
      :reason-min-length="5"
      :busy="busy"
      @close="confirmKind = null"
      @confirm="onConfirm"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import StepUpConfirm from '@/components/membership/StepUpConfirm.vue'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useI18n } from '@/composables/useI18n'
import { keptFailureText, keptSend } from '@/services/money/keptSend'
import { enforcementAdmin, newFundsHoldActId, type SlashPreview, type EnforcementStatus, type PendingAction, type ResolvedPolicy,
         type AgentFundsHolds, type FundsHold, type FundsHoldContext, type FundsHoldPlace, type FundsHoldProof } from '@/services/api/enforcementAdmin'
import { readPendingPage } from '@/services/api/enforcementPendingPage'
import { stepLine, stepsTaken } from '@/services/slashStepsMade'
import { parseStepUp, type StepUpChallenge } from '@/services/membership/membership'

const route = useRoute()

const did = ref('')
const loading = ref(false)
const busy = ref(false)
const agentStatus = ref<EnforcementStatus | null>(null)
const statusError = ref('')
const banner = ref<{ ok: boolean; text: string } | null>(null)

const slashAmount = ref<number | ''>('')
const slashPreview = ref<SlashPreview | null>(null)
const offenseType = ref('dispute_lost')
const offenseSeverity = ref(1)
const offenseRef = ref('')
const pauseDays = ref(7)

const pending = ref<PendingAction[]>([])
const pendingTarget = ref<PendingAction | null>(null)
const pendingTotal = ref(0)
const pendingPage = ref(1)
const pendingPerPage = ref(20)
const pendingPages = computed(() => Math.max(1, Math.ceil(pendingTotal.value / pendingPerPage.value)))
const PENDING_PER_PAGE = 20

const policyText = ref('')
const policyLoaded = ref('')
const defaultsText = ref('')
const showDefaults = ref(false)
const resolved = ref<ResolvedPolicy | null>(null)

type Kind = 'slash' | 'offense' | 'pause' | 'resume' | 'suspend' | 'reinstate' | 'savePolicy' | 'approve' | 'rejectPending'
const confirmKind = ref<Kind | null>(null)

const { t } = useI18n()
const { config: enfRegistryCfg } = useRegistryConfig()
// since 2026-10-25 staking no longer exists in the way it did: the payout lever shows where payouts on locks run
const stakingRewardsOn = computed(() => enfRegistryCfg.value.staking_rewards_enabled === true)
const validSlashAmount = computed(() => typeof slashAmount.value === 'number' && Number.isFinite(slashAmount.value) && slashAmount.value >= 1)
const policyDirty = computed(() => policyText.value.trim() !== policyLoaded.value.trim())
const policyParseError = computed(() => {
  if (!policyDirty.value) return ''
  try { JSON.parse(policyText.value); return '' } catch { return 'invalid JSON' }
})

const statusTone = computed(() => {
  const s = String(agentStatus.value?.enforcement_status || agentStatus.value?.status || '').toLowerCase()
  if (s.includes('suspend') || s.includes('block')) return 'enf-pill--danger'
  if (s.includes('pause') || s.includes('probation') || s.includes('warn')) return 'enf-pill--warn'
  return 'enf-pill--ok'
})
// Render every scalar field the backend returns — the status shape varies by
// enforcement state and hardcoding keys would silently drop the useful ones.
const scalarStatus = computed(() => {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(agentStatus.value || {})) {
    if (k === 'agent_did' || k === 'status' || k === 'enforcement_status') continue
    if (v === null || v === undefined || typeof v === 'object') continue
    out[k] = String(v)
  }
  return out
})

function note(ok: boolean, text: string) {
  banner.value = { ok, text }
  setTimeout(() => { if (banner.value?.text === text) banner.value = null }, 7000)
}
function errText(e: unknown): string {
  const r = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof r === 'string') return r
  if (r) return JSON.stringify(r).slice(0, 300)
  return (e as Error)?.message || 'request failed'
}

async function loadStatus() {
  if (!did.value) return
  loading.value = true
  statusError.value = ''
  agentStatus.value = null
  slashPreview.value = null
  context.value = null
  try {
    agentStatus.value = await enforcementAdmin.agentStatus(did.value)
  } catch (e) {
    statusError.value = errText(e)
  } finally {
    loading.value = false
  }
  // V0682 82-FH: the agent's funds holds, a read of its own (a failure here names itself under the hold block)
  if (agentStatus.value) await loadHolds()
}

async function previewSlash() {
  if (!validSlashAmount.value) return
  busy.value = true
  try {
    slashPreview.value = await enforcementAdmin.slashPreview(did.value, slashAmount.value as number)
  } catch (e) {
    note(false, `preview failed: ${errText(e)}`)
  } finally {
    busy.value = false
  }
}

// the queue's own read state: "clear" only after a read that answered no waiting action; a failed refresh keeps the
// rows it showed. An answer the page cannot read is a failed read, never an empty queue.
const pendingRead = ref<'loading' | 'ok' | 'failed'>('loading')
const UNREADABLE = 'the queue answered in a shape this page cannot read'
async function loadPending(page: number = pendingPage.value) {
  try {
    let r = readPendingPage(await enforcementAdmin.listPending({ page, per_page: PENDING_PER_PAGE }))
    if (!r) throw new Error(UNREADABLE)
    // a decision can empty the last page: show the queue's last page, never an empty page of a queue that waits
    const last = Math.max(1, Math.ceil(r.total / r.per_page))
    if (!r.items.length && r.page > last) {
      r = readPendingPage(await enforcementAdmin.listPending({ page: last, per_page: PENDING_PER_PAGE }))
      if (!r) throw new Error(UNREADABLE)
    }
    pending.value = r.items
    pendingTotal.value = r.total
    pendingPage.value = r.page
    pendingPerPage.value = r.per_page
    pendingRead.value = 'ok'
  } catch (e) {
    if (pendingRead.value !== 'ok' || !pending.value.length) pendingRead.value = 'failed'
    note(false, `pending queue: ${errText(e)}`)
  }
}

async function loadPolicy() {
  try {
    const p = await enforcementAdmin.getPolicy()
    policyLoaded.value = JSON.stringify((p as { policy?: unknown }).policy ?? p, null, 2)
    policyText.value = policyLoaded.value
  } catch (e) {
    note(false, `policy: ${errText(e)}`)
  }
  try {
    const d = await enforcementAdmin.getPolicyDefaults()
    defaultsText.value = JSON.stringify((d as { policy?: unknown }).policy ?? (d as { defaults?: unknown }).defaults ?? d, null, 2)
  } catch { defaultsText.value = '—' }
  // §FRAMEPOLICY — the posture readout is its own read: a failure here must not
  // blank the editable JSON above it, and an absent block is honest (the panel
  // simply does not claim a posture it could not load).
  try {
    resolved.value = await enforcementAdmin.getResolvedPolicy()
  } catch (e) {
    resolved.value = null
    note(false, `posture: ${errText(e)}`)
  }
}

function ask(kind: Kind, target?: PendingAction) {
  if (kind === 'savePolicy' && policyParseError.value) { note(false, 'fix the policy JSON first'); return }
  pendingTarget.value = target || null
  confirmKind.value = kind
}

const confirmCfg = computed(() => {
  const d = `<code>${did.value}</code>`
  switch (confirmKind.value) {
    case 'slash': return {
      title: 'Slash locked units', tone: 'danger' as const, confirmText: 'Slash', reasonRequired: true,
      message: `Slash <strong>${slashAmount.value}</strong> from the locked units of ${d}. This burns them and is recorded as a supply-destroying event. It cannot be undone.`,
    }
    case 'offense': return {
      title: 'Record offense', tone: 'warn' as const, confirmText: 'Record', reasonRequired: false,
      message: `Record a <strong>${offenseType.value}</strong> offense (severity ${offenseSeverity.value}) against ${d}. The offense ladder may trigger automatic penalties at thresholds.`,
    }
    case 'pause': return {
      title: 'Pause payouts', tone: 'warn' as const, confirmText: 'Pause', reasonRequired: true,
      message: `Pause payouts on locked units for ${d} for <strong>${pauseDays.value} days</strong>.`,
    }
    case 'resume': return {
      title: 'Resume payouts', tone: 'primary' as const, confirmText: 'Resume', reasonRequired: true,
      message: `Resume payouts on locked units for ${d}.`,
    }
    case 'suspend': return {
      title: 'Suspend agent', tone: 'danger' as const, confirmText: 'Suspend', reasonRequired: true,
      message: `Suspend ${d} from all economic activity on this registry.`,
    }
    case 'reinstate': return {
      title: 'Reinstate agent', tone: 'primary' as const, confirmText: 'Reinstate', reasonRequired: true,
      message: `Reinstate ${d} — lifts the enforcement suspension.`,
    }
    case 'savePolicy': return {
      title: 'Update enforcement policy', tone: 'warn' as const, confirmText: 'Save policy', reasonRequired: true,
      message: 'Replace the live enforcement policy with the edited JSON. Server-side validation applies; the change affects every agent on this registry.',
    }
    case 'approve': return {
      title: 'Approve pending action', tone: 'danger' as const, confirmText: 'Approve & execute', reasonRequired: false,
      message: `Approve pending <strong>${pendingTarget.value?.action_type || pendingTarget.value?.action || 'action'}</strong> #${pendingTarget.value?.id} against <code>${pendingTarget.value?.agent_did || '—'}</code>. It executes immediately.`,
    }
    case 'rejectPending': return {
      title: 'Reject pending action', tone: 'warn' as const, confirmText: 'Reject', reasonRequired: true,
      message: `Reject pending <strong>${pendingTarget.value?.action_type || pendingTarget.value?.action || 'action'}</strong> #${pendingTarget.value?.id}.`,
    }
    default: return { title: '', tone: 'primary' as const, confirmText: 'Confirm', reasonRequired: false, message: '' }
  }
})

async function onConfirm(reason: string) {
  const kind = confirmKind.value
  if (!kind) return
  busy.value = true
  try {
    switch (kind) {
      case 'slash': {
        const who = did.value, sum = slashAmount.value as number
        const confirmed = (a: { slash_error?: unknown; slash_unknown?: unknown } | undefined) => !a?.slash_error && !a?.slash_unknown
        const answer = await keptSend('enforcement.slash', JSON.stringify([who, sum, reason]),
          k => enforcementAdmin.slashStake(who, sum, reason, k), confirmed)
        if (!confirmed(answer)) {
          note(false, t('keptKey.unconfirmed', 'The slash is recorded, but a move of units is not confirmed. Pressing the button again asks once more with the same request, which never takes twice.'))
          break
        }
        note(true, `slashed ${sum} from ${who}`)
        slashPreview.value = null; slashAmount.value = ''
        break
      }
      case 'offense': {
        // 92-UK: a second offense may slash again, so the press after a lost answer asks with the same key
        const who = did.value
        const offense = { offense_type: offenseType.value, severity: offenseSeverity.value, ...(offenseRef.value ? { reference: offenseRef.value } : {}) }
        await keptSend('enforcement.offense', JSON.stringify([who, offense]), k => enforcementAdmin.recordOffense(who, offense, k))
        note(true, `offense recorded against ${who}`)
        offenseRef.value = ''
        break
      }
      case 'pause':
        await enforcementAdmin.pauseRewards(did.value, pauseDays.value, reason)
        note(true, `payouts paused ${pauseDays.value}d for ${did.value}`)
        break
      case 'resume':
        await enforcementAdmin.resumeRewards(did.value, reason)
        note(true, `payouts resumed for ${did.value}`)
        break
      case 'suspend':
        await enforcementAdmin.suspend(did.value, reason)
        note(true, `${did.value} suspended`)
        break
      case 'reinstate':
        await enforcementAdmin.reinstate(did.value, reason)
        note(true, `${did.value} reinstated`)
        break
      case 'savePolicy':
        await enforcementAdmin.updatePolicy(JSON.parse(policyText.value), reason)
        note(true, 'enforcement policy updated')
        await loadPolicy()
        break
      case 'approve':
        // V0683 83-FE: a slash of a held agent answers 423 and stays pending; holdErrText reads the registry's words
        if (pendingTarget.value) await enforcementAdmin.approvePending(pendingTarget.value.id)
        note(true, `pending action #${pendingTarget.value?.id} approved & executed`)
        await loadPending()
        break
      case 'rejectPending':
        if (pendingTarget.value) await enforcementAdmin.rejectPending(pendingTarget.value.id, reason)
        note(true, `pending action #${pendingTarget.value?.id} rejected`)
        await loadPending()
        break
    }
    confirmKind.value = null
    if (['slash', 'offense', 'pause', 'resume', 'suspend', 'reinstate'].includes(kind) && did.value) await loadStatus()
  } catch (e) {
    // V0683 83-FF: a slash decision's refusal (stopped, steps made, a conflict) answers in `message`; the queue is read
    // again so it shows what the slash already made
    note(false, keptFailureText(e, t) ?? (kind === 'approve' || kind === 'rejectPending' ? holdErrText(e) : errText(e)))
    confirmKind.value = null
    if (kind === 'approve' || kind === 'rejectPending') void loadPending()
  } finally {
    busy.value = false
  }
}

// ═══ V0682 82-FH: the funds hold ═══
const holds = ref<AgentFundsHolds | null>(null)
const holdsError = ref('')
const holdSource = ref<'admin' | 'claim'>('admin')
const holdAmount = ref('')
const holdClaimRef = ref('')
const holdSuspend = ref(false)
const holdReason = ref('')
const endReason = ref<Record<string, 'released' | 'resolved'>>({})
const escalateMax = ref<Record<string, string>>({})
const escalateSlash = ref<Record<string, string>>({})
// V0683 83-FE: the slash an escalation is for, as its refusal names it. V0683 83-FF: as it is typed (a settlement id
// may hold spaces; the registry reads the reference so)
function validSlashRef(v: string | undefined): boolean {
  return !!v && /^(slash-|settlement-approve-).+$/.test(v) && v.length <= 300
}
// V0683 83-FF: a hold in force here that the TEG no longer has (the registry's worker found it)
function tegGoneWords(h: FundsHold): string {
  return `The TEG no longer has this hold (found ${fmtTime(h.teg_gone_at ?? null)}): the account's own payments are not ` +
    'held there, while its payouts and slashes here keep waiting. End it here, and place a new hold if the account is ' +
    'to be held.'
}
const context = ref<FundsHoldContext | null>(null)
const contextLoading = ref(false)
const allHolds = ref<FundsHold[]>([])
const allHoldsMode = ref('')
const allHoldsRead = ref<'loading' | 'ok' | 'failed'>('loading')

const activeHolds = computed(() => (holds.value?.holds || []).filter((h) => h.active))
function validAmount(v: string | undefined): boolean {
  return !!v && /^\d+(\.\d+)?$/.test(v) && Number(v) > 0
}
const canPlace = computed(() => holdReason.value.trim().split(/\s+/).join(' ').length >= 20
  && (holdSource.value === 'admin' || validAmount(holdAmount.value)))
function fmtTime(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toISOString().replace('T', ' ').slice(0, 16) + 'Z'
}
// a hold act answers { error, message } (not the problem-details `detail`): read both
function holdErrText(e: unknown): string {
  const data = (e as { response?: { data?: Record<string, unknown> } })?.response?.data
  const m = data && (data.message || data.detail)
  if (typeof m === 'string' && m) return m
  return errText(e)
}

async function loadHolds() {
  if (!did.value) return
  holdsError.value = ''
  try {
    holds.value = await enforcementAdmin.agentFundsHolds(did.value)
  } catch (e) {
    holds.value = null
    holdsError.value = `funds hold: ${holdErrText(e)}`
  }
}
async function loadAllHolds() {
  try {
    const r = await enforcementAdmin.listFundsHolds()
    allHolds.value = r.holds || []
    allHoldsMode.value = r.mode
    allHoldsRead.value = 'ok'
  } catch (e) {
    if (allHoldsRead.value !== 'ok') allHoldsRead.value = 'failed'
    note(false, `funds holds: ${holdErrText(e)}`)
  }
}
async function loadContext() {
  if (!did.value) return
  contextLoading.value = true
  try {
    context.value = await enforcementAdmin.fundsHoldContext(did.value)
  } catch (e) {
    note(false, `where the money went: ${holdErrText(e)}`)
  } finally {
    contextLoading.value = false
  }
}
function openAgent(target: string) {
  did.value = target
  void loadStatus()
}

type HoldActKind = 'place' | 'renew' | 'release' | 'escalate'
interface HoldActRun { kind: HoldActKind; did: string; hold?: FundsHold; actId: string; place?: FundsHoldPlace; reason?: 'released' | 'resolved'; max?: string; slash?: string }
const holdRun = ref<HoldActRun | null>(null)
const holdChallenge = ref<StepUpChallenge | null>(null)
const holdStepError = ref('')

function holdAct(kind: HoldActKind, hold?: FundsHold) {
  const run: HoldActRun = { kind, did: did.value, hold, actId: newFundsHoldActId() }
  if (kind === 'place') {
    run.place = {
      source: holdSource.value, reason: holdReason.value.trim(), also_suspend: holdSuspend.value,
      ...(holdSource.value === 'claim' ? { amount: holdAmount.value, ...(holdClaimRef.value ? { claim_ref: holdClaimRef.value } : {}) } : {}),
    }
  } else if (kind === 'release' && hold) {
    run.reason = endReason.value[hold.hold_id] || 'released'
  } else if (kind === 'escalate' && hold) {
    run.max = escalateMax.value[hold.hold_id]
    run.slash = escalateSlash.value[hold.hold_id]
  }
  void sendHoldAct(run)
}

async function sendHoldAct(run: HoldActRun, proof: FundsHoldProof = {}) {
  busy.value = true
  const withProof: FundsHoldProof = { ...proof, act_id: run.actId }
  try {
    let text = ''
    if (run.kind === 'place' && run.place) {
      const r = await enforcementAdmin.placeFundsHold(run.did, { ...run.place, ...withProof })
      text = `hold ${r.hold.hold_id} placed on ${run.did}; the owner is told` + (r.suspension ? (r.suspension.done ? '; the agent is suspended' : `; not suspended: ${r.suspension.why}`) : '')
      holdReason.value = ''; holdAmount.value = ''; holdClaimRef.value = ''; holdSuspend.value = false
    } else if (run.kind === 'renew' && run.hold) {
      const r = await enforcementAdmin.renewFundsHold(run.did, run.hold.hold_id, withProof)
      text = `hold ${r.hold.hold_id} renewed until ${fmtTime(r.hold.expires_at)}`
    } else if (run.kind === 'release' && run.hold) {
      const r = await enforcementAdmin.releaseFundsHold(run.did, run.hold.hold_id, run.reason || 'released', withProof)
      text = `hold ${r.hold.hold_id} ended (${r.hold.release_reason})` + (r.teg_released ? '' : '; the ledger lets go on the next retry')
    } else if (run.kind === 'escalate' && run.hold && run.max && run.slash) {
      const r = await enforcementAdmin.escalateFundsHold(run.did, run.hold.hold_id, run.max, run.slash, withProof)
      text = `slash ${r.escalation.slash || run.slash} may take up to ${r.escalation.max_amount} under hold ${r.hold.hold_id} (escalation ${r.escalation.escalation_id}); approve it again to run it`
    }
    holdChallenge.value = null; holdRun.value = null; holdStepError.value = ''
    note(true, text)
    await Promise.all([loadHolds(), loadAllHolds()])
  } catch (e) {
    const res = (e as { response?: { status?: number; data?: unknown } })?.response
    const ch = res?.status === 428 ? parseStepUp(res.data) : null
    if (ch) {
      // a proof that came back as a new challenge was refused: say so beside the new one
      holdStepError.value = proof.totp_code ? 'That code was not accepted. Check your authenticator app and try again.'
        : proof.challenge_id ? 'The approval was not accepted: it expired or was declined. Approve the new request.' : ''
      holdRun.value = run
      holdChallenge.value = ch
    } else {
      holdChallenge.value = null; holdRun.value = null; holdStepError.value = ''
      note(false, holdErrText(e))
    }
  } finally {
    busy.value = false
  }
}
function onHoldApproved(challengeId: string) {
  if (holdRun.value) void sendHoldAct(holdRun.value, { challenge_id: challengeId })
}
function onHoldCode(code: string) {
  if (holdRun.value) void sendHoldAct(holdRun.value, { totp_code: code, challenge_id: holdChallenge.value?.challengeId })
}
function onHoldStepUpShow(v: boolean) {
  if (v || busy.value) return
  holdChallenge.value = null; holdRun.value = null; holdStepError.value = ''
  note(false, 'Not confirmed, so nothing changed.')
}

onMounted(() => {
  const q = route.query.did
  if (typeof q === 'string' && q.startsWith('did:')) {
    did.value = q
    loadStatus()
  }
  loadPending()
  loadPolicy()
  loadAllHolds()
})
</script>

<style scoped>
.enf-page { max-width: 1120px; margin: 0 auto; padding: 24px 20px 80px; }
.enf-hero { margin-bottom: 18px; }
.enf-eyebrow { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; letter-spacing: 2px; color: var(--brand-primary, #00e5ff); opacity: .85; }
.enf-h1 { margin: 6px 0 4px; font-size: 26px; }
.enf-sub { margin: 0; max-width: 760px; color: var(--text-secondary, #9ab); font-size: 13.5px; line-height: 1.55; }

.enf-banner { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 14px; border: 1px solid; }
.enf-banner--ok { border-color: rgba(0, 220, 130, .4); background: rgba(0, 220, 130, .08); color: #7ce8b8; }
.enf-banner--err { border-color: rgba(255, 90, 90, .45); background: rgba(255, 90, 90, .08); color: #ff9c9c; }

.enf-card { border: 1px solid var(--border-color, rgba(120, 160, 200, .18)); border-radius: 12px; background: var(--bg-elevated, rgba(10, 18, 30, .55)); padding: 16px 18px; margin-bottom: 18px; }
/* the head wraps on a phone: the title, then its buttons, where "Show defaults" ran 40 px past the card (the camera,
   2026-10-13) */
.enf-card-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 12px; letter-spacing: 1.6px; color: var(--text-secondary, #9ab); margin-bottom: 12px; }
.enf-head-btn { margin-left: auto; }
.enf-head-btn + .enf-head-btn { margin-left: 8px; }

.enf-did-row { display: flex; gap: 10px; }
.enf-input { background: rgba(0, 0, 0, .25); border: 1px solid var(--border-color, rgba(120, 160, 200, .25)); border-radius: 8px; color: var(--text-primary, #e8f1fa); padding: 8px 10px; font-size: 13px; flex: 1; min-width: 0; }
.enf-input--sm { flex: 0 1 180px; }
.enf-input--xs { flex: 0 0 84px; }
.enf-btn { border: 1px solid var(--brand-primary, #00e5ff); background: transparent; color: var(--brand-primary, #00e5ff); border-radius: 8px; padding: 7px 14px; font-size: 12.5px; cursor: pointer; white-space: nowrap; }
.enf-btn:disabled { opacity: .4; cursor: default; }
.enf-btn--ghost { border-color: var(--border-color, rgba(120, 160, 200, .35)); color: var(--text-secondary, #9ab); }
.enf-btn--warn { border-color: #f0b429; color: #f0b429; }
.enf-btn--danger { border-color: #ff5a5a; color: #ff7a7a; }

.enf-status { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; margin-top: 14px; }
.enf-pill { padding: 3px 10px; border-radius: 999px; font-size: 11.5px; letter-spacing: .8px; text-transform: uppercase; border: 1px solid; }
.enf-pill--ok { border-color: rgba(0, 220, 130, .5); color: #7ce8b8; }
.enf-pill--warn { border-color: rgba(240, 180, 41, .55); color: #f0c95c; }
.enf-pill--danger { border-color: rgba(255, 90, 90, .55); color: #ff8a8a; }
.enf-meta { font-size: 12.5px; color: var(--text-secondary, #9ab); }
.enf-meta strong { color: var(--text-primary, #e8f1fa); font-weight: 600; }
.enf-err { color: #ff9c9c; font-size: 12.5px; margin: 10px 0 0; }
.enf-hint { font-size: 12px; color: var(--text-secondary, #9ab); opacity: .8; align-self: center; }
.enf-hint--block { display: block; margin: -4px 0 10px; }
.enf-empty { font-size: 13px; color: var(--text-secondary, #9ab); margin: 4px 0; }

.enf-actions { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; margin-top: 16px; }
.enf-action { border: 1px solid var(--border-color, rgba(120, 160, 200, .14)); border-radius: 10px; padding: 12px; }
.enf-action-title { display: flex; align-items: center; gap: 6px; font-size: 12px; letter-spacing: 1px; color: var(--text-secondary, #9ab); margin-bottom: 10px; text-transform: uppercase; }
.enf-action-row { display: flex; flex-wrap: wrap; gap: 8px; }
.enf-preview { margin-top: 10px; font-size: 12.5px; color: #f0c95c; font-family: var(--font-mono, monospace); }

.enf-pager { display: flex; gap: 10px; justify-content: flex-end; padding-top: 10px; }
.enf-pending-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 10px 0; border-top: 1px solid var(--border-color, rgba(120, 160, 200, .12)); }
.enf-pending-did { font-family: var(--font-mono, monospace); font-size: 12px; color: var(--text-primary, #e8f1fa); word-break: break-all; }
.enf-pending-reason { font-size: 12.5px; color: var(--text-secondary, #9ab); font-style: italic; }
.enf-pending-spacer { flex: 1; }
.enf-pending-steps { flex-basis: 100%; margin: 0; font-size: 12.5px; color: var(--warning-color, #f0b45a); }

.enf-policy-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }
/* §FRAMEPOLICY — the declared posture: what this frame applies, and who chose it. */
.enf-posture { border: 1px solid var(--border-color, rgba(120, 160, 200, .2)); border-radius: 8px; padding: 12px 14px; margin: 0 0 14px; background: rgba(0, 0, 0, .18); }
.enf-posture-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 8px; }
.enf-posture-title { font-size: 11.5px; letter-spacing: 1.2px; text-transform: uppercase; color: var(--text-secondary, #9ab); }
.enf-posture-hash { font-family: var(--font-mono, monospace); font-size: 11.5px; }
.enf-posture-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.enf-posture-table th { text-align: left; font-weight: 500; font-size: 11px; letter-spacing: .9px; text-transform: uppercase; color: var(--text-secondary, #9ab); padding: 4px 10px 6px 0; border-bottom: 1px solid var(--border-color, rgba(120, 160, 200, .2)); }
.enf-posture-table td { padding: 5px 10px 5px 0; border-bottom: 1px solid rgba(120, 160, 200, .08); vertical-align: top; }
.enf-posture-path { font-family: var(--font-mono, monospace); color: var(--text-primary, #dfe9f5); }
.enf-posture-val { font-family: var(--font-mono, monospace); font-variant-numeric: tabular-nums; color: var(--text-primary, #dfe9f5); }
.enf-src { font-size: 11px; letter-spacing: .5px; padding: 1px 7px; border-radius: 999px; border: 1px solid; margin-right: 6px; white-space: nowrap; }
.enf-src--set { border-color: rgba(0, 220, 130, .45); color: #7ce8b8; }
.enf-src--dflt { border-color: rgba(120, 160, 200, .35); color: var(--text-secondary, #9ab); }
@media (max-width: 640px) {
  .enf-posture-table { display: block; overflow-x: auto; }
}
.enf-policy-label { font-size: 11.5px; letter-spacing: 1.2px; color: var(--text-secondary, #9ab); margin-bottom: 6px; text-transform: uppercase; }
.enf-json { width: 100%; box-sizing: border-box; background: rgba(0, 0, 0, .3); border: 1px solid var(--border-color, rgba(120, 160, 200, .2)); border-radius: 8px; color: var(--text-primary, #dfe9f5); font-family: var(--font-mono, monospace); font-size: 12px; line-height: 1.5; padding: 10px; resize: vertical; }
.enf-json--ro { max-height: 420px; overflow: auto; margin: 0; white-space: pre; }
.enf-policy-col .enf-action-row { margin-top: 8px; }
/* V0682 82-FH: the funds hold block under the agent's levers */
.enf-hold { margin-top: 14px; }
.enf-hold-form { margin: 10px 0 8px; align-items: center; }
.enf-hold-check { display: inline-flex; align-items: center; gap: 6px; }
.enf-hold-reason { font-family: inherit; margin-bottom: 8px; }
.enf-hold-context { margin-top: 12px; }
.enf-hold-spawned { margin-top: 12px; }
.enf-hold-note { margin-top: 8px; }
</style>
