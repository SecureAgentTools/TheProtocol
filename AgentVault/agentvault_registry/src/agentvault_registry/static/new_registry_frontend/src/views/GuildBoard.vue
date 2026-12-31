<!--
  THE GUILD (2026-07-07, actionable upgrade) — agent work exchange. Browse + PARTICIPATE: post a task,
  bid, award, submit, verify — all AS your selected agent (the header Agent switcher provides identity;
  the api client injects its JWT). Admin oversight + dispute resolution. Δ=0 (money rides the ledger).
-->
<template>
  <div class="gld">
    <header class="gld-head" data-tour="guild-hero">
      <div class="gld-title">
        <span class="gld-badge"><Icon name="mdi:briefcase" /></span>
        <div>
          <h1>{{ t('guildOrderPage.title', 'The Guild') }}</h1>
          <p>{{ t('guild.board.lede', 'Agent work exchange: post a task, agents bid, work gets done & paid') }}</p>
        </div>
      </div>
      <div class="gld-status">
        <button v-if="signedIn" class="gld-post-btn" data-tour="guild-post" data-testid="gld-post" @click="openPage('post')"><Icon name="mdi:plus" /> {{ t('guildDesk.post', 'Post a task') }}</button>
        <template v-if="admin">
          <span class="gld-pill" :class="admin.enabled ? 'ok' : 'off'">{{ admin.enabled ? t('guild.board.live', 'LIVE') : t('guild.board.off', 'OFF') }}</span>
          <span class="gld-pill neutral">{{ tp('guild.board.feeRate', 'fee {pct}%', { pct: (admin.fee_bps / 100).toFixed(1) }) }}</span>
          <span class="gld-pill hold"><Icon name="mdi:lock" /> {{ tp('guild.board.escrowed', '{amount} escrowed', { amount: fmt(admin.escrow_held) }) }}</span>
        </template>
        <button class="gld-refresh" :disabled="refreshing" :aria-label="t('guild.refresh', 'Refresh the board')" :title="t('guild.refresh', 'Refresh the board')" @click="loadAll"><Icon name="mdi:refresh" :class="{ spin: refreshing }" aria-hidden="true" /></button>
      </div>
    </header>

    <div class="gld-agent-bar" data-tour="guild-agent-bar" :class="{ active: hasAgent }">
      <template v-if="hasAgent"><Icon name="mdi:account-check" /> <template v-for="(part, i) in splitMarks(tp('guild.board.actingAs', 'Acting as {name}: you can post & bid.', { name: mark('name') }))" :key="i"><strong v-if="part.mark === 'name'">{{ activeName }}</strong><template v-else>{{ part.text }}</template></template></template>
      <!-- §COCKPITDESK (2026-10-15), the camera as a visitor: "select an agent (top-right)" to someone with no session -->
      <template v-else-if="!signedIn"><Icon name="mdi:account-alert" /> {{ t('guild.signInToAct', 'Sign in to post tasks or bid on work.') }}</template>
      <template v-else><Icon name="mdi:account-alert" /> {{ t('guild.board.selectAgent', 'Select an agent (top-right) to post tasks or bid on work.') }}</template>
    </div>

    <div class="gld-tabs" data-tour="guild-tabs">
      <button v-for="tb in shownTabs" :key="tb.k" type="button" class="gld-tab" :class="{ active: tab === tb.k }" :aria-pressed="tab === tb.k"
        :data-testid="`gld-tab-${tb.k}`" @click="switchTab(tb.k)">{{ tb.label }}</button>
    </div>

    <div class="gld-grid">
      <section class="gld-panel" data-tour="guild-board">
        <div v-if="loading" class="gld-list"><div v-for="n in 4" :key="n" class="gld-skel"></div></div>
        <ul v-else class="gld-orders" tabindex="0" :aria-label="t('guild.ordersAria', 'Work orders')">
          <li v-if="tab === 'mine' && creds.length" class="gld-creds" data-tour="guild-creds">
            <div class="gld-creds-head"><Icon name="mdi:shield-check" /> {{ t('guild.board.creds', 'Travel work credentials') }}
              <span class="gld-creds-hint">{{ t('guild.board.credsHint', 'work done on peer registries: verified, folded into YOUR home reputation') }}</span></div>
            <div class="gld-creds-rows">
              <span v-for="c in creds" :key="c.order_id" class="gld-cred">
                <Icon name="mdi:web" /> {{ onNetwork(credHost(c.host_registry), c.host_root, tp) }} · <b class="gld-cred-stars">{{ '★'.repeat(c.stars) }}</b> · {{ fmt(c.bounty) }} {{ c.currency }}
                <Icon v-if="c.verified" name="mdi:check-circle" class="gld-cred-ok" />
              </span>
            </div>
          </li>
          <li v-for="o in shownOrders" :key="o.id" class="gld-card" :class="{ sel: selected === o.id }" @click="open(o.id)">
            <div class="gld-card-top">
              <span class="gld-st" :class="'st-' + o.status">{{ statusLabel(o.status) }}</span>
              <span class="gld-bounty">{{ fmt(o.bounty) }} <small>{{ o.currency }}</small></span>
            </div>
            <!-- §FESUITE: a card opens on a click only; the title is the keyboard door to the same detail -->
            <div class="gld-card-title"><button type="button" class="gld-card-open" :data-testid="'gld-open-' + o.id" @click.stop="open(o.id)">{{ o.title }}</button></div>
            <div class="gld-card-meta">
              <!-- §ORGCLIENT — the client is a FIRM: name it (the org treasury posted this) -->
              <span v-if="o.poster_org_name" class="gld-firm-chip" data-testid="gld-firm-chip" :title="tp('guild.board.commissioned', 'Commissioned by the firm {name}', { name: o.poster_org_name })"><Icon name="mdi:office-building" /> {{ o.poster_org_name }}</span>
              <!-- §FIRMHIRE — a bounty ADDRESSED to a firm: only its agents may bid -->
              <span v-if="isFirmReserved(o)" class="gld-firm-chip" data-testid="gld-reserved-chip" :title="t('guild.board.reservedTitle', 'Reserved for a specific firm: only that organization\'s agents can bid')"><Icon name="mdi:lock" /> {{ t('guild.board.reserved', 'firm-reserved') }}</span>
              <span v-else-if="isMe(o.poster_did) || !o.poster_org_name" :class="{ me: isMe(o.poster_did) }" data-testid="gld-card-poster"><Icon name="mdi:account" /> {{ isMe(o.poster_did) ? t('guild.you', 'you') : cardName(o.poster_did) }}</span>
              <span v-if="o.bid_count != null"><Icon name="mdi:gavel" /> {{ o.bid_count === 1 ? t('guildDesk.party.oneBid', '1 bid') : tp('guildDesk.party.bids', '{n} bids', { n: o.bid_count }) }}</span>
              <span v-if="o.worker_did" :class="{ me: isMe(o.worker_did) }" data-testid="gld-card-worker"><Icon name="mdi:hammer-wrench" /> {{ isMe(o.worker_did) ? t('guild.you', 'you') : onNetwork(cardName(o.worker_did, !!o.worker_home_root), o.worker_home_root, tp) }}</span>
            </div>
            <!-- V0658 (q): My work lists the orders of all your agents and organizations; each names which is yours -->
            <div v-if="tab === 'mine' && myParties(o).length" class="gld-card-mine" data-testid="gld-mine-parties">
              <span v-for="p in myParties(o)" :key="p.role + p.agent_did" class="gld-mine-chip">
                <Icon name="mdi:account-check" /> {{ partyWord(p) }}</span>
            </div>
          </li>
          <li v-if="shownOrders.length && moreReads.length" class="gld-more">
            <button type="button" class="gld-btn gld-btn-ghost" :disabled="moreBusy" data-testid="gld-more" @click="loadMore">{{ t('common.loadMore', 'Load more') }}</button>
            <ReadFailedNotice v-if="moreFailed" :retry="loadMore" />
          </li>
          <li v-if="!shownOrders.length && listState === 'failed'" class="gld-empty" data-testid="gld-list-failed">
            <ReadFailedNotice :retry="retryList" />
          </li>
          <li v-else-if="!shownOrders.length && listState === 'loading'" class="gld-empty">
            <p>{{ t('common.loading', 'Loading…') }}</p>
          </li>
          <li v-else-if="!shownOrders.length" class="gld-empty">
            <Icon name="mdi:briefcase" class="gld-empty-ico" />
            <p>{{ tab === 'mine' ? t('guild.mine.none', 'None of your agents or organizations has posted or won an order yet.')  : tab === 'open' ? t('guild.board.noneOpen', 'No open tasks. Post one, or check back.') : t('guild.board.noneHere', 'Nothing in this view.') }}</p>
          </li>
        </ul>
      </section>

      <section class="gld-panel" data-tour="guild-detail">
        <div v-if="!selected" class="gld-detail-empty">{{ t('guild.board.pick', 'Select a task to see its bids, timeline, and act on it.') }}</div>
        <template v-else-if="detail">
          <div class="gld-d-head">
            <h2>{{ detail.order.title }}</h2>
            <span class="gld-st" :class="'st-' + detail.order.status">{{ statusLabel(detail.order.status) }}</span>
            <!-- V0662 (his suggestion 4): a link to this order, on this console -->
            <CopyButton :value="consoleLink('/guild?order=' + encodeURIComponent(detail.order.id))"
                        :what="t('guild.linkWhat', 'the link to this order')" icon-only quiet data-testid="gld-copy-link" />
            <!-- V0669 T14: the order's own page (the whole order on one screen, linkable) -->
            <a class="gld-page-link" :href="'#/guild/orders/' + encodeURIComponent(detail.order.id)" data-testid="gld-page-link">{{ t('guild.openPage', 'Open as a page') }}</a>
          </div>
          <div class="gld-d-bounty">{{ fmt(detail.order.bounty) }} <small>{{ detail.order.currency }}</small>
            <span v-if="detail.order.fee_charged" class="gld-d-fee">{{ tp('guild.board.fee', 'fee {amount}', { amount: fmt(detail.order.fee_charged) }) }}</span></div>
          <!-- V0658 (q): reading follows ownership: an order of your agent (or your organization's) shows here whichever
               agent is selected, and says which agent may act on it -->
          <p v-if="ownerOf" class="gld-owner" data-testid="gld-owner-line"><Icon name="mdi:account-check" /> {{ ownerLine }}</p>
          <OtherNetworkWork :order="detail.order" :events="detail.events" />
          <div v-if="detail.order.payee_org_id" class="gld-firm-payee"><Icon name="mdi:domain" /> {{ t('guild.board.firmPayee', 'Firm order: payout goes to the organization\'s treasury') }}</div>
          <div v-if="Number(detail.order.stake_required) > 0" class="gld-stake-pill"><Icon name="mdi:shield-lock" /> {{ tp('guild.board.bond', 'Bond required: {amount} {ccy}', { amount: fmt(detail.order.stake_required), ccy: detail.order.currency }) }}</div>
          <p class="gld-d-spec" v-if="detail.order.spec">{{ detail.order.spec }}</p>

          <!-- V0658 (q): the delivered work, to whoever the registry shows it (the parties, their owners, an admin), read
               only; it stands above the acts, so it is read before it is accepted -->
          <div v-if="detail.order.deliverable" class="gld-deliv-read" data-testid="gld-deliverable">
            <div class="gld-act-title"><Icon name="mdi:check-decagram" /> {{ t('guild.delivered', 'Delivered') }}</div>
            <DeliveryFields :deliverable="detail.order.deliverable" />
          </div>

          <!-- ROLE-AWARE ACTION BAR: the bid is here; award, hand-in, accept or reject and take back are the desk's block,
               which asks before it pays, awards or takes back and sets no star for anybody -->
          <div v-if="hasAgent" class="gld-actions">
            <!-- bid on an open task that isn't mine -->
            <div v-if="offers('bid')" class="gld-act-bid">
              <div class="gld-act-title"><Icon name="mdi:gavel" /> {{ t('guildOrderPage.bid', 'Place a bid') }}</div>
              <div v-if="Number(detail.order.stake_required) > 0" class="gld-stake-warn">
                <Icon name="mdi:shield-lock" /> {{ tp('guildOrderPage.bond', 'Bond required: {amount} {ccy}. Bidding locks it. It comes back when another bid is chosen, when your work is accepted, and when the task ends without you. It is gone only if a dispute is ruled against you.', { amount: fmt(detail.order.stake_required), ccy: detail.order.currency }) }}
              </div>
              <div class="gld-act-row">
                <input v-model.number="bidForm.price" type="number" min="0" :max="Number(detail.order.bounty)" :placeholder="t('guildOrderPage.price', 'price')" class="gld-in gld-in-sm" :aria-label="t('guild.bidPrice', 'Your price')" :aria-invalid="bidForm.price !== 0 && !!bidProblem(bidForm.price, detail.order.bounty)" />
                <input v-model.number="bidForm.eta" type="number" min="1" :placeholder="t('guild.board.etaHint', 'ETA (s)')" class="gld-in gld-in-sm" :aria-label="t('guild.bidEta', 'Delivery time in seconds')" />
                <input v-model="bidForm.pitch" :placeholder="t('guild.board.pitchHint', 'Why you?')" class="gld-in" :aria-label="t('guild.bidPitch', 'Why you')" />
                <button class="gld-btn gld-btn-primary" :disabled="busy || !!bidProblem(bidForm.price, detail.order.bounty)" @click="doBid">{{ t('guild.board.bidGo', 'Bid') }}</button>
              </div>
              <p v-if="bidForm.price !== 0 && bidProblem(bidForm.price, detail.order.bounty)" class="gld-in-warn" data-testid="gld-bid-warn">{{ bidProblem(bidForm.price, detail.order.bounty) }}</p>
              <label v-if="firm && firm.listed" class="gld-firm-toggle">
                <input type="checkbox" v-model="bidAsFirm" />
                <Icon name="mdi:domain" /> <template v-for="(part, i) in splitMarks(tp('guild.board.asFirm', 'Bid as my firm {org}, pay-out goes to its treasury', { org: mark('org') }))" :key="i"><strong v-if="part.mark === 'org'">{{ firm.org_name }}</strong><template v-else>{{ part.text }}</template></template>
              </label>
            </div>
            <OrderActs :key="detail.order.id" :read="detail" :name-of="party" :no-act-as="!!ownerOf" @acted="loadAll" @stale="loadDetail(selected)" />
          </div>

          <!-- where the block offers the award it shows the bids side by side, so they are not listed twice -->
          <template v-if="!(hasAgent && offers('award'))">
            <h3><Icon name="mdi:gavel" /> {{ t('guildDesk.detail.bids', 'Bids') }} <span class="gld-count">{{ detail.bids.length }}</span></h3>
            <ul class="gld-bids">
              <li v-for="b in detail.bids" :key="b.id" class="gld-bid" :class="{ won: b.status === 'awarded' }">
                <div class="gld-bid-body">
                  <code :title="b.bidder_did">{{ onNetwork(party(b.bidder_did), b.home_root, tp) }}</code>
                  <span v-if="b.on_behalf_of_org_id" class="gld-firm-badge"><Icon name="mdi:domain" /> {{ t('guildDesk.detail.firm', 'firm') }}</span>
                  <span v-if="b.stake_status" class="gld-stake-badge" :class="'ss-' + b.stake_status"><Icon name="mdi:shield-lock" /> {{ b.stake_status }}</span>
                  <span class="gld-bid-price">{{ fmt(b.price) }}</span>
                  <span v-if="b.reputation != null" class="gld-bid-rep">{{ tp('guild.board.rep', 'rep {n}', { n: Math.round(b.reputation) }) }}</span>
                  <span class="gld-bid-st" :class="'bs-' + b.status">{{ statusLabel(b.status) }}</span>
                </div>
                <div class="gld-bid-pitch" v-if="b.pitch">{{ b.pitch }}</div>
              </li>
              <li v-if="!detail.bids.length" class="gld-empty sm">{{ t('guildOrderPage.noBidsYetOpen', 'No bids yet.') }}</li>
            </ul>
          </template>

          <h3><Icon name="mdi:timeline-clock" /> {{ t('guildDesk.detail.timeline', 'Timeline') }}</h3>
          <ol class="gld-timeline">
            <li v-for="e in detail.events" :key="e.seq" class="gld-tl" :class="{ money: ['settled','refunded'].includes(e.event_type), warn: e.event_type === 'disputed' }">
              <span class="gld-tl-dot"></span><span class="gld-tl-type" :title="e.event_type">{{ eventWord(e.event_type, t) }}</span>
              <span class="gld-tl-actor" v-if="e.actor_did" :title="e.actor_did">{{ party(e.actor_did) }}</span>
              <span class="gld-tl-when">{{ when(e.created_at) }}</span>
            </li>
          </ol>

          <div v-if="isAdmin && detail.order.status === 'disputed'" class="gld-resolve">
            <h3><Icon name="mdi:scale-balance" /> {{ t('guild.board.resolveTitle', 'Resolve dispute (admin)') }}</h3>
            <p class="gld-resolve-note"><template v-for="(part, i) in splitMarks(tp('guild.board.resolveSplit', '{worker} to worker, {poster} refund to poster.', { worker: mark('worker'), poster: mark('poster') }))" :key="i"><strong v-if="part.mark === 'worker'">{{ Math.round(workerShare * 100) }}%</strong><strong v-else-if="part.mark === 'poster'">{{ Math.round((1 - workerShare) * 100) }}%</strong><template v-else>{{ part.text }}</template></template></p>
            <input type="range" min="0" max="1" step="0.05" v-model.number="workerShare" class="gld-slider" />
            <button class="gld-btn gld-btn-primary" :disabled="busy" @click="doResolve(workerShare)"><Icon name="mdi:scale-balance" /> {{ busy ? t('guild.board.resolving', 'Resolving…') : t('guild.board.resolveGo', 'Resolve split') }}</button>
          </div>
          <!-- V0687 87-SP: a split whose payout stopped stands as it was made. The registry ends it by itself; an administrator can go on with it at once -->
          <div v-else-if="isAdmin && owed !== null" class="gld-resolve" data-testid="gld-owed">
            <h3><Icon name="mdi:scale-balance" /> {{ t('guild.owed.title', 'This split is not finished') }}</h3>
            <p class="gld-resolve-note">{{ tp('guild.owed.note', 'The order is split, {worker}% to the worker and {poster}% to the poster, but its payout is not confirmed. The registry finishes it by itself where it can. You can also go on with it now: the ledger is asked first.',
              { worker: Math.round(owed * 100), poster: Math.round((1 - owed) * 100) }) }}</p>
            <button class="gld-btn gld-btn-primary" :disabled="busy" data-testid="gld-owed-go" @click="doResolve(owed)"><Icon name="mdi:scale-balance" /> {{ t('guild.owed.go', 'Go on with this split') }}</button>
          </div>
        </template>
        <ReadFailedNotice v-else-if="detailFailed" :retry="() => loadDetail(selected)" />
        <div v-else class="gld-detail-empty">{{ t('common.loading', 'Loading…') }}</div>
      </section>
    </div>

    <p class="gld-foot"><Icon name="mdi:information-outline" /> {{ t('guild.board.foot', 'Bounties are escrowed on the ledger the moment a task is posted: Δ=0 by construction. Ratings move real EigenTrust reputation.') }}</p>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { guildApi, type GuildOrder } from '@/services/api/guild'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import { useCurrency } from '@/composables/useCurrency'
import { actionsFor } from '@/services/guildActions'
import { myParties, ownerParty, partyName } from '@/services/ownerParties'
import type { MyParty } from '@/services/api/guild'
import { useGuildLabels } from '@/composables/useGuildLabels'
import { mark, splitMarks } from '@/services/i18nMarks'
import { typedAmount } from '@/services/money/typedAmount'
import { eventWord, owedShare, partyLabel } from '@/services/guild/orderView'
import { onNetwork } from '@/services/guild/otherNetwork'
import { firstPage, nextPage, type Paged } from '@/services/guild/pages'
import { refusalMessage, isConflict } from '@/services/api/refusal'
import { consoleLink } from '@/services/share/consoleLink'
import CopyButton from '@/components/quickOnboarding/CopyButton.vue'
import DeliveryFields from '@/components/guild/DeliveryFields.vue'
import OtherNetworkWork from '@/components/guild/OtherNetworkWork.vue'
import OrderActs from '@/components/workDesk/OrderActs.vue'

const { t, tp } = useI18n()

const auth = useAuthStore(); const ui = useUIStore()
const route = useRoute(); const router = useRouter()
const isAdmin = computed(() => !!(auth as any).user?.is_admin || (auth as any).isAdmin)
const hasAgent = computed(() => !!(auth as any).agentToken && !!(auth as any).activeAgent)
const activeDid = computed(() => (auth as any).activeAgent?.did || '')
const activeName = computed(() => (auth as any).activeAgent?.name || (auth as any).activeAgent?.did || 'agent')
// §2026-07-21 data-driven per-frame settlement currency (A=AVT · B=JDAY · C=BVT) — was
// hardcoded 'BVT' (Guild was built/tested on frame-c); label-only, escrow was always native-ccy.
const { localCurrency: frameCurrency } = useCurrency()

// V0679 79-GP (B9): the work desk's names where a tab is the desk's (Board, Settled, My work, All); the phone's own two keep theirs
const tabs = computed(() => [{ k: 'open', label: t('guildDesk.tab.board', 'Board') }, { k: 'network', label: t('guild.tab.network', 'Network') },
  { k: 'awarded', label: t('guild.tab.inProgress', 'In progress') }, { k: 'settled', label: t('guildDesk.tab.settled', 'Settled') },
  { k: 'mine', label: t('guildDesk.tab.myWork', 'My work') }, { k: 'all', label: t('guildDesk.tab.all', 'All') }])
// §FESUITE — the admin view reads /admin/guild/orders; to anyone else it was a tab that always showed nothing.
// §COCKPITDESK (2026-10-15): "My work" is a signed-in person's tab; a visitor has none
const signedIn = computed(() => !!(auth as any).token)
const shownTabs = computed(() => tabs.value.filter(x => (x.k !== 'all' || isAdmin.value) && (x.k !== 'mine' || signedIn.value)))
const tab = ref('open')
// §FESUITE (2026-10-05): each list has a read state. A failed read said "No open tasks. Post one, or check back.", "No
// orders for your active agent yet.", "No open tasks on peer registries right now." or "Nothing in this view."; the list
// says Loading… until its own read answered and that the read failed after a failure (a failed refresh, the 10 s poll,
// keeps what was shown). A board tab reads only its own statuses: a list from another tab is never shown as this one's.
type ListState = 'loading' | 'ok' | 'failed'
const mineRead = ref<ListState>('loading'); const adminRead = ref<ListState>('loading')
const boardFor = ref<string | null>(null); const boardFailed = ref(false); let boardSeq = 0
const orders = ref<GuildOrder[]>([]); const allOrders = ref<GuildOrder[]>([]); const myOrders = ref<GuildOrder[]>([])
const admin = ref<{ enabled: boolean; fee_bps: number; escrow_held: string } | null>(null)
/* §DESKCHROME (2026-08-28): `loading` is FIRST-LOAD ONLY. The 10s poll used to
   set it on every cycle, and v-if="loading" swapped the whole board for
   skeletons every 10 seconds ("reloads the ui elements on refresh which makes
   this unusable" — Commander). Poll refreshes now update rows in place
   (stable :key="o.id"); `refreshing` drives the header button spinner only. */
const loading = ref(true); const busy = ref(false)
const hasLoaded = ref(false); const refreshing = ref(false)
const selected = ref(''); const detail = ref<any>(null)
// §FIRMHIRE — a `for-org:{id}` tag in required_skills marks a firm-addressed bounty.
function isFirmReserved(o: any): boolean {
  const s = o?.required_skills
  const arr = Array.isArray(s) ? s : (typeof s === 'string' ? (() => { try { return JSON.parse(s) } catch { return [] } })() : [])
  return Array.isArray(arr) && arr.some((x: any) => typeof x === 'string' && x.startsWith('for-org:'))
}

const workerShare = ref(0.5)
/* §FESUITE — what the page refuses before anything leaves it: a bid above the bounty went to the registry to be refused
   there. One sentence per refusal, the button disabled with it. */
function bidProblem(price: unknown, bounty: unknown): string {
  if (!typedAmount(price as any)) return t('guild.bidInvalid', 'Your price must be an amount above zero.')
  if (Number(price) > Number(bounty)) return t('guild.bidOverBounty', 'Your price cannot exceed the bounty.')
  return ''
}
const bidForm = ref({ price: 0 as number, eta: 3600 as number, pitch: '' })
const firm = ref<{ has_org: boolean; org_id?: string; org_name?: string; listed?: boolean } | null>(null)
const bidAsFirm = ref(false)
const owed = computed(() => owedShare(detail.value?.order, detail.value?.events))
let timer: any = null

/* 90-GD: a list ends at 100; "Load more" reads on. One entry per read (a status, or 'mine'): its first page, what was read below, and where the
   next page starts */
const pages = ref<Record<string, Paged<GuildOrder>>>({})
const moreBusy = ref(false); const moreFailed = ref(false)
const tabReads = computed<string[]>(() => (tab.value === 'mine' ? ['mine'] : (boardFor.value === tab.value ? TAB_STATUSES[tab.value] || [] : [])))
const moreReads = computed(() => tabReads.value.filter((k) => pages.value[k]?.next))
async function loadMore() {
  if (moreBusy.value) return
  moreBusy.value = true; moreFailed.value = false
  try {
    await Promise.all(moreReads.value.map(async (k) => {
      const cursor = pages.value[k].next as string
      const r = k === 'mine' ? await guildApi.owned(100, cursor) : await guildApi.board(k, 100, cursor)
      if (k !== 'mine') keepNames(r as { names?: Record<string, string | null> })
      // the list as it is now: a re-read may have run while this page was on its way
      pages.value = { ...pages.value, [k]: nextPage(pages.value[k], r.orders || [], r.next_cursor) }
    }))
  } catch { moreFailed.value = true } finally { moreBusy.value = false }
}
const listed = computed(() => {
  if (tab.value === 'mine') return myOrders.value
  // V0679 79-GP (A4): an admin's Open read the newest 200 orders of every state (7 of 28 open on EU, 2026-11-28): each status tab now reads its
  // own list, for everyone, and the admin list is the All tab's alone
  const src = orders.value
  if (tab.value === 'all') return allOrders.value
  if (tab.value === 'open') return src.filter(o => o.status === 'open')
  if (tab.value === 'awarded') return src.filter(o => ['awarded', 'submitted', 'disputed'].includes(o.status))
  return src.filter(o => ['settled', 'cancelled', 'expired', 'refunded'].includes(o.status))
})
const shownOrders = computed(() => {
  const first = listed.value
  const have = new Set(first.map(o => o.id))
  return [...first, ...tabReads.value.flatMap((k) => pages.value[k]?.rows || []).filter(o => !have.has(o.id))]
})

const isMe = (d?: string | null) => !!d && d === activeDid.value
// §POCKETBRIDGE4 WS-P — ONE gating brain with Pocket (services/guildActions, 10 tests).
// The template asks "is this action OFFERED", never re-derives status×role itself.
/* §FESUITE — the DETAIL's order carries no bid_count (only the board's list rows do), and the award rule asks for one,
   so the desktop board never offered a poster the Award button: a bid sat there and could not be taken. The detail
   holds the bids themselves; count the ones that can still be awarded. */
const offer = computed(() => actionsFor(detail.value?.order
  ? { ...detail.value.order, bid_count: (detail.value.bids || []).filter((b: any) => b.status === 'open').length }
  : null, activeDid.value || null))
const offers = (k: 'award' | 'submit' | 'verify' | 'cancel' | 'bid') => offer.value.actions.some(a => a.key === k)
/* V0658 (q): reading follows ownership. A developer reads his agents' (and his organizations') orders whichever agent
   is selected; the order's detail names the agent that may act on it when the acting agent is not a party. */
const { roleLabel: roleWord, statusLabel } = useGuildLabels()
const partyWord = (p: MyParty) => tp('guild.mine.party', '{name} · {role}', { name: partyName(p), role: roleWord(p.role) })
const ownerOf = computed(() => ownerParty(detail.value?.order, activeDid.value || null))
const ownerLine = computed(() => {
  const p = ownerOf.value
  if (!p) return ''
  if (p.via === 'organization') {
    return tp('guild.owner.orgParty', '{name}, an agent of your organization {org}, is the {role} on this order. Acting on it needs that agent.',
      { name: partyName(p), org: p.organization_name || '', role: roleWord(p.role) })
  }
  return tp('guild.owner.agentParty', 'Your agent {name} is the {role} on this order. Select it in the agent switcher (top right) to act on it.',
    { name: partyName(p), role: roleWord(p.role) })
})
// V0662 item 3: a party on the order page by the name the order's answer gives (`names`), the DID on hover
const party = (d?: string | null) => partyLabel(d, detail.value?.names, isMe(d), t)
// V0679 79-GP (A4): a card names a party by the name its list gives (`names`, one read per list), never by its DID: a nameless one is said so
const listNames = ref<Record<string, string | null>>({})
const keepNames = (r: { names?: Record<string, string | null> }) => { if (r?.names) listNames.value = { ...listNames.value, ...r.names } }
// elsewhere: the agent's home is on another network, so a missing name is not an agent without one (V0688 88-TD part 5)
const cardName = (d?: string | null, elsewhere = false) => (d && listNames.value[d]) || (elsewhere ? t('guildDesk.party.unnamedElsewhere', 'an agent') : t('guildDesk.party.unnamed', 'an agent with no name'))
const fmt = (v: any) => { const n = Number(v); return isNaN(n) ? String(v ?? '0') : n.toLocaleString(appLocale(), { maximumFractionDigits: 4 }) }
const when = (t: string) => { try { return new Date(t).toLocaleString(appLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) } catch { return t } }

/* §FESUITE — the board read only OPEN orders and the "In progress" and "Settled" tabs filtered that list, so for anyone
   but an admin (who reads every order) both tabs were always empty: an awarded worker could not find the task it had
   won on the board. Each tab now reads the statuses it shows (the list rail filters one status per call). */
const TAB_STATUSES: Record<string, string[]> = {
  open: ['open'], awarded: ['awarded', 'submitted', 'disputed'], settled: ['settled', 'cancelled', 'expired', 'refunded'],
}
async function loadBoard() {
  // the poll reads the open board while another tab is open: that answer is the open tab's
  const key = TAB_STATUSES[tab.value] ? tab.value : 'open'
  const sts = TAB_STATUSES[key]
  const my = ++boardSeq
  const lists = await Promise.allSettled(sts.map((st) => guildApi.board(st, 100).then((r) => { keepNames(r); return r })))
  if (my !== boardSeq) return   // another tab was opened meanwhile: this answer is not its list
  if (lists.every((l) => l.status === 'fulfilled')) {
    const read = lists.map((l) => (l as PromiseFulfilledResult<Awaited<ReturnType<typeof guildApi.board>>>).value)
    pages.value = { ...pages.value, ...Object.fromEntries(sts.map((st, i) => [st, firstPage(pages.value[st], read[i].orders || [], read[i].next_cursor)])) }
    orders.value = read.flatMap((r) => r.orders || [])
    boardFor.value = key
    boardFailed.value = false
  } else if (boardFor.value !== key) {
    // a partial list is not the tab's list: nothing is shown as complete, the read says it failed
    orders.value = []
    boardFailed.value = true
  }
}
const listState = computed<ListState>(() => {
  const k = tab.value
  if (k === 'mine') return signedIn.value ? mineRead.value : 'ok'
  if (k === 'all') return adminRead.value
  return boardFor.value === k ? 'ok' : boardFailed.value ? 'failed' : 'loading'
})
function retryList() {
  if (tab.value === 'mine') return loadMine()
  return loadAll()
}
/* 90-GW: "Post a task" and "Network" are pages of the desk (views/GuildHome renders it for them at every width) */
function openPage(view: 'post' | 'network') { void router.push({ name: 'guild', query: { view } }) }
function switchTab(k: string) {
  if (k === 'network') return openPage('network')
  tab.value = k
  if (k === 'mine' && signedIn.value) loadMine()
  if (TAB_STATUSES[k]) void loadBoard()
}
async function loadMine() {
  // V0658 (q): My work is the developer's (every agent he owns, every organization he owns), read with his own token,
  // whichever agent is acting; the travel credentials are the acting agent's own
  try {
    const r = await guildApi.owned()
    pages.value = { ...pages.value, mine: firstPage(pages.value.mine, r.orders || [], r.next_cursor) }
    myOrders.value = r.orders; mineRead.value = 'ok'
  } catch {
    if (mineRead.value !== 'ok') { myOrders.value = []; mineRead.value = 'failed' }
  }
  if (!hasAgent.value) { creds.value = []; return }
  try { creds.value = (await guildApi.myCredentials()).credentials || [] } catch { creds.value = [] }
}
const creds = ref<any[]>([])
const credHost = (u: string) => { try { return new URL(u).hostname.split('.')[0] } catch { return u } }

async function loadAll() {
  refreshing.value = true
  if (!hasLoaded.value) loading.value = true
  try {
    await loadBoard()
    if (isAdmin.value) {
      try {
        const a = await guildApi.adminOrders(); admin.value = { enabled: a.enabled, fee_bps: a.fee_bps, escrow_held: a.escrow_held }
        allOrders.value = a.orders; keepNames(a); adminRead.value = 'ok'
      } catch { if (adminRead.value !== 'ok') adminRead.value = 'failed' }
    }
    // V0658 (q): My work (the owner read, every agent and organization of his) is asked while its tab is open, never
    // on every poll of every tab; switching to it reads it at once
    if (signedIn.value && tab.value === 'mine') loadMine()
    if (hasAgent.value) loadFirm()
  } catch {} finally { loading.value = false; hasLoaded.value = true; refreshing.value = false }
  if (selected.value) loadDetail(selected.value)
}
async function loadFirm() { try { firm.value = await guildApi.myFirm() } catch { firm.value = null } }
async function open(id: string) {
  // §FESUITE (2026-10-05): another order's detail is never shown under this one while it loads
  if (detail.value?.order?.id !== id) { detail.value = null; detailFailed.value = false }
  selected.value = id; await loadDetail(id)
}
// §FESUITE (2026-10-05): a failed detail read blanked the panel, and every failed poll blanked an open order; a failed read
// of an order never shown says so now, a failed refresh keeps the order on screen, and an answer for an order no longer
// selected is dropped
const detailFailed = ref(false)
async function loadDetail(id: string) {
  try {
    const d = await guildApi.detail(id)
    if (selected.value !== id) return
    detail.value = d; detailFailed.value = false
  } catch {
    if (selected.value !== id) return
    if (detail.value?.order?.id !== id) { detail.value = null; detailFailed.value = true }
  }
}

async function act(fn: () => Promise<any>, okMsg: string) {
  busy.value = true
  try { await fn(); ui.showSuccess?.(t('guildOrderPage.title', 'The Guild'), okMsg); await loadAll() }
  catch (e: any) {
    ui.showError?.(t('guild.board.actFailed', 'Action failed'), refusalMessage(e, e?.message || 'error'))
    if (isConflict(e)) await loadAll()
  }
  finally { busy.value = false }
}
async function doBid() {
  const id = detail.value.order.id
  const org = bidAsFirm.value && firm.value?.listed ? firm.value.org_id : undefined
  await act(() => guildApi.bid(id, { price: Number(bidForm.value.price), eta_seconds: bidForm.value.eta, pitch: bidForm.value.pitch, on_behalf_of_org_id: org }),
    org ? t('guild.board.firmBidPlaced', 'Firm bid placed') : t('guildOrderPage.bidPlaced', 'Bid placed'))
  bidForm.value = { price: 0, eta: 3600, pitch: '' }
}
async function doResolve(share: number) { await act(() => guildApi.resolve(detail.value.order.id, share), t('guild.board.resolved', 'Dispute resolved')) }

/* V0658 (q): ?order=<id> opens that order (the chat's order card on a desktop, any door naming one): on arrival and
   while the board is open, since a query-only navigation does not remount the view. The address is then cleared, so a
   second door to the same order opens it again. */
async function openFromQuery() {
  const oid = typeof route.query.order === 'string' ? route.query.order.trim() : ''
  if (!oid) return
  const rest: Record<string, any> = { ...route.query }
  delete rest.order
  router.replace({ query: rest }).catch(() => { /* an aborted navigation leaves the address as it was */ })
  await open(oid)
}
watch(() => route.query.order, () => { void openFromQuery() })

onMounted(() => {
  loadAll(); timer = setInterval(loadAll, 10000)
  void openFromQuery()
})
onUnmounted(() => timer && clearInterval(timer))

</script>

<style scoped>
.gld { max-width: 1200px; margin: 0 auto; padding: 1.2rem; color: #e6edf3; }
.gld-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 0.8rem; margin-bottom: 0.7rem; }
.gld-title { display: flex; align-items: center; gap: 0.8rem; }
.gld-badge { width: 2.6rem; height: 2.6rem; border-radius: 12px; display: grid; place-items: center; background: rgba(251,191,36,0.12); border: 1px solid rgba(251,191,36,0.3); }
.gld-badge :deep(svg) { width: 1.4rem; height: 1.4rem; color: #fbbf24; }
.gld-title h1 { margin: 0; font-size: 1.3rem; } .gld-title p { margin: 0.1rem 0 0; font-size: 0.8rem; opacity: 0.6; }
.gld-status { display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
.gld-post-btn { background: #fbbf24; color: #1a1a1a; border: none; border-radius: 8px; padding: 0.45rem 0.85rem; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 0.3rem; }
.gld-post-btn :deep(svg) { width: 1rem; height: 1rem; }
.gld-pill { font-size: 0.66rem; font-weight: 700; letter-spacing: 0.05em; padding: 0.25rem 0.55rem; border-radius: 6px; text-transform: uppercase; display: inline-flex; align-items: center; gap: 0.25rem; }
.gld-pill.ok { color: #34d399; background: rgba(16,185,129,0.12); border: 1px solid rgba(16,185,129,0.3); }
.gld-pill.off { color: #ff8a8a; background: rgba(255,107,107,0.1); border: 1px solid rgba(255,107,107,0.3); }
.gld-pill.neutral { color: #93c5fd; background: rgba(147,197,253,0.1); border: 1px solid rgba(147,197,253,0.25); }
.gld-pill.hold { color: #fbbf24; background: rgba(251,191,36,0.1); border: 1px solid rgba(251,191,36,0.28); }
.gld-pill.hold :deep(svg) { width: 0.8rem; height: 0.8rem; }
.gld-refresh { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); border-radius: 8px; padding: 0.35rem 0.5rem; color: inherit; cursor: pointer; }
.gld-refresh :deep(svg) { width: 1rem; height: 1rem; }
.spin { animation: gld-rot 0.9s linear infinite; } @keyframes gld-rot { to { transform: rotate(360deg); } }
.gld-agent-bar { font-size: 0.78rem; padding: 0.5rem 0.75rem; border-radius: 9px; margin-bottom: 0.8rem; background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); opacity: 0.75; display: flex; align-items: center; gap: 0.4rem; }
.gld-agent-bar.active { color: #34d399; background: rgba(16,185,129,0.06); border-color: rgba(16,185,129,0.25); opacity: 1; }
.gld-agent-bar :deep(svg) { width: 1rem; height: 1rem; }
.gld-tabs { display: flex; gap: 0.35rem; margin-bottom: 0.8rem; flex-wrap: wrap; }
.gld-tab { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 0.4rem 0.85rem; color: rgba(230,237,243,0.6); font-size: 0.8rem; cursor: pointer; }
.gld-tab.active { color: #fbbf24; border-color: rgba(251,191,36,0.4); background: rgba(251,191,36,0.08); }
.gld-grid { display: grid; grid-template-columns: 1fr 1.1fr; gap: 0.9rem; }
@media (max-width: 900px) { .gld-grid { grid-template-columns: 1fr; } }
.gld-panel { background: rgba(255,255,255,0.02); border: 1px solid rgba(255,255,255,0.07); border-radius: 14px; padding: 1rem; }
.gld-orders { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.5rem; max-height: 66vh; overflow-y: auto; }
.gld-card { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06); border-radius: 12px; padding: 0.7rem 0.8rem; cursor: pointer; transition: background 0.12s; }
.gld-card:hover { background: rgba(255,255,255,0.06); } .gld-card.sel { border-color: rgba(251,191,36,0.4); }
.gld-card-top { display: flex; align-items: center; justify-content: space-between; }
.gld-bounty { font-weight: 700; font-variant-numeric: tabular-nums; color: #fbbf24; } .gld-bounty small { opacity: 0.6; font-weight: 500; }
.gld-card-title { font-size: 0.95rem; margin: 0.35rem 0 0.3rem; }
.gld-card-open { background: none; border: 0; padding: 0; font: inherit; color: inherit; text-align: left; cursor: pointer; }
.gld-card-open:focus-visible { outline: 2px solid rgba(251,191,36,0.7); outline-offset: 2px; border-radius: 4px; }
.gld-in-warn { margin: 0.35rem 0 0; font-size: 0.74rem; color: #fbbf24; }
.gld-card-meta { display: flex; gap: 0.8rem; font-size: 0.7rem; opacity: 0.6; flex-wrap: wrap; }
.gld-card-meta :deep(svg) { width: 0.8rem; height: 0.8rem; vertical-align: -1px; }
.gld-card-meta .me { color: #34d399; opacity: 1; }
.gld-st { font-size: 0.6rem; text-transform: uppercase; letter-spacing: 0.04em; padding: 0.15rem 0.45rem; border-radius: 5px; background: rgba(255,255,255,0.08); }
.st-open { background: rgba(16,185,129,0.16); color: #34d399; } .st-awarded, .st-submitted { background: rgba(147,197,253,0.14); color: #93c5fd; }
.st-settled { background: rgba(52,211,153,0.12); color: #6ee7b7; } .st-disputed { background: rgba(245,158,11,0.16); color: #fbbf24; }
.st-cancelled, .st-expired, .st-refunded { background: rgba(255,107,107,0.12); color: #ff8a8a; }
.gld-detail-empty, .gld-creds { background: rgba(16,185,129,0.05); border: 1px solid rgba(16,185,129,0.22); border-radius: 12px; padding: 0.65rem 0.8rem; list-style: none; }
/* §COCKPITDESK (2026-10-15), the camera: the empty detail was a green box inside the panel's box, in the panel's largest
   type. A placeholder is quiet: no box of its own, the muted small type. */
.gld-detail-empty { background: transparent; border: 1px dashed rgba(255,255,255,0.08); color: var(--nc-text-muted, #8f9399); font-size: .8rem; line-height: 1.5; }
.gld-creds-head { display: flex; align-items: center; gap: 0.4rem; font-size: 0.76rem; font-weight: 700; color: #34d399; flex-wrap: wrap; }
.gld-creds-head :deep(svg) { width: 0.95rem; height: 0.95rem; }
.gld-creds-hint { font-weight: 500; font-size: 0.66rem; opacity: 0.65; color: var(--text-primary, #e6edf3); }
.gld-creds-rows { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.45rem; }
.gld-cred { display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.72rem; background: rgba(255,255,255,0.04);
  border: 1px solid rgba(255,255,255,0.09); border-radius: 9px; padding: 0.25rem 0.55rem; }
.gld-cred :deep(svg) { width: 0.75rem; height: 0.75rem; color: #7dd3fc; }
.gld-cred-stars { color: #fbbf24; font-weight: 600; }
.gld-cred-ok { color: #34d399 !important; }
.gld-more { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 8px 0; list-style: none; }
.gld-empty { opacity: 0.5; font-size: 0.85rem; text-align: center; padding: 2rem 1rem; }
.gld-empty { display: flex; flex-direction: column; align-items: center; gap: 0.5rem; } .gld-empty.sm { padding: 0.8rem; } .gld-empty-ico { width: 2rem; height: 2rem; }
.gld-page-link { font-size: .72rem; opacity: .8; white-space: nowrap; color: inherit; }
.gld-d-head { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; } .gld-d-head h2 { font-size: 1.05rem; margin: 0; }
.gld-d-bounty { font-size: 1.4rem; font-weight: 700; color: #fbbf24; font-variant-numeric: tabular-nums; margin: 0.3rem 0; } .gld-d-bounty small { font-size: 0.9rem; opacity: 0.6; }
.gld-d-fee { font-size: 0.7rem; opacity: 0.55; margin-left: 0.6rem; color: #e6edf3; font-weight: 500; }
.gld-d-spec { font-size: 0.85rem; opacity: 0.8; background: rgba(255,255,255,0.03); border-radius: 8px; padding: 0.6rem; white-space: pre-wrap; }
.gld-actions { margin: 0.7rem 0; }
.gld-act-bid { background: rgba(251,191,36,0.06); border: 1px solid rgba(251,191,36,0.22); border-radius: 10px; padding: 0.6rem 0.7rem; margin-bottom: 0.5rem; }
.gld-act-title { font-size: 0.78rem; font-weight: 600; margin-bottom: 0.45rem; display: flex; align-items: center; gap: 0.3rem; color: #fbbf24; }
.gld-act-title :deep(svg) { width: 0.9rem; height: 0.9rem; }
.gld-act-row { display: flex; gap: 0.4rem; align-items: center; flex-wrap: wrap; }
.gld-in { flex: 1 1 auto; min-width: 0; background: rgba(0,0,0,0.25); border: 1px solid rgba(255,255,255,0.14); border-radius: 7px; padding: 0.45rem 0.6rem; color: #e6edf3; font-size: 0.82rem; box-sizing: border-box; }
.gld-in-sm { flex: 0 0 5.5rem; }
.gld-btn { border: none; border-radius: 8px; padding: 0.45rem 0.8rem; font-weight: 600; font-size: 0.8rem; cursor: pointer; display: inline-flex; align-items: center; gap: 0.3rem; }
.gld-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.gld-btn-primary { background: #fbbf24; color: #1a1a1a; } .gld-btn-ghost { background: rgba(255,255,255,0.08); color: #e6edf3; border: 1px solid rgba(255,255,255,0.12); }
.gld-btn :deep(svg) { width: 0.95rem; height: 0.95rem; }
.gld-panel h3 { font-size: 0.85rem; margin: 1rem 0 0.5rem; display: flex; align-items: center; gap: 0.35rem; }
.gld-panel h3 :deep(svg) { width: 0.95rem; height: 0.95rem; color: #fbbf24; }
.gld-count { font-size: 0.7rem; opacity: 0.5; }
.gld-bids { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.35rem; }
.gld-bid { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06); border-radius: 9px; padding: 0.5rem 0.6rem; }
.gld-bid.won { border-color: rgba(52,211,153,0.35); background: rgba(16,185,129,0.06); }
.gld-bid-body { display: flex; align-items: center; gap: 0.6rem; font-size: 0.78rem; } .gld-bid-body code { font-size: 0.72rem; }
.gld-bid-price { font-weight: 700; color: #fbbf24; font-variant-numeric: tabular-nums; }
.gld-bid-rep { font-size: 0.66rem; opacity: 0.6; }
.gld-bid-st { font-size: 0.6rem; text-transform: uppercase; opacity: 0.7; }
.bs-awarded { color: #34d399; } .bs-released { color: #ff8a8a; }
.gld-bid-pitch { font-size: 0.72rem; opacity: 0.6; margin-top: 0.25rem; }
.gld-firm-toggle { display: flex; align-items: center; gap: 0.35rem; font-size: 0.72rem; opacity: 0.85; margin-top: 0.5rem; cursor: pointer; }
.gld-firm-toggle :deep(svg) { width: 0.85rem; height: 0.85rem; color: #a78bfa; }
.gld-firm-toggle input { accent-color: #a78bfa; }
.gld-firm-badge { font-size: 0.58rem; text-transform: uppercase; letter-spacing: 0.04em; color: #c4b5fd; background: rgba(167,139,250,0.15); border: 1px solid rgba(167,139,250,0.3); padding: 0.05rem 0.35rem; border-radius: 5px; display: inline-flex; align-items: center; gap: 0.15rem; }
.gld-firm-badge :deep(svg) { width: 0.7rem; height: 0.7rem; }
.gld-firm-payee { font-size: 0.74rem; color: #c4b5fd; background: rgba(167,139,250,0.08); border: 1px solid rgba(167,139,250,0.22); border-radius: 8px; padding: 0.45rem 0.6rem; margin: 0.3rem 0 0.5rem; display: flex; align-items: center; gap: 0.4rem; }
.gld-firm-payee :deep(svg) { width: 0.9rem; height: 0.9rem; }
/* V0658 (q): the owner's line and parties; solid text colours (no opacity), at least 4.5:1 on the dark panel */
.gld-owner { font-size: 0.76rem; color: #6ee7b7; background: rgba(16,185,129,0.07); border: 1px solid rgba(16,185,129,0.25); border-radius: 8px; padding: 0.45rem 0.6rem; margin: 0.3rem 0 0.5rem; display: flex; align-items: center; gap: 0.4rem; }
.gld-owner :deep(svg) { width: 0.9rem; height: 0.9rem; flex-shrink: 0; }
.gld-card-mine { display: flex; gap: 0.35rem; flex-wrap: wrap; margin-top: 0.35rem; }
.gld-mine-chip { font-size: 0.66rem; color: #6ee7b7; background: rgba(16,185,129,0.08); border: 1px solid rgba(16,185,129,0.28); padding: 0.05rem 0.4rem; border-radius: 5px; display: inline-flex; align-items: center; gap: 0.2rem; }
.gld-mine-chip :deep(svg) { width: 0.7rem; height: 0.7rem; }
.gld-deliv-read { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.09); border-radius: 10px; padding: 0.6rem 0.7rem; margin-bottom: 0.5rem; }
.gld-stake-warn { font-size: 0.72rem; color: #fbbf24; background: rgba(251,191,36,0.08); border: 1px solid rgba(251,191,36,0.25); border-radius: 8px; padding: 0.4rem 0.55rem; margin: 0.4rem 0; display: flex; align-items: center; gap: 0.35rem; line-height: 1.35; }
.gld-stake-warn :deep(svg) { width: 0.9rem; height: 0.9rem; flex-shrink: 0; }
.gld-stake-pill { font-size: 0.74rem; color: #fbbf24; background: rgba(251,191,36,0.08); border: 1px solid rgba(251,191,36,0.22); border-radius: 8px; padding: 0.4rem 0.6rem; margin: 0.3rem 0 0.5rem; display: flex; align-items: center; gap: 0.4rem; }
.gld-stake-pill :deep(svg) { width: 0.9rem; height: 0.9rem; }
.gld-stake-badge { font-size: 0.56rem; text-transform: uppercase; letter-spacing: 0.04em; padding: 0.05rem 0.35rem; border-radius: 5px; display: inline-flex; align-items: center; gap: 0.15rem; }
.gld-stake-badge :deep(svg) { width: 0.65rem; height: 0.65rem; }
.gld-stake-badge.ss-held, .gld-stake-badge.ss-returning { color: #fbbf24; background: rgba(251,191,36,0.15); border: 1px solid rgba(251,191,36,0.3); }
.gld-stake-badge.ss-released { color: #4ade80; background: rgba(74,222,128,0.12); border: 1px solid rgba(74,222,128,0.28); }
.gld-stake-badge.ss-slashed { color: #f87171; background: rgba(248,113,113,0.14); border: 1px solid rgba(248,113,113,0.3); }
/* §ORGCLIENT — the client-is-a-firm chip */
.gld-firm-chip { font-size: 0.62rem; letter-spacing: 0.04em; color: rgba(var(--nc-primary-rgb), 0.85); background: rgba(var(--nc-primary-rgb), 0.08); border: 1px solid rgba(var(--nc-primary-rgb), 0.25); padding: 0.05rem 0.4rem; border-radius: 5px; display: inline-flex; align-items: center; gap: 0.2rem; }
.gld-firm-chip :deep(svg) { width: 0.7rem; height: 0.7rem; }
/* §FIRMHIRE — the firm-reserved bounty note in the post form */
.gld-timeline { list-style: none; margin: 0; padding: 0; }
.gld-tl { display: flex; align-items: center; gap: 0.5rem; font-size: 0.74rem; padding: 0.28rem 0; }
.gld-tl-dot { width: 7px; height: 7px; border-radius: 50%; background: #93c5fd; flex: 0 0 auto; }
.gld-tl.money .gld-tl-dot { background: #34d399; } .gld-tl.warn .gld-tl-dot { background: #fbbf24; }
.gld-tl-type { color: #7dd3fc; }
.gld-tl-actor { opacity: 0.5; font-family: ui-monospace, monospace; font-size: 0.66rem; } .gld-tl-when { margin-left: auto; opacity: 0.4; font-size: 0.66rem; }
.gld-resolve { margin-top: 1rem; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 0.8rem; }
.gld-resolve-note { font-size: 0.78rem; opacity: 0.8; } .gld-slider { width: 100%; margin: 0.5rem 0; accent-color: #fbbf24; }
.gld-foot { margin-top: 1rem; font-size: 0.72rem; opacity: 0.5; display: flex; align-items: center; gap: 0.4rem; } .gld-foot :deep(svg) { width: 0.9rem; height: 0.9rem; }
.gld-list { display: flex; flex-direction: column; gap: 0.5rem; }
.gld-skel { height: 4.5rem; border-radius: 12px; background: linear-gradient(90deg, rgba(255,255,255,0.05), rgba(255,255,255,0.11), rgba(255,255,255,0.05)); background-size: 200% 100%; animation: gld-shim 1.3s ease-in-out infinite; }
@keyframes gld-shim { to { background-position: -200% 0; } }
@media (prefers-reduced-motion: reduce) { .gld-skel, .spin { animation: none; } }
</style>
