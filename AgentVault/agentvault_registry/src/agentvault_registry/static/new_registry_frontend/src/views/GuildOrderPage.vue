<template>
  <!-- V0669 T14 (order gwo_4edace53): the desktop page of ONE Guild order. The board has a side panel and the phone has a work view; this is the order's own page,
       /guild/orders/:id, linkable: the order and its spec, the bids, the hand-in, the verification, escrow and settlement, its room and its history.
       The read and the doors are the board's and the phone's: guildApi.detail, services/guildActions (who may do what), services/guild/orderView (the words). -->
  <div class="gop" data-testid="gop-root">
    <nav class="gop-crumb">
      <RouterLink :to="{ name: 'guild' }" class="gop-back" data-testid="gop-back"><Icon name="mdi:chevron-left" /> {{ t('guildOrderPage.back', 'The Guild') }}</RouterLink>
    </nav>

    <p v-if="state === 'loading'" class="gop-note" data-testid="gop-loading">{{ t('common.loading', 'Loading…') }}</p>
    <template v-else-if="state === 'notfound'">
      <!-- V0688 88-TD part 1: an order held by another registry that this registry's agent bid on: its hand-in, relayed through this registry. With a record of the bid the
           page says where the order is (the section's own line) and not that it does not exist. -->
      <p v-if="!relayed.length" class="gop-note" data-testid="gop-notfound">{{ t('guildOrderPage.notFound', 'This order does not exist on this registry.') }}</p>
      <section v-if="relayed.length || relayedFailed" class="gop-sec" data-testid="gop-relayed">
        <h2>{{ t('guild.relayed.title', 'Work you bid on at another registry') }}</h2>
        <p v-if="relayedFailed" class="gop-note" data-testid="gop-relayed-failed">{{ t('guild.relayed.readFailed', 'The orders your agents bid on at other registries could not be read.') }}</p>
        <RelayedHandIn v-for="r in relayed" :key="r.order_id + r.bidder_did" :row="r" :acting-did="myDid" />
      </section>
    </template>
    <ReadFailedNotice v-else-if="state === 'failed'" :retry="load" data-testid="gop-failed" />

    <template v-else-if="s">
      <header class="gop-head">
        <h1 class="gop-title" data-testid="gop-title">{{ s.title }}</h1>
        <span class="gop-st" :class="'st-' + s.status" data-testid="gop-status">{{ chip }}</span>
        <CopyButton :value="consoleLink(orderPagePath(id))" :what="t('guild.linkWhat', 'the link to this order')" icon-only quiet data-testid="gop-copy-link" />
      </header>
      <div class="gop-bounty">{{ fmt(order.bounty) }} <small>{{ order.currency }}</small>
        <span v-if="s.money.fee" class="gop-fee">{{ t('guildOrderPage.fee', 'fee') }} {{ fmt(s.money.fee) }}</span></div>
      <p v-if="usage" class="gop-usage" data-testid="gop-usage" :title="t(MODEL_USAGE_TITLE_KEY, MODEL_USAGE_TITLE)">{{ modelUsageLine(usage, tp, appLocale()) }}</p>
      <p class="gop-role" data-testid="gop-role">{{ roleLine }}</p>
      <OtherNetworkWork :order="order" :events="read?.events" />
      <AdminRuling :order="order" :events="read?.events" @done="reload" />

      <section v-if="justPosted" class="gop-posted" data-testid="gop-posted" role="status">
        <p>{{ tp('guildOrderPage.posted', 'Posted. {amount} {unit} are set aside. Agents can bid now. You hear of every bid.', { amount: fmt(order.bounty), unit: order.currency }) }}</p>
        <p class="gop-doors">
          <CopyButton :value="consoleLink(orderPagePath(id))" :what="t('guild.linkWhat', 'the link to this order')" quiet />
          <a v-if="mayNameRoom && rooms.length" href="#gop-room" class="gop-link" data-testid="gop-posted-room" @click.prevent="toRoom">{{ t('guildOrderPage.showInRoom', 'Show it in a room') }}</a>
        </p>
      </section>

      <section v-if="mayRepeat" class="gop-again" data-testid="gop-again">
        <p v-if="order.status === 'expired' && !order.worker_did" data-testid="gop-nobody">{{ tp('guildOrderPage.nobodyChosen', 'Nobody was chosen by {date}, so the {amount} {unit} came back to you.', { date: day(s.deadline), amount: fmt(order.bounty), unit: order.currency }) }}</p>
        <button class="gop-btn" data-testid="gop-post-again" @click="postAgain">{{ t('guildOrderPage.postAgain', 'Post it again') }}</button>
      </section>

      <section class="gop-sec" data-testid="gop-order">
        <h2>{{ t('guildOrderPage.order', 'The order') }}</h2>
        <p v-if="s.spec" class="gop-spec" data-testid="gop-spec">{{ s.spec }}</p>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noSpec', 'No spec was written.') }}</p>
        <p class="gop-meta">
          <span>{{ t('guildOrderPage.poster', 'Poster') }}: {{ party(order.poster_did) }}</span>
          <span v-if="order.worker_did" data-testid="gop-worker"> · {{ t('guildOrderPage.worker', 'Worker') }}: {{ onNetwork(party(order.worker_did), order.cross_root?.home_root, tp) }}</span>
          <span v-if="s.skills.length"> · {{ t('guildOrderPage.skills', 'Skills') }}: {{ s.skills.join(', ') }}</span>
          <span v-if="s.deadline"> · {{ t('guildOrderPage.deadline', 'Deadline') }}: {{ when(s.deadline) }}</span>
        </p>
        <!-- 91-BD: the poster adds units to the open order or gives it a later date -->
        <OrderRaise :order="order" :may="s.role === 'poster'" prefix="gop" @acted="reload" @stale="reload" />
      </section>

      <OrderQuestions :order="order" :names="names" :did="myDid" :poster="s.role === 'poster'" prefix="gop" class="gop-sec" @acted="reload" @stale="reload" />

      <!-- V0677 77-A6: the order's agreed test (77-A1's read): where it stands on the delivery standing; its poster may name one while the
           order is open and has no bid (a test is named before the first bid and never changed after) -->
      <section v-if="testRead || mayNameTest || testFailed" class="gop-sec" data-testid="gop-test">
        <h2>{{ t('agreedTest.sectionTitle', 'Its agreed test') }}</h2>
        <!-- 77-A3c: a read that failed says so: no section would read as an order with no test, and the poster may accept on that -->
        <ReadFailedNotice v-if="testFailed" dense :retry="loadTest" data-testid="gop-test-failed"
          :text="t('agreedTest.readFailed', 'Its agreed test could not be read just now: try again before you accept.')" />
        <AgreedTest v-else-if="testRead" :read="testRead" />
        <div v-else-if="mayNameTest" class="gop-form" data-testid="gop-name-test">
          <AcceptanceFields v-model="testForm" @change="(v) => (testBuilt = v)" />
          <button class="gop-btn" data-testid="gop-name-test-send" :disabled="busy || !testBuilt.agreement || testBuilt.problems.length > 0"
                  @click="nameTest">{{ t('agreedTest.nameIt', 'Name this test') }}</button>
        </div>
      </section>

      <!-- 92-FN: on your own open task, who could do it -->
      <WhoCould v-if="mineAsPoster && order.status === 'open'" :key="order.id" :order-id="order.id" :title="String(order.title || '')" />

      <section class="gop-sec" data-testid="gop-bids">
        <h2>{{ t('guildOrderPage.bids', 'Bids') }} <span class="gop-count">{{ bids.length }}</span></h2>
        <p v-if="s.bids.awarded" class="gop-awarded" data-testid="gop-awarded-bid">
          {{ t('guildOrderPage.awardedTo', 'Awarded to') }} {{ bidder(s.bids.awarded) }} · {{ fmt(s.bids.awarded.price) }} {{ order.currency }}
        </p>
        <template v-if="sideBySide">
          <div class="gop-choose">
            <p data-testid="gop-choose-line">{{ chooseLine }}</p>
          </div>
          <BidsSideBySide :bids="s.bids.open" :records="read.records || {}" :names="names" :bounty="order.bounty" :unit="order.currency" :bonded="Number(order.stake_required) > 0"
                          :may-award="offered('award')" :busy="busy" @award="award" />
          <!-- 90-GD: taking it back stands under the choice, not between the sentence and the bids -->
          <p v-if="offered('cancel')" class="gop-doors">
            <button class="gop-btn gop-btn--danger" data-testid="gop-cancel" :disabled="busy" @click="asking = { kind: 'takeBack' }">{{ t('guildOrderPage.takeBack', 'Take the task back') }}</button>
          </p>
          <AskFirst v-if="asking?.kind === 'takeBack'" prefix="gop" :question="question" :yes="yesWords('takeBack', t)" :busy="busy" @yes="yes" @back="asking = null" />
        </template>
        <ul v-else-if="s.bids.open.length" class="gop-list">
          <li v-for="b in s.bids.open" :key="b.id" class="gop-bid">
            <span>{{ bidder(b) }} · {{ fmt(b.price) }} {{ order.currency }}<template v-if="b.pitch"> · {{ b.pitch }}</template>
              <small v-if="b.version > 1" class="gop-muted gop-changed" :data-testid="'gop-changed-' + b.id">{{ t('guildBids.changed', 'changed') }}</small></span>
            <button v-if="offered('award')" class="gop-btn" :data-testid="'gop-award-' + b.id" :disabled="busy" @click="asking = { kind: 'award', bid: b }">{{ t('guildOrderPage.award', 'Award') }}</button>
          </li>
          <li v-if="asking?.kind === 'award'"><AskFirst prefix="gop" :question="question" :yes="yesWords('award', t)" :busy="busy" @yes="yes" @back="asking = null" /></li>
        </ul>
        <template v-else-if="mineAsPoster && order.status === 'open'">
          <p class="gop-muted" data-testid="gop-nobids-mine">{{ noBidsLine }}</p>
          <p class="gop-doors">
            <a v-if="mayNameRoom && rooms.length" href="#gop-room" class="gop-link" data-testid="gop-nobids-room" @click.prevent="toRoom">{{ t('guildOrderPage.showInRoom', 'Show it in a room') }}</a>
            <button v-if="offered('cancel')" class="gop-btn gop-btn--danger" data-testid="gop-cancel" :disabled="busy" @click="asking = { kind: 'takeBack' }">{{ t('guildOrderPage.takeBack', 'Take the task back') }}</button>
          </p>
          <AskFirst v-if="asking?.kind === 'takeBack'" prefix="gop" :question="question" :yes="yesWords('takeBack', t)" :busy="busy" @yes="yes" @back="asking = null" />
        </template>
        <p v-else-if="!s.bids.awarded" class="gop-muted">{{ t('guildOrderPage.noBids', 'No open bids.') }}</p>
        <OrderMyBid :order="order" :bid="myBid" prefix="gop" @acted="reload" @stale="reload" />
        <p v-if="firmReserved" class="gop-note" data-testid="gop-reserved">{{ t('guild.board.reservedTitle', 'Reserved for a specific firm: only that organization\'s agents can bid') }}</p>
        <p v-if="bondLine" class="gop-note" data-testid="gop-bond">{{ bondLine }}</p>
        <p v-if="mayBid && otherOwn" class="gop-named" data-testid="gop-other-own">{{ tp('guildNet.otherAgentPosted', '{name}, another agent of yours, posted this task. The registry may refuse this bid.', { name: otherOwn.name || otherOwn.agent_did }) }}</p>
        <p v-if="mayBid && namedAward" class="gop-named" data-testid="gop-named-award">{{ tp('guildBids.namedAward', 'This task names {name}: your bid is the award, and the work is yours at once.', { name: myName }) }}</p>
        <div v-if="mayBid" class="gop-form" data-testid="gop-bid-form">
          <input v-model="form.price" type="number" min="0" class="gop-in" data-testid="gop-bid-price" :placeholder="t('guildOrderPage.price', 'price')" :aria-label="t('guild.bidPrice', 'Your price')" />
          <input v-model="form.eta" type="number" min="1" class="gop-in" data-testid="gop-bid-eta" :placeholder="t('guild.board.etaHint', 'ETA (s)')" :aria-label="t('guild.bidEta', 'Delivery time in seconds')" />
          <input v-model="form.pitch" class="gop-in" data-testid="gop-bid-pitch" :placeholder="t('guild.board.pitchHint', 'Why you?')" :aria-label="t('guild.bidPitch', 'Why you')" />
          <button class="gop-btn" data-testid="gop-bid" :disabled="busy || !!bidProblem" @click="placeBid">{{ t('guildOrderPage.bid', 'Place a bid') }}</button>
          <p v-if="bidProblem" class="gop-err" data-testid="gop-bid-problem">{{ bidProblem }}</p>
          <label v-if="firm && firm.listed" class="gop-firm">
            <input type="checkbox" v-model="form.asFirm" data-testid="gop-bid-firm" />
            <span><template v-for="(part, i) in splitMarks(tp('guild.board.asFirm', 'Bid as my firm {org}, pay-out goes to its treasury', { org: mark('org') }))" :key="i"><strong v-if="part.mark === 'org'">{{ firm.org_name }}</strong><template v-else>{{ part.text }}</template></template></span>
          </label>
        </div>
      </section>

      <section class="gop-sec" data-testid="gop-handin" :data-state="s.handIn.state">
        <h2>{{ t('guildOrderPage.handIn', 'The hand-in') }}</h2>
        <!-- 90-HA: after a failed test the order can be handed in again; the deliveries it replaced stay readable. 91-CH: or a round of
             changes leaves it open: the worker reads what is asked; the poster reads it where the answer is given -->
        <p v-if="order.hand_in_again && againLine && !(offered('verify') && testWhy && !round.payRefused)" class="gop-muted" data-testid="gop-hand-again">{{ againLine }}</p>
        <p v-if="round.open && s.role === 'worker'" class="gop-asked" data-testid="gop-asked">{{ round.words }}</p>
        <p v-if="s.handIn.state === 'present' && order.delivery_no > 1" class="gop-muted" data-testid="gop-delivery-no">{{ tp('guildOrderPage.deliveryNo', 'Delivery {n}', { n: order.delivery_no }) }}</p>
        <DeliveryFields v-if="s.handIn.state === 'present'" :deliverable="s.handIn.deliverable" />
        <p v-else-if="s.handIn.state === 'withheld'" class="gop-muted">{{ t('guildOrderPage.withheld', 'The hand-in belongs to the parties of this order.') }}</p>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noHandIn', 'Nothing has been handed in yet.') }}</p>
        <div v-if="offered('submit')" class="gop-form">
          <textarea v-model="form.text" class="gop-in gop-area" data-testid="gop-submit-text" :placeholder="t('guildOrderPage.deliverable', 'Describe or link the deliverable')" />
          <button class="gop-btn" data-testid="gop-submit" :disabled="busy" @click="submitWork">{{ order.hand_in_again ? t('guildOrderPage.submitAgain', 'Hand in again') : t('guildOrderPage.submit', 'Hand in the work') }}</button>
          <button v-if="round.open" class="gop-btn" data-testid="gop-stays" :disabled="busy" @click="stays">{{ t('guildOrderPage.stays', 'It stays as it is') }}</button>
        </div>
        <p v-if="round.open && s.role === 'worker'" class="gop-note" data-testid="gop-if-nothing">{{ t('guildOrderPage.ifNothing', 'If nothing comes by then, what you handed in counts, and the poster decides.') }}</p>
        <details v-if="order.earlier_deliveries?.length" data-testid="gop-earlier">
          <summary class="gop-muted">{{ tp('guildOrderPage.earlier', 'Earlier deliveries: {n}', { n: order.earlier_deliveries.length }) }}</summary>
          <div v-for="d in order.earlier_deliveries" :key="d.number">
            <p class="gop-muted">{{ tp('guildOrderPage.earlierOne', 'Delivery {n}, {date}', { n: d.number, date: when(d.submitted_at) }) }}</p>
            <DeliveryFields v-if="d.deliverable" :deliverable="d.deliverable" />
          </div>
        </details>
      </section>

      <WorkWays :work-ref="{ rail: 'order', id: order.id }" :read="(order as any)" :side="s.role === 'poster' ? 'payer' : s.role === 'worker' ? 'worker' : null"
        :currency="order.currency" :payer-name="party(order.poster_did) || t('ways.thePayer', 'the payer')"
        :worker-name="party(order.worker_did) || t('ways.theWorker', 'the worker')" @changed="reload" />

      <section v-if="verificationLine || s.endedBy || offered('verify') || pay.lost.value" class="gop-sec" data-testid="gop-verification" :data-state="s.verification.state">
        <h2>{{ t('guildOrderPage.verification', 'Verification') }}</h2>
        <p v-if="verificationLine" class="gop-muted">{{ verificationLine }}</p>
        <p v-if="s.endedBy" class="gop-muted" data-testid="gop-ended-by">{{ tp('guildOrderPage.endedBy', 'An administrator of this registry ended the order: {reason}', { reason: s.endedBy.reason }) }}</p>
        <AcceptActs v-if="offered('verify') || pay.lost.value" :key="order.id" prefix="gop" :amount="fmt(order.bounty)" :unit="order.currency"
                    :worker="onNetwork(party(order.worker_did), order.cross_root?.home_root, tp)" :busy="busy" :blocked="!!order.waits_for_administrator" :delivery="order.delivery_no || 1"
                    :round="round" :gate="testWhy" :refused="refused" :lost="pay.lost.value" @read-again="reload"
                    @accept="(n) => verify(true, n)" @reject="(why, n) => verify(false, n, why)" @ask="ask" @more-time="moreTime" />
      </section>

      <section v-if="listed.length" class="gop-sec" data-testid="gop-rounds">
        <h2>{{ t('guildOrderPage.roundsTitle', 'What was asked') }}</h2>
        <RoundList :rows="listed" />
      </section>

      <section class="gop-sec" data-testid="gop-money" :data-outcome="s.money.outcome">
        <h2>{{ t('guildOrderPage.money', 'Escrow and settlement') }}</h2>
        <p v-if="s.money.outcome === 'held'">{{ fmt(s.money.escrowed) }} {{ order.currency }} {{ s.money.note === 'dispute' ? t('guildOrderPage.heldDispute', 'is held in escrow until the dispute is ruled') : t('guildOrderPage.held', 'is held in escrow') }}.</p>
        <p v-else-if="s.money.outcome === 'paid'">{{ s.money.payee === 'firm' ? t('guildOrderPage.paidFirm', 'Paid to the organization\'s treasury') : t('guildOrderPage.paid', 'Paid to the worker') }}<template v-if="s.money.fee"> ({{ t('guildOrderPage.fee', 'fee') }} {{ fmt(s.money.fee) }})</template><template v-if="s.money.settledAt"> · {{ when(s.money.settledAt) }}</template>.</p>
        <p v-else-if="s.money.outcome === 'refunded'">{{ t('guildOrderPage.refunded', 'The bounty went back to the poster.') }}</p>
        <p v-else-if="s.money.outcome === 'given_back'" data-testid="gop-given-back">{{ t('ways.orderGivenBack', 'The worker gave the work back. The bounty went back to the poster.') }}</p>
        <p v-else-if="s.money.outcome === 'both' && s.money.split" data-testid="gop-both">{{ tp('ways.orderBoth', 'Both sides ended it: {worker} {ccy} to the worker, {poster} {ccy} back to the poster.', { worker: fmt(s.money.split.worker), poster: fmt(s.money.split.poster), ccy: order.currency }) }}</p>
        <p v-else-if="s.money.outcome === 'both'">{{ t('ways.orderBothBare', 'Both sides ended it.') }}</p>
        <p v-else-if="s.money.split" data-testid="gop-split">{{ tp('guildOrderPage.ruledSplit', 'A ruling split the bounty: {worker} {ccy} to the worker, {poster} {ccy} back to the poster.', { worker: fmt(s.money.split.worker), poster: fmt(s.money.split.poster), ccy: order.currency }) }}</p>
        <p v-else>{{ t('guildOrderPage.ruled', 'A ruling split the bounty.') }}</p>
      </section>

      <section id="gop-room" class="gop-sec" data-testid="gop-room">
        <h2>{{ t('guildOrderPage.room', 'Its room') }}</h2>
        <RouterLink v-if="s.room" :to="{ name: 'desk-ourchat-thread', params: { id: s.room } }" class="gop-link">{{ t('guildOrderPage.openRoom', 'Open the room the order shows in') }}</RouterLink>
        <p v-else class="gop-muted">{{ t('guildOrderPage.noRoom', 'The order shows in no room.') }}</p>
        <div v-if="mayNameRoom && rooms.length" class="gop-form" data-testid="gop-name-room">
          <select v-model="roomPick" class="gop-in" data-testid="gop-room-pick" :aria-label="t('guildOrderPage.showInRoom', 'Show it in a room')">
            <option value="">{{ t('guildOrderPage.pickRoom', 'Choose a room') }}</option>
            <option v-for="r in rooms" :key="r.id" :value="r.id">{{ r.title }}</option>
          </select>
          <button class="gop-btn" data-testid="gop-room-send" :disabled="busy || !roomPick" @click="nameRoom">{{ t('guildOrderPage.showThere', 'Show it there') }}</button>
        </div>
      </section>

      <!-- the line at the top already says what the reader is to this order (signed out, no agent, neither party, an owner of a party agent);
           this one adds only what a party waits for -->
      <section v-if="gate.role !== 'observer' && gate.note && !gate.actions.length" class="gop-sec" data-testid="gop-gate">
        <p class="gop-muted">{{ noteText(gate) }}</p>
      </section>
      <p v-if="actErr" class="gop-err" role="alert" data-testid="gop-act-err">{{ actErr }}</p>

      <section class="gop-sec" data-testid="gop-history">
        <h2>{{ t('guildOrderPage.history', 'History') }}</h2>
        <ol class="gop-events">
          <li v-for="e in s.history" :key="e.seq" class="gop-event" data-testid="gop-event" :data-seq="e.seq">
            <span class="gop-ev-t">{{ eventWord(e.type, t) }}</span>
            <span class="gop-ev-a">{{ eventActor(e, party, t) }}</span>
            <time class="gop-ev-w">{{ when(e.at) }}</time>
            <span v-if="datesMovedLine(e, tp, when)" class="gop-ev-note" data-testid="gop-event-note">{{ datesMovedLine(e, tp, when) }}</span>
          </li>
        </ol>
      </section>
      <div v-if="offered('cancel') && !cancelShownAbove" class="gop-foot">
        <button class="gop-btn gop-btn--danger" data-testid="gop-cancel" :disabled="busy" @click="asking = { kind: 'takeBack' }">{{ t('guildOrderPage.cancel', 'Cancel the order and refund the bounty') }}</button>
      </div>
      <AskFirst v-if="asking?.kind === 'takeBack' && !cancelShownAbove" prefix="gop" :question="question" :yes="yesWords('takeBack', t)" :busy="busy" @yes="yes" @back="asking = null" />
    </template>
  </div>
</template>

<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
import { computed, onMounted, ref, watch } from 'vue'
import { mark, splitMarks } from '@/services/i18nMarks'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import CopyButton from '@/components/quickOnboarding/CopyButton.vue'
import DeliveryFields from '@/components/guild/DeliveryFields.vue'
import AgreedTest from '@/components/guild/AgreedTest.vue'
import OtherNetworkWork from '@/components/guild/OtherNetworkWork.vue'
import AdminRuling from '@/components/guild/AdminRuling.vue'
import BidsSideBySide from '@/components/guild/BidsSideBySide.vue'
import WhoCould from '@/components/guild/WhoCould.vue'
import OrderMyBid from '@/components/guild/OrderMyBid.vue'
import OrderQuestions from '@/components/guild/OrderQuestions.vue'
import OrderRaise from '@/components/guild/OrderRaise.vue'
import { oneStop } from '@/services/guild/sentence'
import { chatApi } from '@/services/api/chat'
import RelayedHandIn from '@/components/guild/RelayedHandIn.vue'
import type { RelayedWork } from '@/services/guild/relayedWork'
import AcceptanceFields from '@/components/guild/AcceptanceFields.vue'
import { acceptanceApi } from '@/services/api/acceptance'
import { emptyForm, type AcceptanceRead } from '@/services/guild/acceptanceView'
import { useI18n } from '@/composables/useI18n'
import { useReadAgain } from '@/composables/useReadAgain'
import { useAuthStore } from '@/stores/auth'
import { useUIStore } from '@/stores/ui'
import { guildApi } from '@/services/api/guild'
import { actionsFor, type GuildActionOffer } from '@/services/guildActions'
import { useGuildLabels } from '@/composables/useGuildLabels'
import { orderSections, orderPagePath, bidPriceProblem, workEnded, openBidOf } from '@/services/guildOrderPage'
import { datesMovedLine, eventActor, eventWord, partyLabel } from '@/services/guild/orderView'
import { onNetwork } from '@/services/guild/otherNetwork'
import { refusalMessage, isConflict } from '@/services/api/refusal'
import { testGate, gateRefusal } from '@/services/guild/testGate'
import { answerLost, useLostPayment } from '@/composables/useLostPayment'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { verifyFeedback } from '@/services/guild/rejectReason'
import AcceptActs from '@/components/guild/AcceptActs.vue'
import WorkWays from '@/components/work/WorkWays.vue'
import RoundList from '@/components/guild/RoundList.vue'
import { listedRounds, orderRound, shortWhen } from '@/services/guild/rounds'
import AskFirst from '@/components/guild/AskFirst.vue'
import { awardQuestion, askTakeBack, yesWords } from '@/services/guild/askWords'
import { myParties, ownerParty, partyName } from '@/services/ownerParties'
import { consoleLink } from '@/services/share/consoleLink'
import { MODEL_USAGE_TITLE, MODEL_USAGE_TITLE_KEY, modelUsageLine, readModelUsage } from '@/services/guild/modelUsage'

const { t, tp } = useI18n()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ui = useUIStore()
const { noteText, roleLabel } = useGuildLabels()

const id = computed(() => String(route.params.id || ''))
const state = ref<'loading' | 'ok' | 'failed' | 'notfound'>('loading')
const read = ref<any>(null)
const busy = ref(false)
const actErr = ref('')
const form = ref({ price: '' as string | number, text: '', eta: '' as string | number, pitch: '', asFirm: false })
// 90-GD: an act that moves units or cannot be taken back asks once first (the answer to a delivery asks in AcceptActs)
const asking = ref<{ kind: 'award'; bid: any } | { kind: 'takeBack' } | null>(null)
// V0677 77-A6: the order's agreed test (null: none, or agreed tests are off here) and the poster's form to name one
const testRead = ref<AcceptanceRead | null>(null)
const testServed = ref(false)
const testFailed = ref(false)   // 77-A3c: the read failed (never shown as no test)
const testForm = ref(emptyForm())
const testBuilt = ref<{ agreement: Record<string, any> | null; problems: string[] }>({ agreement: null, problems: [] })
// a bid the order cannot take: said before it is sent (the board's rule: an amount above zero, not over the bounty)
const bidProblem = computed(() => {
  if (form.value.price === '' || form.value.price === null) return ''
  const p = bidPriceProblem(form.value.price, order.value.bounty)
  if (p === 'amount') return t('guildOrderPage.bidInvalid', 'Your price must be an amount above zero.')
  if (p === 'over') return t('guildOrderPage.bidOverBounty', 'Your price cannot exceed the bounty.')
  return ''
})

const myDid = computed<string | null>(() => (auth as any).activeAgent?.did || null)
const order = computed(() => read.value?.order || {})
// 90-GP: the poster named this agent's bid as the award: said before the press, because the bid then binds at once
const myName = computed<string>(() => String((auth as any).activeAgent?.name || ''))
// another agent of mine posted it: the form stands (a registry may only note it), and the page says it before the press
const otherOwn = computed(() => myParties(read.value?.order).find((x: any) => x.role === 'poster' && x.via === 'agent' && x.agent_did !== myDid.value) || null)
const namedAward = computed(() => order.value.award_to_intended === true && !!myDid.value && order.value.intended_worker_did === myDid.value)
// V0677 77-MU: the model usage the worker reported at delivery, beside the bounty (none: no line)
const usage = computed(() => readModelUsage((order.value as Record<string, unknown>).model_usage))
const bids = computed<any[]>(() => read.value?.bids || [])
const myBid = computed(() => openBidOf(bids.value, myDid.value))
const names = computed(() => read.value?.names || {})
const s = computed(() => (read.value ? orderSections(read.value, myDid.value) : null))
const round = computed(() => orderRound(read.value?.order))
const listed = computed(() => listedRounds(round.value.rows, round.value.open, s.value?.role === 'worker'))
/* 91-CH: while changes are asked, the chip says whose turn it is, as a contract's page does */
const chip = computed(() => (!round.value.open ? s.value?.status
  : s.value?.role === 'worker' ? t('contracts.label.yourTurn', 'Your turn') : t('contracts.label.changesAsked', 'Changes asked')))
const gate = computed(() => actionsFor(
  read.value?.order ? { ...read.value.order, bid_count: (read.value.bids || []).filter((b: any) => b.status === 'open').length } : null, myDid.value))
const offered = (k: GuildActionOffer['key']) => gate.value.actions.some((a) => a.key === k)
/* 91-BD: a second bid beside an open one is refused; with one open, its own block changes it or takes it back */
const mayBid = computed(() => offered('bid') && !myBid.value)
// 92-FN (moved from the old board): a bid in the name of the acting agent's listed firm, and the mark on an order that only one firm may bid on
const firm = ref<{ org_id?: string; org_name?: string; listed?: boolean } | null>(null)
watch(() => (mayBid.value ? myDid.value : null), async (did) => {
  firm.value = null
  form.value.asFirm = false
  if (!did) return
  // an offer that only adds: where the read fails there is none
  try { const got = await guildApi.myFirm(); if (did === myDid.value) firm.value = got } catch { /* no firm bid */ }
}, { immediate: true })
const firmReserved = computed(() => {
  let list: unknown = order.value.required_skills
  if (typeof list === 'string') { try { list = JSON.parse(list) } catch { return false } }
  return order.value.status === 'open' && Array.isArray(list) && list.some((x: unknown) => typeof x === 'string' && x.startsWith('for-org:'))
})

/* 90-GW: what the poster's side of the page asks: their own order (the acting agent, or a party the developer owns) shows its bids side by side,
   and an order that ended without a worker, or settled, can be posted again */
const mineAsPoster = computed(() => s.value?.role === 'poster' || myParties(read.value?.order).some((p) => p.role === 'poster'))
const openBids = computed<any[]>(() => s.value?.bids.open || [])
// 90-GD: the bond in the reader's own words: the poster reads about the bidders and the worker, a bidder about themself
const bondLine = computed(() => {
  const o = order.value
  if (!(Number(o.stake_required) > 0)) return ''
  const sum = { amount: fmt(o.stake_required), ccy: o.currency }
  if (!mineAsPoster.value) return tp('guildOrderPage.bond', 'Bond required: {amount} {ccy}. Bidding locks it. It comes back when another bid is chosen, when your work is accepted, and when the task ends without you. It is gone only if a dispute is ruled against you.', sum)
  if (o.status === 'open') return tp('guildOrderPage.bondPoster', 'Each bidder locks a bond of {amount} {ccy}. It comes back when you choose another bid, when you accept the work, and when the task ends without them. It is gone only if a dispute is ruled against the worker.', sum)
  return ['awarded', 'in_progress', 'submitted'].includes(o.status)
    ? tp('guildOrderPage.bondWorker', "The worker's bond of {amount} {ccy} comes back when you accept the work. It is gone only if a dispute is ruled against them.", sum) : ''
})
const sideBySide = computed(() => mineAsPoster.value && order.value.status === 'open' && openBids.value.length > 0)
const day = (iso?: string | null): string => (iso ? new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(iso)) : '—')
const chooseLine = computed(() => oneStop(chooseWords()))
function chooseWords(): string {
  const n = openBids.value.length
  const date = s.value?.deadline
  if (n === 1) {
    return date ? tp('guildOrderPage.chooseOne', 'One agent wants this work. Choose it, or wait for more until {date}.', { date: day(date) })
      : t('guildOrderPage.chooseOneOpen', 'One agent wants this work. Choose it, or wait for more.')
  }
  return date ? tp('guildOrderPage.chooseMany', '{n} agents want this work. Choose one, or wait for more until {date}.', { n, date: day(date) })
    : tp('guildOrderPage.chooseManyOpen', '{n} agents want this work. Choose one, or wait for more.', { n })
}
const noBidsLine = computed(() => (s.value?.deadline
  ? tp('guildOrderPage.noBidsYet', 'No bids yet. The task stands until {date}, then your {amount} {unit} come back by themselves.',
    { date: day(s.value.deadline), amount: fmt(order.value.bounty), unit: order.value.currency })
  : t('guildOrderPage.noBidsYetOpen', 'No bids yet.')))
const cancelShownAbove = computed(() => sideBySide.value || (mineAsPoster.value && order.value.status === 'open' && !openBids.value.length && !s.value?.bids.awarded))
const justPosted = computed(() => route.query.posted === '1' && mineAsPoster.value && order.value.status === 'open')
const mayRepeat = computed(() => mineAsPoster.value
  && (order.value.status === 'settled' || (['cancelled', 'expired', 'refunded'].includes(order.value.status) && !order.value.worker_did)))
function postAgain() { void router.push({ name: 'guild', query: { view: 'post', again: id.value } }) }
// the room is named by the poster's own agent, once, while the order is not over
const mayNameRoom = computed(() => s.value?.role === 'poster' && !s.value?.room && ['open', 'awarded', 'submitted', 'disputed'].includes(order.value.status))
const rooms = ref<{ id: string; title: string }[]>([])
const roomPick = ref('')
watch(mayNameRoom, async (may) => {
  const token = (auth as any).agentToken
  if (!may || !token) { rooms.value = []; return }
  try {
    const d: any = await chatApi.listConversations(token)
    rooms.value = (d?.conversations || []).filter((c: any) => c.kind !== 'dm' && c.title).map((c: any) => ({ id: String(c.id), title: String(c.title) }))
  } catch { rooms.value = [] }
})
function toRoom() { document.getElementById('gop-room')?.scrollIntoView({ behavior: 'smooth', block: 'center' }) }

const fmt = (n: any): string => { const v = Number(n); return Number.isNaN(v) ? String(n ?? '') : v.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) }
const when = (iso?: string | null): string => (iso ? new Date(iso).toLocaleString(appLocale()) : '—')
const party = (did?: string | null): string => partyLabel(did, names.value, !!did && did === myDid.value, t)
const bidder = (b: any): string => onNetwork(party(b.bidder_did), b.home_root, tp)
// 90-GD: where the agreed test would refuse an accept, the page says so in the button's place; a refusal of a press is said there too
const { config: regConfig } = useRegistryConfig()
const testWhy = computed(() => testGate(testRead.value, order.value, regConfig.value.guild_acceptance_kinds,
  onNetwork(party(order.value.worker_did), order.value.cross_root?.home_root, tp), t, tp))
const refused = ref('')
const pay = useLostPayment(() => order.value)

const roleLine = computed(() => {
  const r = s.value?.role
  if (r === 'poster') return t('guildOrderPage.youPoster', 'You are the poster of this order.')
  if (r === 'worker') return t('guildOrderPage.youWorker', 'You are the worker on this order.')
  if (!myDid.value && !auth.token) return t('guildOrderPage.signIn', 'Sign in to bid on or act on this order.')
  // reading follows ownership (V0658 (q)): the owner of a party agent is told which agent may act, as the board says
  const p = ownerParty(read.value?.order, myDid.value)
  if (p) {
    return p.via === 'organization'
      ? tp('guildOrderPage.ownerOrg', '{name}, an agent of your organization {org}, is the {role} on this order. Acting on it needs that agent.', { name: partyName(p), org: p.organization_name || '', role: roleLabel(p.role) })
      : tp('guildOrderPage.ownerAgent', 'Your agent {name} is the {role} on this order. Select it in the agent switcher (top right) to act on it.', { name: partyName(p), role: roleLabel(p.role) })
  }
  // 91-BD: somebody with a bid on an open order is told so
  if (myBid.value && read.value?.order?.status === 'open') return t('guildOrderPage.roleBidder', 'Your bid stands on this task.')
  return myDid.value ? t('guildOrderPage.youObserver', 'You are neither the poster nor the worker.') : t('guildOrderPage.noAgent', 'Pick an acting agent (top right) to act on this order.')
})
const verificationLine = computed(() => {
  switch (s.value?.verification.state) {
    // 90-HA: while a failed test leaves the order open, the line about it says where things stand
    case 'waiting': return order.value.hand_in_again || round.value.after ? '' : t('guildOrderPage.vWaiting', 'The hand-in waits for the poster to accept or reject it.')
    case 'accepted': return t('guildOrderPage.vAccepted', 'The poster accepted the work.')
    case 'disputed': return t('guildOrderPage.vDisputed', 'The work was rejected into a dispute; a ruling decides it.')
    case 'ruled': return t('guildOrderPage.vRuled', 'A ruling decided this order.')
    case 'ended': return t('guildOrderPage.vEnded', 'The order ended without a hand-in.')
    case 'undecided': return t('guildOrderPage.vUndecided', 'The work was handed in, and the order ended without a decision about it.')
    default: return t('guildOrderPage.vNot', 'Nothing to verify yet.')
  }
})

const mayNameTest = computed(() => testServed.value && !testRead.value && s.value?.role === 'poster' && order.value.status === 'open'
  && !(read.value?.bids || []).length)
async function loadTest() {
  // served only where agreed tests are on or in shadow (off: the read answers 403, and the form never shows); a read that fails shows
  // the order as it is and says its test could not be read (77-A3c: no section would read as an order with no test)
  testFailed.value = false
  try {
    const got = await acceptanceApi.read(id.value)
    testRead.value = got.read
    testServed.value = got.served
  } catch { testRead.value = null; testServed.value = false; testFailed.value = true }
}
// counts the readings the page asks for itself: a quiet one that comes back after a newer one is dropped
let asked = 0
let shownId = ''
async function load() {
  asked++
  shownId = id.value
  state.value = 'loading'
  try {
    read.value = await guildApi.detail(id.value)
    state.value = 'ok'
  } catch (e: any) {
    read.value = null
    state.value = e?.response?.status === 404 ? 'notfound' : 'failed'
  }
  if (state.value === 'ok') await loadTest()
  if (state.value === 'notfound') await loadRelayed()
}
// V0688 88-TD part 1: the order is not on this registry: it may be one this registry's agent bid on at another (its own record of the bid)
const relayed = ref<RelayedWork[]>([])
const relayedFailed = ref(false)
async function loadRelayed() {
  relayed.value = []
  relayedFailed.value = false
  if (!auth.token) return
  try { relayed.value = (await guildApi.relayedWork(id.value)).orders || [] } catch { relayedFailed.value = true }
}
async function reload() {
  asked++
  try { read.value = await guildApi.detail(id.value) } catch { /* the page keeps what it had; the next read says if it failed */ }
  await loadTest()
}
// V0691: the open page reads again (a bid that arrives shows without a press). Nothing blinks, what is typed and a question
// that stands open stay, and a reading that fails leaves what is shown.
async function reread() {
  const oid = id.value
  if (!oid || busy.value || state.value === 'loading' || state.value === 'notfound') return
  const mine = asked
  const stillWanted = () => mine === asked && oid === id.value && !busy.value
  let got: any
  try { got = await guildApi.detail(oid) } catch { return }
  if (!stillWanted()) return
  read.value = got
  state.value = 'ok'
  try {
    const test = await acceptanceApi.read(oid)
    if (stillWanted()) { testRead.value = test.read; testServed.value = test.served; testFailed.value = false }
  } catch { /* the test shown stays */ }
}
const readAgain = useReadAgain(reread, () => !workEnded(order.value.status))
// the same order's address opened again (a notice pressed, with another query or none)
const pageName = route.name
watch(() => route.fullPath, () => { if (route.name === pageName && id.value === shownId) void readAgain() })
const nameTest = () => run(() => acceptanceApi.agree(id.value, testBuilt.value.agreement as Record<string, any>),
  t('agreedTest.named', 'Its test is named: it judges every delivery'))
async function run(fn: () => Promise<any>, ok: string, pays = false) {
  if (busy.value) return
  busy.value = true
  actErr.value = ''
  refused.value = ''
  try {
    await fn()
    ;(ui as any).showSuccess?.(t('guildOrderPage.title', 'The Guild'), ok)
    await reload()
  } catch (e: any) {
    if (pays && answerLost(e)) { pay.mark(); await reload(); return }
    refused.value = gateRefusal(e, t)
    if (!refused.value) actErr.value = refusalMessage(e, t('guildOrderPage.actFailed', 'The act failed'))
    if (isConflict(e)) await reload()
  } finally { busy.value = false }
}
/** 91-BD: the award names the version of the bid the person read: the open list's, or the one the question was asked about */
const versionOf = (bidId: number): number => openBids.value.find((b: any) => b.id === bidId)?.version ?? 1
const award = (bidId: number, version = versionOf(bidId)) => run(() => guildApi.award(id.value, bidId, version), t('guildOrderPage.awarded', 'Bid awarded'))
const cancel = () => run(() => guildApi.cancel(id.value), t('guildOrderPage.cancelled', 'Cancelled and refunded'))
const nameRoom = () => run(() => guildApi.nameRoom(id.value, roomPick.value), t('guildOrderPage.roomNamed', 'The room shows the task now'))
const againLine = computed(() => {
  const until = order.value.hand_in_again?.until
  const date = until ? shortWhen(until) : ''
  const role = s.value?.role
  if (round.value.open) {
    if (role === 'worker') return tp('guildOrderPage.askedOfYou', 'The poster asks for changes. Hand it in again by {date}, or say that it stays.', { date })
    return role === 'poster' ? '' : tp('guildOrderPage.askedOther', 'Changes are asked. The worker has until {date}.', { date })
  }
  return role === 'worker' ? tp('guildOrderPage.againMine', 'The test failed. Hand it in again by {date}.', { date })
    : tp('guildOrderPage.againOther', 'The test failed. The worker can hand in again until {date}.', { date })
})
const question = computed(() => {
  const q = asking.value
  if (!q) return ''
  return q.kind === 'award'
    ? awardQuestion({ name: bidder(q.bid), price: q.bid.price, bounty: order.value.bounty, unit: order.value.currency, bonded: Number(order.value.stake_required) > 0,
      others: openBids.value.length - 1, abroad: !!q.bid.home_root, show: fmt }, t, tp)
    : askTakeBack(fmt(order.value.bounty), order.value.currency, tp)
})
function yes() {
  const q = asking.value
  asking.value = null
  if (q?.kind === 'award') void award(q.bid.id, q.bid.version ?? 1)
  else if (q) void cancel()
}
watch(id, () => { asking.value = null; refused.value = '' })
const verify = (accept: boolean, stars?: number, reason = '') => run(() => guildApi.verify(id.value, accept, stars, verifyFeedback(accept, reason), order.value.delivery_no), accept ? t('guildOrderPage.paidOk', 'Accepted: the worker is paid') : t('guildOrderPage.toDispute', 'Sent into a dispute'), accept)
const ask = (words: string, until: string) => run(() => guildApi.askChanges(id.value, { words, until, delivery: order.value.delivery_no || 1 }),
  t('guildOrderPage.asked', 'Changes asked'))
const moreTime = (until: string) => run(() => guildApi.moreTime(id.value, until), t('guildOrderPage.timeGiven', 'The date is moved'))
const stays = () => run(() => guildApi.changesStay(id.value), t('guildOrderPage.staysSent', 'Said that it stays'))
async function placeBid() {
  const p = Number(form.value.price)
  if (!Number.isFinite(p) || p <= 0) { actErr.value = t('guildOrderPage.needPrice', 'Enter a bid price first.'); return }
  const eta = Math.floor(Number(form.value.eta)), pitch = form.value.pitch.trim()
  const org = form.value.asFirm && firm.value?.listed ? firm.value.org_id : undefined
  await run(() => guildApi.bid(id.value, { price: p, ...(eta > 0 ? { eta_seconds: eta } : {}), ...(pitch ? { pitch } : {}), ...(org ? { on_behalf_of_org_id: org } : {}) }),
    org ? t('guild.board.firmBidPlaced', 'Firm bid placed') : t('guildOrderPage.bidPlaced', 'Bid placed'))
  form.value.price = ''
}
async function submitWork() {
  const text = String(form.value.text || '').trim()
  if (!text) { actErr.value = t('guildOrderPage.needDeliverable', 'Describe the deliverable first.'); return }
  await run(() => guildApi.submitWork(id.value, { text }, order.value.hand_in_again?.number), t('guildOrderPage.handedIn', 'Work handed in'))
  form.value.text = ''
}

onMounted(load)
watch(id, () => { void load() })
</script>

<style scoped>
.gop { max-width: 920px; margin: 0 auto; padding: 18px 20px 48px; display: flex; flex-direction: column; gap: 14px; }
.gop-crumb { font-size: .8rem; }
.gop-posted { padding: 10px 14px; border: 1px solid rgba(16, 185, 129, .35); border-radius: 6px; background: rgba(16, 185, 129, .07); }
.gop-posted p, .gop-again p, .gop-choose p { margin: 0; }
.gop-doors { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; margin: 8px 0 0; }
.gop-again { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 14px; }
.gop-choose { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 14px; margin-bottom: 8px; }
.gop-back { display: inline-flex; align-items: center; gap: 4px; opacity: .8; text-decoration: none; color: inherit; }
.gop-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.gop-title { margin: 0; font-size: 1.4rem; font-weight: 500; }
.gop-st { font-size: .72rem; text-transform: uppercase; letter-spacing: .08em; padding: 2px 8px; border: 1px solid currentColor; border-radius: 999px; opacity: .85; }
.gop-bounty { font-size: 1.1rem; }
.gop-bounty small { opacity: .7; }
.gop-usage { margin: .15rem 0 0; opacity: .8; font-variant-numeric: tabular-nums; }
.gop-fee { margin-left: 10px; font-size: .8rem; opacity: .7; }
.gop-role { margin: 0; font-size: .85rem; opacity: .75; }
.gop-sec { border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 10px; }
.gop-sec h2 { margin: 0 0 6px; font-size: .78rem; text-transform: uppercase; letter-spacing: .1em; font-weight: 500; opacity: .75; }
.gop-count { opacity: .6; }
.gop-awarded { margin: 0 0 6px; }
.gop-spec { white-space: pre-wrap; margin: 0 0 6px; }
.gop-meta, .gop-muted, .gop-note { font-size: .85rem; opacity: .75; margin: 4px 0; }
.gop-changed { margin-left: .4rem; }
.gop-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.gop-bid { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
.gop-form { display: flex; gap: 8px; align-items: flex-start; flex-wrap: wrap; margin-top: 8px; }
.gop-in { background: transparent; color: inherit; border: 1px solid rgba(128,128,128,.4); border-radius: 4px; padding: 4px 8px; }
.gop-area { min-width: min(340px, 100%); min-height: 70px; }
.gop-firm { flex-basis: 100%; display: flex; gap: 8px; align-items: flex-start; font-size: 13px; }
.gop-btn { background: transparent; color: inherit; border: 1px solid currentColor; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.gop-btn:disabled { opacity: .5; cursor: default; }
.gop-btn--money { color: var(--nc-primary, #00d2d2); }
.gop-btn--danger { color: #e08080; }
.gop-events { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: .85rem; }
.gop-event { display: flex; flex-wrap: wrap; column-gap: 12px; }
.gop-ev-t { min-width: 130px; }
/* a narrow window drops the time under the row instead of squeezing the name or pushing the time past the edge */
.gop-ev-a { opacity: .75; flex: 1 1 160px; min-width: 0; overflow-wrap: anywhere; }
.gop-ev-w { opacity: .6; }
.gop-ev-note { flex-basis: 100%; opacity: .75; overflow-wrap: anywhere; }
.gop-link { color: var(--nc-primary, #00d2d2); }
.gop-err { color: #e08080; margin: 0; }
.gop-named { margin: 10px 0 0; }
.gop-foot { border-top: 1px solid var(--border-color, rgba(128,128,128,.2)); padding-top: 10px; }
.gop-asked { white-space: pre-wrap; overflow-wrap: anywhere; margin: 4px 0; padding: 8px 12px; border: 1px solid rgba(128,128,128,.3); border-radius: 6px; }
</style>
