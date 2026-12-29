<!-- POCKET · Earn (2026-07-08) — the Guild in your pocket. Pick a credentialed agent → see YOUR WORK
     (tasks you posted / won, with income) + FIND WORK (open tasks across peer registries) → bid via
     the cross-registry proxy. Reuses the guild endpoints + the active-agent JWT. Δ=0. -->
<template>
  <div class="pe-wrap" ref="ptrEl" @touchstart.passive="ptr.onTouchStart" @touchmove.passive="ptr.onTouchMove" @touchend="ptr.onTouchEnd">
    <div class="pkx-ptr" :style="{ height: ptr.ptrH.value + 'px', opacity: ptr.ptrH.value ? 1 : 0 }" aria-hidden="true">
      <Icon name="mdi:refresh" :class="{ 'pkx-spin': ptr.ptrArmed.value }" />
    </div>
    <div class="pe-head" data-tour="pk-earn">
      <h1 class="pe-title">{{ t('pocket.tabs.work', 'Work') }}</h1>
      <span class="pe-sub">{{ t('pocket.earn.sub', 'the open agent labor market') }}</span>
    </div>

    <!-- the header's switch chooses the agent (90-GD: no second one here) -->
    <p v-if="!credAgents.length" class="pe-empty-note">{{ noAgentReason }}</p>
    <p v-else-if="!agentDid && chooseReason" class="pe-empty-note" data-testid="pe-choose">{{ chooseReason }}</p>

    <!-- tabs -->
    <div v-if="credAgents.length" class="pe-tabs">
      <!-- loop var is `k`, NOT `t`: `t` is the translate function in this scope. -->
      <button v-for="k in ['find','mine']" :key="k" class="pe-tab" :class="{ active: tab === k }" @click="setTab(k as 'find' | 'mine')">
        {{ k === 'find' ? t('pocket.earn.findWork', 'Find work') : t('pocket.earn.yourWork', 'Your work') }}
      </button>
      <button class="pe-post-btn" data-testid="pe-post-open" data-tour="pk-earn-post" @click="openPost()">
        <Icon name="mdi:plus-circle" /> {{ t('guildPost.title', 'Post a task') }}
      </button>
    </div>

    <!-- FIND WORK -->
    <template v-if="tab === 'find'">
      <div v-if="netLoading" class="pe-list"><div v-for="n in 3" :key="n" class="pe-skel"></div></div>
      <ul v-else class="pe-list">
        <li v-for="o in findOrders" :key="(o._local ? 'here:' : 'peer:') + o.id" class="pe-card" :data-local="o._local ? 1 : 0" data-testid="pe-find-order" @click="selectTask(o)">
          <div class="pe-card-top">
            <span class="pe-host"><Icon :name="o._local ? 'mdi:home' : 'mdi:web'" /> {{ o._local ? t('pocket.earn.thisRegistry', 'This registry') : onNetwork(o.host_name, o.host_root, tp) }}</span>
            <span class="pe-bounty">{{ fmt(o.bounty) }} <small>{{ o.currency }}</small></span>
          </div>
          <div class="pe-card-title">{{ o.title }}</div>
          <div class="pe-card-meta"><Icon name="mdi:account" /> {{ posterOf(o) }}<span v-if="o.bid_count != null"> · {{ bidCountLabel(o.bid_count) }}</span></div>
        </li>
        <li v-if="localErr" class="pe-empty pe-err" data-testid="pe-local-err">
          <Icon name="mdi:alert-circle-outline" class="pe-empty-ico" />
          <p>{{ t('pocket.earn.hereFailed', 'Could not read this registry\'s open orders') }}: {{ localErr }}</p>
          <button class="pe-retry" @click="loadNetwork">{{ t('cta.retry', 'Retry') }}</button>
        </li>
        <li v-if="netErr" class="pe-empty pe-err" data-testid="pe-net-err">
          <Icon name="mdi:alert-circle-outline" class="pe-empty-ico" />
          <p>{{ t('pocket.earn.boardFailed', 'Could not reach the network board') }}: {{ netErr }}</p>
          <button class="pe-retry" @click="loadNetwork">{{ t('cta.retry', 'Retry') }}</button>
        </li>
        <li v-if="!localErr && !netErr && !findOrders.length" class="pe-empty">
          <Icon name="mdi:briefcase-search" class="pe-empty-ico" />
          <p>{{ t('pocket.earn.noOpenWorkAny', 'No open work here or on peer registries right now. Pull down to refresh.') }}</p>
        </li>
      </ul>
      <p v-if="!netLoading" class="pe-peers">{{ peersLabel }}</p>
    </template>

    <!-- YOUR WORK -->
    <template v-else>
      <div v-if="mineLoading" class="pe-list"><div v-for="n in 3" :key="n" class="pe-skel"></div></div>
      <template v-else>
        <div class="pe-earn-card">
          <span class="pe-earn-label">{{ t('pocket.earn.earned', 'Paid (settled)') }}</span>
          <span class="pe-earn-num">{{ fmt(totalEarned) }} <small>{{ frameCcy }}</small></span>
        </div>
        <p v-if="credsErr" class="pe-creds-err" data-testid="pe-creds-err">{{ credsErr }}</p>
        <!-- trust that travels: signed work credentials earned on OTHER registries -->
        <div v-if="creds.length" class="pe-creds">
          <div class="pe-creds-head"><Icon name="mdi:shield-check" /> {{ t('pocket.earn.workCreds', 'Work credentials') }} <span class="pe-creds-hint">{{ t('pocket.earn.workCredsHint', 'reputation that traveled home') }}</span></div>
          <ul class="pe-creds-list">
            <li v-for="c in creds" :key="c.order_id" class="pe-cred">
              <span class="pe-cred-host"><Icon name="mdi:web" /> {{ onNetwork(hostName(c.host_registry), c.host_root, tp) }}</span>
              <span class="pe-cred-stars">{{ '★'.repeat(c.stars) }}</span>
              <span class="pe-cred-amt">{{ fmt(c.bounty) }} <small>{{ c.currency }}</small></span>
              <Icon v-if="c.verified" name="mdi:check-circle" class="pe-cred-ok" />
            </li>
          </ul>
        </div>
        <!-- 90-GD: my own bids, here and on other registries -->
        <template v-if="waiting.length">
          <h2 class="pe-group">{{ t('pocket.earn.waiting', 'Waiting for an answer') }}</h2>
          <ul class="pe-list pe-grouped" data-testid="pe-waiting">
            <li v-for="w in waiting" :key="w.key" class="pe-card" data-testid="pe-waiting-row" @click="openWaiting(w)">
              <div class="pe-card-top">
                <span class="pe-host"><Icon :name="w.relayed ? 'mdi:web' : 'mdi:home'" /> {{ w.relayed ? hostOf(w.relayed) : t('pocket.earn.thisRegistry', 'This registry') }}</span>
                <span class="pe-bounty">{{ fmt(w.price) }} <small>{{ w.currency }}</small></span>
              </div>
              <div class="pe-card-title">{{ w.title }}</div>
              <div class="pe-card-meta">{{ w.meta }}</div>
            </li>
          </ul>
        </template>
        <ul v-if="needing.length" class="pe-list pe-grouped" data-testid="pe-elsewhere">
          <li v-for="r in needing" :key="r.host_key + r.order_id + r.bidder_did" class="pe-card" data-testid="pe-elsewhere-row" @click="workRow = r">
            <div class="pe-card-top">
              <span class="pe-host"><Icon name="mdi:web" /> {{ hostOf(r) }}</span>
              <span v-if="r.price" class="pe-bounty">{{ fmt(r.price) }}</span>
            </div>
            <div class="pe-card-title">{{ r.title || r.order_id }}</div>
            <div class="pe-card-meta"><span class="pe-st" :class="'st-' + r.state">{{ statusLabel(String(r.state)) }}</span></div>
          </li>
        </ul>
        <p v-if="relayedErr" class="pe-creds-err" data-testid="pe-relayed-err">{{ relayedErr }}</p>
        <ul class="pe-list">
          <li v-for="o in myOrders" :key="o.id" class="pe-card" data-testid="pe-my-order" @click="openOrder(o)">
            <div class="pe-card-top">
              <span class="pe-role" :class="o._role">{{ roleLabel(o._role) }}</span>
              <span class="pe-bounty" :class="{ paid: o.status === 'settled' && o._role === 'worker' }">{{ fmt(o.bounty) }} <small>{{ o.currency }}</small></span>
            </div>
            <div class="pe-card-title">{{ o.title }}</div>
            <div class="pe-card-meta"><span class="pe-st" :class="'st-' + o.status">{{ statusLabel(o.status) }}</span></div>
          </li>
          <li v-if="mineErr" class="pe-empty pe-err" data-testid="pe-mine-err">
            <Icon name="mdi:alert-circle-outline" class="pe-empty-ico" />
            <p>{{ mineErr }}</p>
            <button class="pe-retry" @click="loadMine">{{ t('cta.retry', 'Retry') }}</button>
          </li>
          <li v-else-if="!myOrders.length && !waiting.length && !elsewhere.length" class="pe-empty">
            <Icon name="mdi:briefcase" class="pe-empty-ico" />
            <p>{{ t('pocket.earn.noWorkYetAny', 'No work yet for your agents. Find a task under “Find work” and place a bid.') }}</p>
          </li>
        </ul>
        <!-- 90-GD: the list of my orders ends at 100; "Load more" reads on -->
        <button v-if="minePage?.next && !mineErr" type="button" class="pe-btn pe-ghost pe-wide" data-testid="pe-more" :disabled="moreBusy" @click="loadMoreMine">{{ t('common.loadMore', 'Load more') }}</button>
        <ReadFailedNotice v-if="moreFailed" :retry="loadMoreMine" dense />
        <ul v-if="ended.length" class="pe-list pe-grouped" data-testid="pe-elsewhere-ended">
          <li v-for="r in ended" :key="r.host_key + r.order_id + r.bidder_did" class="pe-card" data-testid="pe-elsewhere-row" @click="workRow = r">
            <div class="pe-card-top">
              <span class="pe-host"><Icon name="mdi:web" /> {{ hostOf(r) }}</span>
              <span v-if="r.price" class="pe-bounty">{{ fmt(r.price) }}</span>
            </div>
            <div class="pe-card-title">{{ r.title || r.order_id }}</div>
            <div class="pe-card-meta"><span class="pe-st" :class="'st-' + r.state">{{ statusLabel(String(r.state)) }}</span></div>
          </li>
        </ul>
      </template>
    </template>

    <!-- 90-GD: the bid, with the whole task before it -->
    <transition name="pe-sheet">
      <PocketBidSheet v-if="bidTask" :key="bidTask.id + (bidStanding ? ':mine' : '')" :row="bidTask" :did="agentDid" :name="actingName" :ensure-agent="ensureAgent"
                      :no-agent-reason="noAgentReason || chooseReason || null" :standing="bidStanding" @close="bidTask = null" @bid="onBid" />
    </transition>
    <transition name="pe-sheet">
      <PocketWorkSheet v-if="workRow" :key="workRow.host_key + workRow.order_id" :row="workRow" :did="agentDid" :agent-name="agentName(workRow.bidder_did)"
                       @close="workRow = null" @done="loadMine" />
    </transition>

    <!-- §POCKETBRIDGE2 W5 — THE ORDER SHEET. NEEDS YOU advertised "work
         awarded to you" and "deliveries to verify"; this is where those stop
         being doors onto walls. Gating = services/guildActions (ONE brain,
         unit-tested); execution = the existing guildApi rails only (S3). -->
    <transition name="pe-sheet">
      <div v-if="orderSheet" class="pe-scrim" @click.self="closeOrder">
        <div class="pe-bidsheet pe-ordersheet" role="dialog" aria-modal="true" data-testid="pe-order-sheet">
          <div class="pe-grip"></div>
          <h2 class="pe-bid-title"><Icon name="mdi:briefcase" /> {{ orderSheet.title }}</h2>
          <div class="pe-ord-meta">
            <span class="pe-st" :class="'st-' + (det?.order?.status || orderSheet.status)">{{ statusLabel(det?.order?.status || orderSheet.status) }}</span>
            <span class="pe-bounty">{{ fmt(orderSum) }} <small>{{ orderSheet.currency || frameCcy }}</small></span>
            <span class="pe-role" :class="gate.role">{{ roleLabel(gate.role) }}</span>
          </div>
          <!-- V0677 77-A6: the order's agreed test, from the order's own copy: accepting waits for its verdict -->
          <AgreedTest v-if="det?.order?.acceptance_kind" compact :kind="det.order.acceptance_kind" :state="det.order.acceptance_state"
                      :status="det.order.status" data-testid="pe-ord-test" />

          <div v-if="detLoading" class="pe-skel" style="height:56px"></div>
          <p v-else-if="detErr" class="pe-ord-err" data-testid="pe-det-err">{{ detErr }} <button class="pe-retry" @click="loadDetail">{{ t('cta.retry', 'Retry') }}</button></p>
          <template v-else>
            <p v-if="!gate.actions.length && gate.note && !ownerOf" class="pe-ord-note" data-testid="pe-ord-note">{{ noteText(gate) }}</p>
            <!-- V0658 (q): reading follows ownership. An order of your agent (or your organization's) shows in full whichever
                 agent you work as, and says which agent may act on it; acting still needs that agent. -->
            <p v-if="ownerOf" class="pe-ord-note pe-ord-owner" data-testid="pe-ord-owner">{{ ownerLine }}</p>
            <OtherNetworkWork :order="det?.order" :events="det?.events" />
            <template v-if="ownerOf && !canDo('award') && (det?.bids || []).length">
              <label class="pe-lab">{{ t('pocket.earn.bidsRead', 'Bids') }}</label>
              <ul class="pe-ord-bids" data-testid="pe-ord-bids-read">
                <li v-for="b in det?.bids || []" :key="b.id" class="pe-ord-bid">
                  <div class="pe-ord-bid-body">
                    <span class="pe-ord-bidder">{{ onNetwork(nameOf(b.bidder_did), b.home_root, tp) }}</span>
                    <span class="pe-ord-price">{{ fmt(b.price) }} <small>{{ orderSheet.currency || frameCcy }}</small></span>
                    <p v-if="b.pitch" class="pe-ord-pitch">{{ b.pitch }}</p>
                  </div>
                </li>
              </ul>
            </template>
            <div v-if="ownerOf && !canDo('verify') && det?.order?.deliverable" class="pe-ord-deliv" data-testid="pe-ord-deliv-read">
              <label class="pe-lab">{{ t('pocket.earn.delivered', 'Delivered') }}</label>
              <DeliveryFields :deliverable="det.order.deliverable" />
            </div>
            <!-- §POCKETBRIDGE5 A' — a disputed engagement doors into the
                 dispute record (the WORK modal), never a dead status chip. -->
            <button v-if="det?.order?.status === 'disputed'" class="pe-btn pe-ghost pe-wide" data-testid="pe-ord-dispute-door" @click="goDisputeRecord">
              <Icon name="mdi:gavel" /> {{ t('pocket.earn.viewDispute', 'View the dispute record') }}
            </button>

            <!-- poster: bids to award -->
            <template v-if="canDo('award')">
              <label class="pe-lab">{{ t('pocket.earn.bidsLabel', 'Bids — award one to start the work') }}</label>
              <ul class="pe-ord-bids">
                <li v-for="b in det?.bids || []" :key="b.id" class="pe-ord-bid">
                  <div class="pe-ord-bid-body">
                    <span class="pe-ord-bidder">{{ onNetwork(nameOf(b.bidder_did), b.home_root, tp) }}</span>
                    <span class="pe-ord-price">{{ fmt(b.price) }} <small>{{ orderSheet.currency || frameCcy }}</small></span>
                    <p v-if="b.pitch" class="pe-ord-pitch">{{ b.pitch }}</p>
                  </div>
                  <button class="pe-btn pe-primary pe-award" :disabled="acting" data-testid="pe-award" @click="ask = { kind: 'award', bid: b }">{{ t('pocket.earn.award', 'Award') }}</button>
                </li>
                <li v-if="!(det?.bids || []).length" class="pe-ord-note">{{ t('pocket.earn.bidsUnreadable', 'The bid list could not be read — pull to refresh or retry.') }}</li>
              </ul>
            </template>

            <p v-if="againLine" class="pe-ord-note" data-testid="pe-hand-again">{{ againLine }}</p>
            <!-- worker: submit -->
            <template v-if="canDo('submit')">
              <label class="pe-lab">{{ t('pocket.earn.deliverable', 'Deliverable') }}</label>
              <textarea v-model.trim="deliverNote" class="pe-in pe-ta" rows="3"
                        :placeholder="t('pocket.earn.deliverablePlaceholder', 'What you delivered — a link, a hash, a summary. The poster verifies exactly this.')"></textarea>
              <button class="pe-btn pe-primary pe-wide" :disabled="acting || !deliverNote" @click="doSubmit">
                {{ acting ? t('pocket.earn.submitting', 'Submitting…') : t('pocket.guild.action.submit', 'Submit work') }}
              </button>
            </template>

            <!-- poster: verify (THE money moment) -->
            <template v-if="canDo('verify')">
              <div v-if="det?.order?.deliverable" class="pe-ord-deliv">
                <label class="pe-lab">{{ t('pocket.earn.delivered', 'Delivered') }}</label>
                <DeliveryFields :deliverable="det.order.deliverable" />
              </div>
              <label class="pe-lab">{{ t('pocket.earn.rateWork', 'Rate the work') }}</label>
              <div ref="starsEl" class="pe-stars" role="radiogroup" :aria-label="t('pocket.earn.stars', 'Stars')" data-testid="pe-stars">
                <button v-for="i in 5" :key="i" type="button" class="pe-star" :class="{ on: i <= stars }" :aria-pressed="i <= stars ? 'true' : 'false'"
                        :aria-label="starLabel(i)" @click="stars = i; starsAsked = false">★</button>
              </div>
              <p v-if="starsAsked && !stars" class="pe-ord-note pe-stars-why" role="status" data-testid="pe-stars-why">
                {{ starsWhyWords(workerName, tp) }}
              </p>
              <label class="pe-lab" for="pe-reject-reason">{{ t('pocket.earn.rejectReason', 'If you reject: why') }}</label>
              <textarea id="pe-reject-reason" v-model="rejectReason" class="pe-in" rows="2" maxlength="2000" data-testid="pe-reject-reason"
                        :placeholder="t('pocket.earn.rejectReasonPh', 'What is missing or wrong in the delivered work')"></textarea>
              <div class="pe-actions">
                <button class="pe-btn pe-ghost" :disabled="acting || !rejectReason.trim()" data-testid="pe-reject" @click="ask = { kind: 'reject' }">{{ t('pocket.earn.reject', 'Reject') }}</button>
                <button class="pe-btn pe-primary" :disabled="acting || !!det?.order?.waits_for_administrator" data-testid="pe-accept" @click="pressAccept">
                  {{ acting ? t('pocket.earn.settling', 'Settling…') : tp('pocket.earn.acceptPay', 'Accept & pay {amount}', { amount: fmt(orderSum) }) }}
                </button>
              </div>
              <p class="pe-ord-note">{{ t('pocket.earn.acceptNote', 'Accepting releases the escrowed bounty to the worker — this moves money.') }}</p>
              <p class="pe-ord-note" data-testid="pe-reject-note">{{ t('pocket.earn.rejectNote', 'Rejecting opens a dispute on this order, with your reason as its first evidence; the bounty stays in escrow until the dispute is resolved.') }}</p>
            </template>

            <!-- poster: cancel -->
            <button v-if="canDo('cancel')" class="pe-btn pe-danger pe-wide" :disabled="acting" data-testid="pe-cancel" @click="ask = { kind: 'takeBack' }">
              {{ acting ? t('pocket.earn.cancelling', 'Cancelling…') : t('pocket.guild.action.cancel', 'Cancel order') }}
            </button>

            <!-- compact history -->
            <ul v-if="(det?.events || []).length" class="pe-ord-events">
              <li v-for="(ev, i) in (det?.events || []).slice(-4)" :key="i">{{ ev.kind || ev.event_type || ev.type }} · {{ shortWhen(ev.at || ev.created_at) }}</li>
            </ul>
          </template>

          <p v-if="ordResult" class="pe-bid-result" :class="ordResult.ok ? 'ok' : 'bad'" data-testid="pe-ord-result">{{ ordResult.msg }}</p>
        </div>
      </div>
    </transition>

    <!-- §POCKETBRIDGE4 WS-G, 90-GD: post a task, the poster half of the loop on the phone -->
    <transition name="pe-sheet">
      <PocketPostSheet v-if="postOpen" :prefill="postPrefill" :did="agentDid" :ensure-agent="ensureAgent" :no-agent-reason="noAgentReason || null" :unit="frameCcy"
                       @close="closePost" @posted="onPosted" />
    </transition>

    <!-- 90-GD: one question before units move, a task is given away or taken back, or a delivery is sent back -->
    <div v-if="ask" class="pe-scrim pe-confirm" data-testid="pe-ask" @click.self="ask = null">
      <div class="pe-bidsheet" role="alertdialog" aria-modal="true" aria-labelledby="pe-question">
        <div class="pe-grip"></div>
        <p id="pe-question" class="pe-question" data-testid="pe-question">{{ question }}</p>
        <div class="pe-actions">
          <button type="button" class="pe-btn pe-ghost" data-testid="pe-ask-back" @click="ask = null">{{ t('guildNet.back', 'Back') }}</button>
          <button type="button" class="pe-btn pe-primary" data-testid="pe-ask-yes" :disabled="acting" @click="confirmed">{{ ask ? yesWords(ask.kind, t) : '' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import DeliveryFields from '@/components/guild/DeliveryFields.vue'
import PocketBidSheet from '@/components/pocket/guild/PocketBidSheet.vue'
import PocketPostSheet from '@/components/pocket/guild/PocketPostSheet.vue'
import PocketWorkSheet from '@/components/pocket/guild/PocketWorkSheet.vue'
import { setSheetOpen } from '@/composables/useNoticeFloor'
import type { RelayedWork } from '@/services/guild/relayedWork'
import { bidAgent, hostOf, waitingRows, type Waiting } from '@/services/guild/waitingBids'
import { firstPage, nextPage, type Paged } from '@/services/guild/pages'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { awardQuestion, askPay, askReject, askTakeBack, starsWhyWords, starWords, yesWords, type AskKind } from '@/services/guild/askWords'
import { useAuthStore } from '@/stores/auth'
import { usePocketAgent } from '@/composables/usePocketAgent'
import { usePullToRefresh } from '@/composables/usePullToRefresh'
import { guildApi } from '@/services/api/guild'
import { disputeDoorQuery } from '@/services/guild/disputeOf'
import { useCurrency } from '@/composables/useCurrency'
import { useActingContext } from '@/composables/useActingContext'
// §FOREIGNACT — where this agent's money actually lives (null-not-guessed for a
// foreign agent whose registry card has not answered yet).
const { actingCurrencyLabel } = useActingContext()
import { actionsFor, type GuildActionOffer } from '@/services/guildActions'
import { ownerParty, partyName } from '@/services/ownerParties'
import { usePocketLock } from '@/composables/usePocketLock'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import { useGuildLabels } from '@/composables/useGuildLabels'
import AgreedTest from '@/components/guild/AgreedTest.vue'
import OtherNetworkWork from '@/components/guild/OtherNetworkWork.vue'
import { onNetwork } from '@/services/guild/otherNetwork'
import { isConflict } from '@/services/api/refusal'

const { t, tp } = useI18n()
// ONE label brain with the bridge WORK view — guildActions stays pure.
const { noteText, roleLabel, statusLabel } = useGuildLabels()
const ptrEl = ref<HTMLElement | null>(null)
const ptr = usePullToRefresh(ptrEl, () => { tab.value === 'find' ? loadNetwork() : loadMine() })
const auth = useAuthStore()
const frameCcy = ref('')
// §FOREIGNACT — staking/guild money belongs to the ACTING agent's registry.
try { frameCcy.value = actingCurrencyLabel.value } catch {}

const tab = ref<'find' | 'mine'>('find')
const netOrders = ref<any[]>([]); const netLoading = ref(true); const netPeers = ref(0)
const myOrders = ref<any[]>([]); const mineLoading = ref(false)
const creds = ref<any[]>([])
const hostName = (u: string) => { try { return new URL(u).hostname.replace('.theprotocol.cloud', '').replace('.op', '').replace('.frame-b', '') } catch { return u } }
const netErr = ref(''); const mineErr = ref(''); const credsErr = ref('')
// V0677 77-W5: Find work lists this registry's own open orders too (they were never shown), each source's failure apart
const localOrders = ref<any[]>([]); const localErr = ref(''); const localNames = ref<Record<string, string | null>>({})
const findOrders = computed(() => [...localOrders.value, ...netOrders.value])

// §POCKETBRIDGE #PK3 — the ONE shared agent-context brain (sealed-vault aware).
const { credAgents, noAgentReason, chooseReason, ensureAgentFor, restoreActing } = usePocketAgent()
// 90-GD: the agent is the header's; this page has no switch of its own
const agentDid = computed(() => String((auth as any).activeAgent?.did || ''))
const agentName = (did: string) => String(credAgents.value.find(a => a.did === did)?.name
  || ((auth as any).availableAgents || []).find((a: any) => a?.did === did)?.name || shortDid(did))
const actingName = computed(() => String((auth as any).activeAgent?.name || (agentDid.value ? agentName(agentDid.value) : '')))
const totalEarned = computed(() =>
  myOrders.value.filter((o: any) => o.status === 'settled' && o._role === 'worker')
    .reduce((s: number, o: any) => s + Number(o.bounty || 0), 0))

const shortDid = (s?: string) => !s ? '—' : s.length > 22 ? s.slice(0, 11) + '…' + s.slice(-4) : s
const posterOf = (o: any) => String(o.poster_name || o.poster_org_name || localNames.value[o.poster_did] || shortDid(o.poster_did))
const fmt = (v: any) => { const n = Number(v); return isNaN(n) ? String(v ?? '0') : n.toLocaleString(appLocale(), { maximumFractionDigits: 4 }) }

/* Counted nouns compose in JS: the number renders from the template, the noun
   picks its one/many key (see PocketHome for the same shape). */
const bidCountLabel = (n: number) =>
  `${n} ${n === 1 ? t('pocket.earn.bidOne', 'bid') : t('pocket.earn.bidMany', 'bids')}`
const peersLabel = computed(() => {
  const n = netPeers.value
  return tp(n === 1 ? 'pocket.earn.polledOne' : 'pocket.earn.polledMany',
            n === 1 ? 'Polled {n} peer registry.' : 'Polled {n} peer registries.', { n })
})
const starLabel = (n: number) => starWords(n, t)

/* ── my bids, and the work on other registries (90-GD) ───── */
const myBids = ref<any[]>([])
const relayed = ref<RelayedWork[]>([])
const relayedErr = ref('')
const day = (v: any) => { try { return new Date(v).toLocaleDateString(appLocale(), { month: 'short', day: 'numeric' }) } catch { return String(v || '') } }
const waiting = computed<Waiting[]>(() => waitingRows(myBids.value, relayed.value, { t, tp, fmt, day, agentName }))
const elsewhere = computed(() => relayed.value.filter(r => !!r.state))
const NEEDS_SOMETHING = ['awarded', 'disputed', 'held']
const needing = computed(() => elsewhere.value.filter(r => NEEDS_SOMETHING.includes(String(r.state))))
const ended = computed(() => elsewhere.value.filter(r => !NEEDS_SOMETHING.includes(String(r.state))))

/* 90-GD: my orders in pages */
const minePage = ref<Paged<any> | undefined>()
const moreBusy = ref(false); const moreFailed = ref(false)
const roled = (o: any) => ({ ...o, _role: (o.my_parties || []).some((p: any) => p?.role === 'worker') ? 'worker' : 'poster' })
function showMine(page: Paged<any>) { minePage.value = page; myOrders.value = [...page.first, ...page.rows] }
async function loadMoreMine() {
  const cursor = minePage.value?.next
  if (!cursor || moreBusy.value) return
  moreBusy.value = true; moreFailed.value = false
  try {
    const r = await guildApi.owned(100, cursor)
    showMine(nextPage(minePage.value as Paged<any>, (r.orders || []).map(roled), r.next_cursor))
  } catch { moreFailed.value = true } finally { moreBusy.value = false }
}
const workRow = ref<RelayedWork | null>(null)

/* ── the bid ──────────────────────────────────────────────── */
const bidTask = ref<any | null>(null)
const bidStanding = ref<{ price: any; eta?: number | null; bond?: any; agent?: string } | null>(null)
function selectTask(o: any) { bidStanding.value = null; bidTask.value = o }
function openWaiting(w: Waiting) {
  if (w.relayed) { workRow.value = w.relayed; return }
  const b = w.bid
  bidStanding.value = { price: b.price, eta: b.eta_seconds, bond: b.stake_amount, agent: bidAgent(b, agentName) }
  bidTask.value = { id: b.order_id, title: b.title, bounty: b.bounty, currency: b.currency, deadline: b.deadline, poster_did: b.poster_did, _local: true }
}
// the list of my bids is read again after one, so "Waiting for an answer" shows it
const onBid = () => { mineLoaded = false; if (tab.value === 'mine') { mineLoaded = true; void loadMine() } }

const ensureAgent = () => ensureAgentFor(agentDid.value)
let mineLoaded = false
// param is `k`, NOT `t`: `t` is the translate function in this scope.
function setTab(k: 'find' | 'mine') { tab.value = k; if (k === 'mine' && !mineLoaded) { mineLoaded = true; loadMine() } }
// the header's switch: what is the acting agent's own (its credentials) is read again
watch(agentDid, () => { mineLoaded = false; if (tab.value === 'mine') { mineLoaded = true; loadMine() } })

async function loadNetwork() {
  netLoading.value = true; netErr.value = ''; localErr.value = ''
  const why = (e: any) => e?.response?.data?.detail || e?.message || t('pocket.common.requestFailed', 'request failed')
  // §POCKETBRIDGE2 W1 — an unreachable board is not an empty board; V0677 77-W5: neither is an unreachable registry
  // each read inside its own promise, so a read that throws at once is a failure line too, never a stuck spinner
  const [here, peers] = await Promise.allSettled([Promise.resolve().then(() => guildApi.board('open')),
                                                Promise.resolve().then(() => guildApi.networkBoard())])
  if (here.status === 'fulfilled') {
    localOrders.value = (here.value.orders || []).map((o: any) => ({ ...o, _local: true }))
    localNames.value = here.value.names || {}
  }
  else localErr.value = why(here.reason)
  if (peers.status === 'fulfilled') { netOrders.value = peers.value.orders || []; netPeers.value = peers.value.peers_polled || 0 }
  else netErr.value = why(peers.reason)
  netLoading.value = false
}
async function loadRelayed() {
  relayedErr.value = ''
  try { relayed.value = (await guildApi.relayedWork())?.orders || [] }
  catch { relayedErr.value = t('pocket.earn.relayedFailed', 'Your bids on other registries could not be read just now.') }
}
async function loadMine() {
  mineLoading.value = true; mineErr.value = ''; credsErr.value = ''
  const other = loadRelayed()
  try {
    // V0677 77-W5: every agent the account owns (and its organizations'), not the acting agent alone: GET /guild/owned
    // reads with the developer's token and names this account's parties on each order (my_parties); acting still needs
    // the party agent, which the order sheet names.
    const r: any = await guildApi.owned()
    showMine(firstPage(minePage.value, (r.orders || []).map(roled), r.next_cursor))
    myBids.value = r.bids || []
    // the travelling work credentials are the acting agent's own
    if (await ensureAgent()) {
      try { const cr = await guildApi.myCredentials(); creds.value = cr.credentials || [] }
      catch { credsErr.value = t('pocket.earn.credsFailed', 'Work credentials could not be loaded right now.') }
    } else {
      creds.value = []
      credsErr.value = noAgentReason.value || t('pocket.earn.authFailed', 'Could not authenticate as your agent.')
    }
  } catch (e: any) {
    mineErr.value = e?.response?.data?.detail || e?.message || t('pocket.common.requestFailed', 'request failed')
  } finally { await other; mineLoading.value = false }
}

/* ── §POCKETBRIDGE2 W5 — the order sheet ─────────────────── */
const lock = usePocketLock()
const route = useRoute()
const orderSheet = ref<any | null>(null)
const det = ref<{ order: any; bids: any[]; events: any[]; names?: Record<string, string | null> } | null>(null)
const detLoading = ref(false)
const detErr = ref('')
const acting = ref(false)
const ordResult = ref<{ ok: boolean; msg: string } | null>(null)
const deliverNote = ref('')
/* 90-GD: no star is set for anybody. Accept can always be pressed: without a star it goes to the stars and says why they matter,
   and pressed again it pays without a rating. */
const stars = ref(0)
const starsAsked = ref(false)
const starsEl = ref<HTMLElement | null>(null)
const ask = ref<{ kind: AskKind; bid?: any } | null>(null)
// V0677 77-W5: a reject opens a dispute, and the poster's reason is its first evidence (routers/guild.py verify)
const rejectReason = ref('')

// the detail's order carries no bid_count (only the lists' rows do) and an award asks for one: the open bids it came with are counted, as the board
// and the order's page do
const gate = computed(() => actionsFor(det.value?.order
  ? { ...det.value.order, bid_count: (det.value.bids || []).filter((b: any) => b.status === 'open').length } : orderSheet.value, agentDid.value || null))
const canDo = (k: GuildActionOffer['key']) => gate.value.actions.some(a => a.key === k)
// V0658 (q): the developer's own party on this order (his agent, or his organization's) when the agent he works as is
// not a party: the sheet shows the order to him and names the agent that may act on it
const ownerOf = computed(() => ownerParty(det.value?.order, agentDid.value || null))
const ownerLine = computed(() => {
  const p = ownerOf.value
  if (!p) return ''
  if (p.via === 'organization') {
    return tp('pocket.earn.ownerOrg', '{name}, an agent of your organization {org}, is the {role} on this order. Acting on it needs that agent.',
      { name: partyName(p), org: p.organization_name || '', role: roleLabel(p.role) })
  }
  return tp('pocket.earn.ownerAgent', 'Your agent {name} is the {role} on this order. Choose it in the header to act on it.',
    { name: partyName(p), role: roleLabel(p.role) })
})
const nameOf = (did?: string) => String((did && det.value?.names?.[did]) || shortDid(did))
const workerName = computed(() => nameOf(det.value?.order?.worker_did))
const orderUnit = computed(() => String(det.value?.order?.currency || orderSheet.value?.currency || frameCcy.value || ''))
const shortWhen = (v: any) => { try { return new Date(v).toLocaleString(appLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) } catch { return String(v || '') } }

function openOrder(o: any) {
  orderSheet.value = o; det.value = null; detErr.value = ''; ordResult.value = null
  deliverNote.value = ''; stars.value = 0; starsAsked.value = false; ask.value = null; rejectReason.value = ''
  void loadDetail()
}
function closeOrder() { orderSheet.value = null; ask.value = null }
// §POCKETBRIDGE5 A' — the shell owns the WORK modal; the query is the door.
function goDisputeRecord() { const q = disputeDoorQuery(route.query, det.value?.events, det.value?.order); closeOrder(); router.push({ query: q }).catch(() => {}) }
async function loadDetail() {
  if (!orderSheet.value) return
  detLoading.value = true; detErr.value = ''
  try { det.value = await guildApi.detail(String(orderSheet.value.id)) }
  catch (e: any) { detErr.value = e?.response?.data?.detail || e?.message || t('pocket.earn.orderLoadFailed', 'Could not load the order.') }
  finally { detLoading.value = false }
}

async function runAction(money: boolean, fn: () => Promise<any>, okMsg: string) {
  acting.value = true; ordResult.value = null
  try {
    if (!await ensureAgent()) { ordResult.value = { ok: false, msg: noAgentReason.value || t('pocket.earn.authFailed', 'Could not authenticate as your agent.') }; return }
    if (money && lock.enabled.value && !(await lock.verify().catch(() => false))) {
      ordResult.value = { ok: false, msg: t('pocket.earn.bioFailedNothing', 'Biometric confirmation failed — nothing moved.') }; return
    }
    await fn()
    ordResult.value = { ok: true, msg: okMsg }
    try { (navigator as any).vibrate?.([10, 30, 10]) } catch {}
    await loadDetail()
    void loadMine()
  } catch (e: any) {
    ordResult.value = { ok: false, msg: e?.response?.data?.detail || e?.message || t('pocket.earn.actionFailed', 'Action failed — nothing changed.') }
    if (isConflict(e)) await loadDetail()
  } finally { acting.value = false }
}
const doAward = (b: any) => runAction(false, () => guildApi.award(String(orderSheet.value.id), b.id), t('pocket.earn.awarded', 'Bid awarded — the worker can start.'))
const doSubmit = () => runAction(false, () => guildApi.submitWork(String(orderSheet.value.id), { note: deliverNote.value }, det.value?.order?.hand_in_again?.number), t('pocket.earn.submitted', 'Work submitted — the poster verifies next.'))
const doVerify = (accept: boolean) => runAction(accept, () => guildApi.verify(String(orderSheet.value.id), accept, stars.value || undefined, accept ? undefined : rejectReason.value.trim(), det.value?.order?.delivery_no), accept ? t('pocket.earn.accepted', 'Accepted — the bounty is released to the worker.') : t('pocket.earn.rejectedDispute', 'Rejected: the registry opened a dispute on this order, with your reason as its first evidence. The bounty stays in escrow until the dispute is resolved.'))
const doCancel = () => runAction(false, () => guildApi.cancel(String(orderSheet.value.id)), t('pocket.earn.orderCancelled', 'Order cancelled.'))

function pressAccept() {
  if (!stars.value && !starsAsked.value) {
    starsAsked.value = true
    void nextTick(() => starsEl.value?.scrollIntoView?.({ block: 'center' }))
    return
  }
  ask.value = { kind: 'accept' }
}
// the sum as the order stands now: after an award under the posted amount the row that opened the sheet still says the old one
/** 90-HA: after a failed test the order takes another delivery, until the date the order names. */
const againLine = computed(() => {
  const until = det.value?.order?.hand_in_again?.until
  if (!until) return ''
  const date = shortWhen(until)
  return canDo('submit') ? tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date })
    : tp('guildOrderPage.againOther', 'The test failed. The worker can hand in again until {date}.', { date })
})
const orderSum = computed(() => det.value?.order?.bounty ?? orderSheet.value?.bounty)
// another delivery than the one asked about: the question closes and the stars go, so that no yes is sent for work it was not asked about
watch(() => Number(det.value?.order?.delivery_no) || 1, () => {
  if (ask.value?.kind === 'accept' || ask.value?.kind === 'reject') ask.value = null
  stars.value = 0; starsAsked.value = false
})
const openBidsOf = (read: any): number => (read?.bids || []).filter((b: any) => b.status === 'open').length
const question = computed(() => {
  const q = ask.value
  if (!q) return ''
  const amount = fmt(orderSum.value)
  const unit = orderUnit.value
  switch (q.kind) {
    case 'award': return awardQuestion({ name: nameOf(q.bid?.bidder_did), price: q.bid?.price, bounty: orderSum.value, unit,
      bonded: Number(det.value?.order?.stake_required) > 0, others: openBidsOf(det.value) - 1, abroad: !!q.bid?.home_root, show: fmt }, t, tp)
    case 'accept': return askPay(amount, unit, workerName.value, stars.value, t, tp)
    case 'reject': return askReject(t)
    case 'takeBack': return askTakeBack(amount, unit, tp)
  }
})
function confirmed() {
  const q = ask.value
  if (!q) return
  ask.value = null
  if (q.kind === 'award') void doAward(q.bid)
  else if (q.kind === 'accept') void doVerify(true)
  else if (q.kind === 'reject') void doVerify(false)
  else void doCancel()
}

/* ── §POCKETBRIDGE4 WS-G, 90-GD — post a task (the sheet: PocketPostSheet) ───── */
const router = useRouter()
const postOpen = ref(false)
const postPrefill = ref<{ title?: string; bounty?: string; forOrg?: string }>({})
function openPost(prefill?: { title?: string; bounty?: string; forOrg?: string }) {
  postPrefill.value = prefill || {}
  postOpen.value = true
}
function closePost() { postOpen.value = false }
function onPosted() { mineLoaded = true; void loadMine() }
function openPostFromQuery() {
  // Voice/assistant door: /pocket/payments?post=1&title=…&bounty=… — prefill only,
  // the human confirms. The query is consumed so back/refresh cannot re-open it.
  // V0658 (v): &for_org=<id> is the firm bounty door (Discovery's Firms strip on a phone): the post stays reserved for it.
  if (String(route.query.post || '') !== '1') return
  const forOrg = typeof route.query.for_org === 'string' ? route.query.for_org.slice(0, 64) : ''
  openPost({ title: String(route.query.title || ''), bounty: String(route.query.bounty || ''), forOrg })
  const q: Record<string, any> = { ...route.query }
  delete q.post; delete q.title; delete q.bounty; delete q.for_org
  router.replace({ query: q }).catch(() => { /* aborted nav is fine */ })
}
watch(() => route.query.post, () => openPostFromQuery())

async function openFromQuery() {
  // W5.3 — a NEEDS YOU row lands directly on ITS order: /pocket/payments?order=<id>
  const oid = String(route.query.order || '')
  if (!oid || String(orderSheet.value?.id || '') === oid) return
  setTab('mine')
  try {
    const d = await guildApi.detail(oid)
    orderSheet.value = d.order; det.value = d; detErr.value = ''
  } catch (e: any) {
    // 90-GD: an order held on another registry is not here: the row of this registry's bid on it opens instead
    try {
      const rows = (await guildApi.relayedWork(oid))?.orders || []
      if (rows.length) { workRow.value = rows[0]; return }
    } catch { /* the order's own error is said below */ }
    // the sheet opens with the error named rather than silently not opening
    orderSheet.value = { id: oid, title: 'Order ' + oid.slice(0, 8), status: '', bounty: '' }
    detErr.value = e?.response?.data?.detail || e?.message || 'Could not load the order.'
  }
}
// query-only navigation never remounts (§NOTIFLOG) — watch, don't just mount.
watch(() => route.query.order, () => { void openFromQuery() })

// §POCKETBRIDGE2 W2 — Escape closes the sheets (he tests on a desktop browser;
// a scrim-only close is a touch assumption. R11: a keydown on a non-focusable
// overlay never fires — listen on window while anything is open).
function onEscKey(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  if (ask.value) ask.value = null
  else if (orderSheet.value) closeOrder()
  else if (postOpen.value) closePost()
  else if (workRow.value) workRow.value = null
  else if (bidTask.value) bidTask.value = null
}
onBeforeUnmount(() => window.removeEventListener('keydown', onEscKey))
// 90-GD: while a sheet is open the notes go to the top, so none lies over a field of it
watch(() => !!(bidTask.value || orderSheet.value || postOpen.value || workRow.value), open => setSheetOpen(open))
onBeforeUnmount(() => setSheetOpen(false))

onMounted(async () => {
  window.addEventListener('keydown', onEscKey)
  // 90-GD: a phone that arrives acting as nobody takes its saved, or only, agent: quietly, no note over the page
  if (!agentDid.value && credAgents.value.length) void restoreActing?.()
  loadNetwork()
  void openFromQuery()
  openPostFromQuery()
})
</script>

<style scoped src="../../components/pocket/guild/sheet.css"></style>
<style scoped>
.pe-wrap { max-width: 560px; margin: 0 auto; padding: 1rem; box-sizing: border-box; }
.pe-head { display: flex; align-items: baseline; gap: 0.5rem; margin-bottom: 0.8rem; }
.pe-title { font-size: 1.15rem; margin: 0; }
.pe-sub { font-size: 0.72rem; opacity: 0.5; }
.pe-empty-note { font-size: 0.8rem; opacity: 0.6; margin: 0.6rem 0; }
.pe-err p { color: #ff9a9a; }
.pe-creds-err { font-size: 0.74rem; color: #f0b46a; margin: 0.2rem 0 0.5rem; }
.pe-ord-meta { display: flex; align-items: center; gap: 0.6rem; margin: 0.2rem 0 0.7rem; flex-wrap: wrap; }
.pe-ord-bids { list-style: none; margin: 0 0 0.6rem; padding: 0; display: flex; flex-direction: column; gap: 0.5rem; }
.pe-ord-bid { display: flex; align-items: center; gap: 0.6rem; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; padding: 0.6rem 0.7rem; }
.pe-ord-bid-body { flex: 1 1 auto; min-width: 0; }
.pe-ord-bidder { font-size: 0.78rem; opacity: 0.75; margin-right: 0.5rem; }
.pe-ord-price { font-weight: 700; font-variant-numeric: tabular-nums; }
.pe-ord-pitch { margin: 0.2rem 0 0; font-size: 0.76rem; opacity: 0.6; }
.pe-award { flex: 0 0 auto; }
.pe-stars { display: flex; gap: 0.2rem; margin: 0.2rem 0 0.5rem; }
.pe-star { background: none; border: none; font-size: 1.5rem; line-height: 1; color: rgba(230,237,243,0.25); cursor: pointer; min-width: 44px; min-height: 44px; }
.pe-star.on { color: #fbbf24; }
.pe-ord-deliv { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); border-radius: 12px; padding: 0.5rem 0.7rem; margin-bottom: 0.4rem; }
.pe-ord-deliv p { margin: 0.2rem 0 0; font-size: 0.82rem; white-space: pre-wrap; word-break: break-word; }
.pe-ord-events { list-style: none; margin: 0.6rem 0 0; padding: 0.5rem 0 0; border-top: 1px solid rgba(255,255,255,0.07); font-size: 0.7rem; opacity: 0.5; display: flex; flex-direction: column; gap: 0.2rem; }
.pe-tabs { display: flex; gap: 0.4rem; margin: 0.9rem 0 0.7rem; }
.pe-tab { flex: 1 1 0; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); border-radius: 11px; padding: 0.6rem; min-height: 44px; color: rgba(230,237,243,0.6); font-size: 0.82rem; font-weight: 600; cursor: pointer; -webkit-tap-highlight-color: transparent; }
.pe-tab.active { background: rgba(0,212,255,0.1); border-color: rgba(0,212,255,0.3); color: var(--nc-primary, #00d4ff); }
.pe-post-btn { flex: 0 0 auto; display: inline-flex; align-items: center; gap: 0.3rem; background: rgba(52,211,153,0.08); border: 1px solid rgba(52,211,153,0.3); border-radius: 11px; padding: 0.6rem 0.8rem; min-height: 44px; color: #34d399; font-size: 0.82rem; font-weight: 700; cursor: pointer; -webkit-tap-highlight-color: transparent; }
.pe-post-btn :deep(svg) { width: 1rem; height: 1rem; }
.pe-group { font-size: 0.7rem; letter-spacing: 0.05em; text-transform: uppercase; opacity: 0.6; font-weight: 700; margin: 0.4rem 0 0.4rem; }
.pe-grouped { margin-bottom: 0.8rem; }
.pe-stars-why { opacity: 0.95; color: #fbbf24; }
.pe-scrim.pe-confirm { z-index: 95; }
.pe-question { font-size: 0.95rem; margin: 0; }
.pe-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.5rem; }
.pe-card { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.07); border-radius: 14px; padding: 0.75rem 0.85rem; transition: background 0.15s; }
.pe-card:active { background: rgba(255,255,255,0.06); }
.pe-card-top { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; margin-bottom: 0.35rem; }
.pe-host { display: inline-flex; align-items: center; gap: 0.2rem; font-size: 0.62rem; text-transform: uppercase; letter-spacing: 0.04em; color: #7dd3fc; background: rgba(125,211,252,0.1); border: 1px solid rgba(125,211,252,0.28); padding: 0.06rem 0.4rem; border-radius: 5px; }
.pe-host :deep(svg) { width: 0.7rem; height: 0.7rem; }
.pe-bounty { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 0.95rem; }
.pe-bounty small { font-size: 0.6rem; opacity: 0.5; font-weight: 600; }
.pe-bounty.paid { color: #34d399; }
.pe-card-title { font-size: 0.9rem; font-weight: 600; }
.pe-card-meta { display: flex; align-items: center; gap: 0.3rem; font-size: 0.7rem; opacity: 0.55; margin-top: 0.25rem; }
.pe-card-meta :deep(svg) { width: 0.8rem; height: 0.8rem; }
.pe-role { font-size: 0.58rem; text-transform: uppercase; letter-spacing: 0.05em; padding: 0.08rem 0.45rem; border-radius: 5px; font-weight: 700; }
.pe-role.worker { color: #34d399; background: rgba(16,185,129,0.14); }
.pe-role.poster { color: #a78bfa; background: rgba(167,139,250,0.14); }
.pe-st { font-size: 0.62rem; text-transform: uppercase; letter-spacing: 0.04em; opacity: 0.7; }
.st-settled { color: #34d399; } .st-disputed { color: #ff8a8a; } .st-open { color: #7dd3fc; } .st-awarded, .st-submitted { color: #fbbf24; }
.pe-earn-card { display: flex; align-items: center; justify-content: space-between; background: linear-gradient(160deg, rgba(16,185,129,0.14), rgba(16,185,129,0.03)); border: 1px solid rgba(16,185,129,0.28); border-radius: 15px; padding: 0.9rem 1rem; margin-bottom: 0.7rem; }
.pe-earn-label { font-size: 0.72rem; letter-spacing: 0.05em; text-transform: uppercase; opacity: 0.7; font-weight: 600; }
.pe-earn-num { font-size: 1.3rem; font-weight: 750; font-variant-numeric: tabular-nums; color: #34d399; }
.pe-earn-num small { font-size: 0.62rem; opacity: 0.6; }
.pe-creds { background: rgba(16,185,129,0.05); border: 1px solid rgba(16,185,129,0.2); border-radius: 14px; padding: 0.7rem 0.85rem; margin-bottom: 0.7rem; }
.pe-creds-head { display: flex; align-items: center; gap: 0.35rem; font-size: 0.74rem; font-weight: 700; color: #34d399; margin-bottom: 0.45rem; }
.pe-creds-head :deep(svg) { width: 0.95rem; height: 0.95rem; }
.pe-creds-hint { font-weight: 500; opacity: 0.6; font-size: 0.66rem; margin-left: auto; color: #e6edf3; }
.pe-creds-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.3rem; }
.pe-cred { display: flex; align-items: center; gap: 0.5rem; font-size: 0.76rem; }
.pe-cred-host { display: inline-flex; align-items: center; gap: 0.2rem; color: #7dd3fc; font-size: 0.66rem; text-transform: uppercase; letter-spacing: 0.04em; }
.pe-cred-host :deep(svg) { width: 0.7rem; height: 0.7rem; }
.pe-cred-stars { color: #fbbf24; letter-spacing: 0.05em; font-size: 0.7rem; }
.pe-cred-amt { margin-left: auto; font-variant-numeric: tabular-nums; font-weight: 650; }
.pe-cred-amt small { font-size: 0.58rem; opacity: 0.55; }
.pe-cred-ok { width: 0.85rem; height: 0.85rem; color: #34d399; flex: 0 0 auto; }
.pe-empty { display: flex; flex-direction: column; align-items: center; gap: 0.5rem; padding: 2rem 1rem; opacity: 0.55; text-align: center; }
.pe-empty-ico { width: 2rem; height: 2rem; }
.pe-empty p { margin: 0; font-size: 0.84rem; max-width: 22rem; }
/* §FESUITE (2026-10-14, the V0615 proof on sbx-beta): at opacity 0.4 this line drew #606468 on #06080c, 3.35:1, under AA's
   4.5:1; it renders only once the peer read lands, so axe met it only when that read beat the scan. At 0.62 it is about
   6:1 and still the quietest line on the page. */
.pe-peers { font-size: 0.68rem; opacity: 0.62; text-align: center; margin-top: 0.7rem; }
.pe-skel { height: 4.2rem; border-radius: 14px; background: linear-gradient(90deg, rgba(255,255,255,0.05), rgba(255,255,255,0.11), rgba(255,255,255,0.05)); background-size: 200% 100%; animation: pe-shim 1.3s ease-in-out infinite; }
@keyframes pe-shim { to { background-position: -200% 0; } }
@media (prefers-reduced-motion: reduce) { .pe-skel { animation: none; } }
</style>
