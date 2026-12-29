<template>
  <div class="ptn-page" data-testid="admin-partners">
    <header class="ptn-hero">
      <div class="ptn-eyebrow"><Icon name="mdi:source-branch" :size="14" /> {{ t('adminPartners.eyebrow', 'WATCHTOWER · PARTNER ROOTS') }}</div>
      <h1 class="ptn-h1">{{ t('adminPartners.title', 'Partner roots') }}</h1>
      <p class="ptn-sub">
        {{ t('adminPartners.subtitle', 'A treaty lets the frames of another network swap with this frame. Each treaty is active, draining or severed, and only a signed act moves it: a withdrawal here, or a revocation on either network\'s list. A draining treaty starts no new swap either way and lets swaps already started settle; it is severed once no open dead letter names the partner, or at its sunset.') }}
      </p>
    </header>

    <div v-if="msg" class="ptn-msg" :class="msg.ok ? 'ptn-msg--ok' : 'ptn-msg--err'" :data-ok="msg.ok ? '1' : '0'" data-testid="ptn-msg">
      <Icon :name="msg.ok ? 'mdi:check-circle' : 'mdi:alert'" :size="14" /> {{ msg.text }}
    </div>

    <ReadFailedNotice v-if="read === 'failed'" :retry="load" />
    <p v-else-if="read === 'loading'" class="ptn-empty">{{ t('adminPartners.loading', 'Reading…') }}</p>
    <template v-else>
      <p v-if="status?.root_unreadable" class="ptn-warn" data-testid="ptn-root-unreadable">
        {{ t('adminPartners.rootUnreadable', 'This frame cannot verify its network\'s root, so it cannot read the partner certificates:') }} {{ status.root_unreadable }}
      </p>
      <p v-if="!treaties.length" class="ptn-empty" data-testid="ptn-none">
        {{ t('adminPartners.none', 'This frame holds no treaty with a partner root.') }}
      </p>
      <section v-for="tr in treaties" :key="tr.trust_domain" class="ptn-card" :data-state="tr.treaty || 'none'" data-testid="ptn-treaty">
        <div class="ptn-card-head">
          <span class="ptn-root" data-testid="ptn-root">{{ tr.trust_domain }}</span>
          <span class="ptn-pill" :class="`ptn-pill--${tr.treaty || 'none'}`" data-testid="ptn-state">{{ stateLabel(tr.treaty) }}</span>
        </div>
        <div class="ptn-rows">
          <div class="ptn-row"><label>{{ t('adminPartners.since', 'Since') }}</label><span data-testid="ptn-since">{{ when(sinceOf(tr)) }}</span></div>
          <div v-if="tr.treaty === 'draining'" class="ptn-row">
            <label>{{ t('adminPartners.drainWhy', 'Draining because') }}</label>
            <span data-testid="ptn-drain-why">{{ reasonLabel(tr.drain_reason) }}<template v-if="tr.drain_note"> · {{ tr.drain_note }}</template></span>
          </div>
          <div v-if="tr.treaty === 'draining'" class="ptn-row">
            <label>{{ t('adminPartners.sunset', 'Severed at the latest') }}</label><span data-testid="ptn-sunset">{{ when(tr.sunset_at) }}</span>
          </div>
          <div v-if="tr.treaty === 'severed'" class="ptn-row">
            <label>{{ t('adminPartners.severWhy', 'Severed because') }}</label><span data-testid="ptn-sever-why">{{ tr.sever_reason || '—' }}</span>
          </div>
          <div v-if="tr.treaty === 'severed' && spireLeft(tr).length" class="ptn-row ptn-row--warn" data-testid="ptn-spire-left">
            <label>{{ t('adminPartners.spireLeft', 'Trust not yet removed') }}</label>
            <span>{{ spireLeft(tr).join(', ') }} {{ t('adminPartners.spireLeftHint', '(the next licence cycle tries again)') }}</span>
          </div>
          <div class="ptn-row">
            <label>{{ t('adminPartners.deadLetters', 'Open dead letters') }}</label>
            <span data-testid="ptn-dead-letters">{{ tr.open_dead_letter_count === null ? t('adminPartners.unread', 'could not be read') : tr.open_dead_letter_count }}</span>
          </div>
        </div>
        <!-- V0686 86-AG: the switch of each act this treaty can carry, the audit grants still live, and what a withdrawal would do to them -->
        <div v-if="tr.acts && tr.acts.length" class="ptn-acts" data-testid="ptn-acts">
          <div class="ptn-acts-h">{{ t('adminPartners.actsTitle', 'Acts under this treaty') }}</div>
          <template v-for="a in tr.acts" :key="a.act">
            <div class="ptn-row" :data-act="a.act" data-testid="ptn-act">
              <label>{{ actLabel(a) }}</label>
              <span class="ptn-mode" :class="`ptn-mode--${a.mode}`" data-testid="ptn-act-mode">{{ modeLabel(a.mode) }}</span>
            </div>
            <p v-if="a.act === 'a2a'" class="ptn-hint" :data-mode="a.mode" data-testid="ptn-a2a-sentence">{{ a2aSentence(a.mode) }}</p>
            <!-- V0687 87-TG: what the switch of Guild work means, and the work under way in both directions -->
            <template v-if="a.act === 'guild' && tr.guild_work">
              <p class="ptn-hint" :data-mode="a.mode" data-testid="ptn-guild-sentence">{{ guildSentence(a.mode) }}</p>
              <div class="ptn-row"><label>{{ t('adminPartners.guildHere', 'Orders here, worker there, not paid yet') }}</label><span data-testid="ptn-guild-here">{{ tr.guild_work.here ?? t('adminPartners.unread', 'could not be read') }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.guildThere', 'Orders there, worker here, not paid yet') }}</label><span data-testid="ptn-guild-there">{{ tr.guild_work.there ?? t('adminPartners.unread', 'could not be read') }}</span></div>
            </template>
            <!-- V0688 87-TC: the same for contracts -->
            <template v-if="a.act === 'contracts' && tr.contract_work">
              <p class="ptn-hint" :data-mode="a.mode" data-testid="ptn-contracts-sentence">{{ contractsSentence(a.mode) }}</p>
              <div class="ptn-row"><label>{{ t('adminPartners.contractsHere', 'Contracts here, provider there, not over yet') }}</label><span data-testid="ptn-contracts-here">{{ tr.contract_work.here ?? t('adminPartners.unread', 'could not be read') }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.contractsThere', 'Rooms kept here for contracts there (one for each milestone)') }}</label><span data-testid="ptn-contracts-there">{{ tr.contract_work.there ?? t('adminPartners.unread', 'could not be read') }}</span></div>
            </template>
          </template>
          <div class="ptn-row" data-testid="ptn-live-grants-row">
            <label>{{ t('adminPartners.liveGrants', 'Live audit grants to this network\'s frames') }}</label>
            <span data-testid="ptn-live-grants">{{ tr.live_audit_grants === null || tr.live_audit_grants === undefined ? t('adminPartners.unread', 'could not be read') : tr.live_audit_grants }}</span>
          </div>
          <p v-if="tr.treaty !== 'severed'" class="ptn-hint" data-testid="ptn-drain-effect">{{ drainEffect(tr) }}</p>
          <p v-if="tr.guild_work && (tr.guild_work.here !== 0 || (tr.treaty !== 'severed' && tr.guild_work.there !== 0))" class="ptn-hint" data-testid="ptn-guild-end">{{ t('adminPartners.guildEnd', 'When the treaty ends, the bounty of work that was not handed in goes back to its poster. Work that was handed in and not paid keeps its bounty in escrow until an administrator of the order\'s registry ends the order, under Ruler\'s queue on the Disputes page.') }}</p>
          <p v-if="tr.contract_work && (tr.contract_work.here !== 0 || (tr.treaty !== 'severed' && tr.contract_work.there !== 0))" class="ptn-hint" data-testid="ptn-contracts-end">{{ t('adminPartners.contractsEnd', 'When the treaty ends, the milestones of a contract that were not handed in go back to its client by themselves. Work that was handed in and not paid keeps its units in escrow until an administrator of the contract\'s registry ends it, under Ruler\'s queue on the Disputes page.') }}</p>
        </div>
        <table v-if="plainFrames(tr).length" class="ptn-table">
          <thead>
            <tr>
              <th>{{ t('adminPartners.colFrame', 'Frame') }}</th>
              <th>{{ t('adminPartners.colCap', 'FX cap per window') }}</th>
              <th>{{ t('adminPartners.colUsed', 'Taken in the last window') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in plainFrames(tr)" :key="f.trust_domain" data-testid="ptn-frame">
              <td>{{ f.trust_domain }}</td>
              <td>{{ f.fx_cap ?? t('adminPartners.notNamed', 'not named') }}</td>
              <td>{{ f.fx_used ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
        <!-- V0686 86-TP: each partner frame in both directions, what is reserved, and how the treaty stands on both sides -->
        <section v-for="f in richFrames(tr)" :key="f.trust_domain" class="ptn-fp" :data-frame="f.trust_domain" data-testid="ptn-frame">
          <div class="ptn-fp-head">
            <span class="ptn-fp-name" data-testid="ptn-fp-name">{{ f.trust_domain }}</span>
            <span class="ptn-sides">
              <span class="ptn-side" data-testid="ptn-ours">{{ t('adminPartners.sideOurs', 'Our side') }}: <b>{{ ourSide(tr) }}</b></span>
              <span class="ptn-side" :data-state="theirState(f) || 'unsaid'" data-testid="ptn-theirs">{{ t('adminPartners.sideTheirs', 'Their side') }}: <b>{{ theirLabel(f) }}</b></span>
            </span>
          </div>
          <p v-if="theirWhy(f)" class="ptn-hint" data-testid="ptn-theirs-why">{{ theirWhy(f) }}</p>
          <p v-if="windsDown(tr, f)" class="ptn-hint" data-testid="ptn-wind-down-rule">{{ t('adminPartners.windDownRule', 'While a treaty winds down, only what was promised before is paid, up to the amount that was reserved.') }}</p>
          <div class="ptn-dirs">
            <div class="ptn-dir" data-testid="ptn-dir-in">
              <div class="ptn-dir-h">{{ t('adminPartners.dirIn', 'What this frame takes from our reserve') }}</div>
              <p v-if="!f.inbound" class="ptn-warn" data-testid="ptn-in-missing">{{ t('adminPartners.dirMissing', 'This registry sent no numbers for this direction (an older version sends none).') }}</p>
              <template v-else>
                <p v-if="f.inbound.error" class="ptn-warn" data-testid="ptn-in-error">{{ t('adminPartners.inError', 'Our own ledger could not be read for this frame:') }} {{ f.inbound.error }}</p>
                <p v-if="!f.inbound.currency" class="ptn-hint" data-testid="ptn-in-unit">{{ t('adminPartners.unitNotNamed', 'Unit not named: the unit of this ledger is not known here, so the amounts carry none.') }}</p>
                <p v-if="f.inbound.window_hours" class="ptn-hint" data-testid="ptn-in-window">{{ tp('adminPartners.window', 'Moved amounts cover the last {n} hours.', { n: f.inbound.window_hours }) }}</p>
                <dl class="ptn-nums">
                  <div v-for="r in inRows(f)" :key="r.key" class="ptn-num" :data-row="r.key" :data-read="r.read ? '1' : '0'">
                    <dt>{{ r.label }}</dt><dd data-testid="ptn-num-value">{{ r.value }}</dd>
                  </div>
                </dl>
                <p class="ptn-hint" data-testid="ptn-in-parts">{{ t('adminPartners.inParts', 'How much of the cap this frame\'s work and payments may use is set by its own settings, which this registry does not see.') }}</p>
              </template>
            </div>
            <div class="ptn-dir" data-testid="ptn-dir-out">
              <div class="ptn-dir-h">{{ t('adminPartners.dirOut', 'What we take from this frame\'s reserve') }}</div>
              <p v-if="!f.outbound" class="ptn-warn" data-testid="ptn-out-missing">{{ t('adminPartners.dirMissing', 'This registry sent no numbers for this direction (an older version sends none).') }}</p>
              <template v-else>
                <p v-if="!f.outbound.numbers" class="ptn-warn" data-testid="ptn-out-never">{{ t('adminPartners.neverSaid', 'Nothing has been read from the partner\'s ledger yet. A partner registry of an older version sends no numbers.') }}</p>
                <p v-else class="ptn-hint" data-testid="ptn-out-said">{{ tp('adminPartners.said', 'Read from the partner\'s ledger at {when}. These numbers are a copy.', { when: when(f.outbound.said_at) }) }}</p>
                <p v-if="f.outbound.error" class="ptn-warn" data-testid="ptn-out-error">{{ tp('adminPartners.tryFailed', 'The last try, at {when}, failed: {error}', { when: when(f.outbound.tried_at), error: f.outbound.error }) }}</p>
                <p v-if="f.outbound.numbers && !f.outbound.numbers.currency" class="ptn-hint" data-testid="ptn-out-unit">{{ t('adminPartners.unitNotNamed', 'Unit not named: the unit of this ledger is not known here, so the amounts carry none.') }}</p>
                <p v-if="f.outbound.numbers?.window_hours" class="ptn-hint" data-testid="ptn-out-window">{{ tp('adminPartners.window', 'Moved amounts cover the last {n} hours.', { n: f.outbound.numbers.window_hours }) }}</p>
                <dl class="ptn-nums">
                  <div v-for="r in outRows(f)" :key="r.key" class="ptn-num" :data-row="r.key" :data-read="r.read ? '1' : '0'">
                    <dt>{{ r.label }}</dt>
                    <dd data-testid="ptn-num-value">{{ r.value }}<span v-for="(s, i) in r.sub" :key="i" class="ptn-num-sub" data-testid="ptn-num-sub">{{ s }}</span></dd>
                  </div>
                </dl>
              </template>
            </div>
          </div>
          <div class="ptn-res" data-testid="ptn-res-out">
            <div class="ptn-dir-h">{{ t('adminPartners.outOpenTitle', 'Reservations we hold on this frame\'s reserve') }}</div>
            <p v-if="!f.outbound || f.outbound.reservations === null || f.outbound.reservations === undefined" class="ptn-warn" data-testid="ptn-res-out-unread">{{ t('adminPartners.openUnread', 'The open ones could not be read.') }}</p>
            <p v-else-if="!f.outbound.reservations.length" class="ptn-hint" data-testid="ptn-res-out-none">{{ t('adminPartners.noneOpen', 'None open.') }}</p>
            <article v-for="r in f.outbound?.reservations ?? []" :key="r.id" class="ptn-rsv" :data-state="r.state" data-testid="ptn-rsv">
              <div class="ptn-row"><label>{{ t('adminPartners.rsvAct', 'Act') }}</label><span data-testid="ptn-rsv-act">{{ actName(r.act) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvPayee', 'Payee') }}</label><span data-testid="ptn-rsv-payee">{{ r.payee_did || '—' }}</span></div>
              <div v-if="r.act === 'contracts' && r.reference" class="ptn-row"><label>{{ t('adminPartners.rsvMilestone', 'Contract milestone') }}</label><span data-testid="ptn-rsv-milestone">{{ r.reference }}</span></div>
              <div v-if="r.act === 'guild' && r.reference" class="ptn-row"><label>{{ t('adminPartners.rsvOrder', 'Guild order') }}</label><a class="ptn-link" :href="'#' + orderPagePath(r.reference)" data-testid="ptn-rsv-ref">{{ r.reference }}</a></div>
              <div v-else class="ptn-row"><label>{{ t('adminPartners.rsvPayment', 'Payment') }}</label><span data-testid="ptn-rsv-ref">{{ r.reference || '—' }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvAmount', 'Amount') }}</label><span data-testid="ptn-rsv-amount">{{ amountText(parseDec(r.amount), r.currency) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvReserved', 'Reserved there') }}</label><span data-testid="ptn-rsv-reserved">{{ amountText(parseDec(r.reserved_amount), r.reserved_currency) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvState', 'State') }}</label><span data-testid="ptn-rsv-state">{{ rsvState(r.state) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvSince', 'Since') }}</label><span data-testid="ptn-rsv-since">{{ when(r.since) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvUntil', 'Until') }}</label><span data-testid="ptn-rsv-until">{{ when(r.ends_at) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvWaits', 'Waits for') }}</label><span data-testid="ptn-rsv-waits">{{ r.waits || '—' }}</span></div>
              <p v-if="r.swap_id" class="ptn-warn" data-testid="ptn-rsv-swap">{{ tp('adminPartners.rsvSwap', 'A payout ran and its outcome is not known yet. Do not try it again by hand: the Parked routes list on the Cross-Frame FX Desk shows it under {id}.', { id: r.swap_id }) }}</p>
            </article>
            <div class="ptn-dir-h">{{ t('adminPartners.inOpenTitle', 'Reservations this frame holds on our reserve') }}</div>
            <p v-if="!f.inbound || f.inbound.open === null || f.inbound.open === undefined" class="ptn-warn" data-testid="ptn-res-in-unread">{{ t('adminPartners.openUnread', 'The open ones could not be read.') }}</p>
            <p v-else-if="!f.inbound.open.length" class="ptn-hint" data-testid="ptn-res-in-none">{{ t('adminPartners.noneOpen', 'None open.') }}</p>
            <article v-for="o in f.inbound?.open ?? []" :key="o.id" class="ptn-rsv" data-testid="ptn-rsv-in">
              <div class="ptn-row"><label>{{ t('adminPartners.rsvAct', 'Act') }}</label><span data-testid="ptn-rsvin-act">{{ actName(o.act) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvPayee', 'Payee') }}</label><span data-testid="ptn-rsvin-payee">{{ o.payee_did || '—' }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvAmount', 'Amount') }}</label><span data-testid="ptn-rsvin-amount">{{ amountText(parseDec(o.amount), f.inbound?.currency) }}</span></div>
              <div class="ptn-row"><label>{{ t('adminPartners.rsvSince', 'Since') }}</label><span data-testid="ptn-rsvin-since">{{ when(o.since) }}</span></div>
            </article>
            <p class="ptn-hint" data-testid="ptn-rsv-no-end">{{ t('adminPartners.rsvNoEnd', 'A reservation cannot be ended by hand yet: it ends when its payment settles, is released or expires.') }}</p>
            <p v-if="holdsContractWork(f)" class="ptn-hint" data-testid="ptn-rsv-contract-end">{{ t('adminPartners.rsvContractEnd', 'The room kept for a milestone ends when it is paid, or when its units go back to the client.') }}</p>
            <p v-if="holdsGuildWork(f)" class="ptn-hint" data-testid="ptn-rsv-guild-end">{{ t('adminPartners.rsvGuildEnd', 'The reservation of a Guild order ends with the order: when its worker is paid, or when its bounty goes back.') }}</p>
          </div>
        </section>
        <div v-if="canChange && tr.treaty !== 'severed'" class="ptn-actions">
          <input v-model="reasons[tr.trust_domain]" class="ptn-input" maxlength="240" :placeholder="t('adminPartners.reason', 'Reason (kept with the treaty)')" data-testid="ptn-reason" />
          <button v-if="tr.treaty === 'active'" class="ptn-btn" :disabled="busy" data-testid="ptn-withdraw" @click="ask(tr.trust_domain, false)">
            {{ t('adminPartners.withdraw', 'Withdraw (drain)') }}
          </button>
          <button class="ptn-btn ptn-btn--danger" :disabled="busy" data-testid="ptn-emergency" @click="ask(tr.trust_domain, true)">
            {{ t('adminPartners.emergency', 'Emergency sever') }}
          </button>
        </div>
      </section>
      <p v-if="status?.fx_peers_error" class="ptn-hint" data-testid="ptn-fx-error">{{ t('adminPartners.fxUnread', 'The FX caps could not be read:') }} {{ status.fx_peers_error }}</p>
    </template>

    <ConfirmActionModal
      :show="pending !== null"
      :title="pending?.emergency ? t('adminPartners.emergencyTitle', 'Sever this treaty now?') : t('adminPartners.withdrawTitle', 'Withdraw from this treaty?')"
      :message="pending?.emergency
        ? t('adminPartners.emergencyMessage', 'The treaty is severed at once: the partner\'s frames are refused, their trust is removed and swaps still parked stay in the Parked routes list on the Cross-Frame FX Desk.')
        : t('adminPartners.withdrawMessage', 'The treaty drains: no new swap starts either way, swaps already started settle, and it is severed once nothing is parked or at its sunset.')"
      tone="danger"
      :confirm-text="pending?.emergency ? t('adminPartners.emergencyConfirm', 'Sever now') : t('adminPartners.withdrawConfirm', 'Withdraw')"
      :busy="busy"
      @close="pending = null"
      @confirm="confirm"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { hasAdminFlag } from '@/composables/usePermissions'
import { appLocale } from '@/services/appLocale'
import { refusalWords } from '@/services/api/regulatoryAdmin'
import { partnerTreatyApi, type ActMode, type PartnersStatus, type Treaty, type TreatyAct, type TreatyFrame, type TreatyState } from '@/services/api/partnerTreaty'
import { formatDec, parseDec, percentOf, subDec, type Dec } from '@/services/partnerAmounts'
import { orderPagePath } from '@/services/guildOrderPage'
import { useAuthStore } from '@/stores/auth'

/**
 * V0685 85-B3: this frame's treaties with partner roots (GET /admin/federation/partners) and the withdrawal (POST
 * /admin/federation/partners/withdraw: a drain, or with `emergency` a sever at once). A read that failed says so and is
 * never drawn as "no treaty"; every refusal is shown as the API words it.
 */
const { t, tp } = useI18n()
const auth = useAuthStore()
const canChange = computed(() => hasAdminFlag(auth.user, 'federation'))

const read = ref<'loading' | 'ok' | 'failed'>('loading')
const status = ref<PartnersStatus | null>(null)
const busy = ref(false)
const msg = ref<{ ok: boolean; text: string } | null>(null)
const pending = ref<{ trustDomain: string; emergency: boolean } | null>(null)
const reasons = reactive<Record<string, string>>({})

const treaties = computed<Treaty[]>(() => status.value?.opt_ins ?? [])

function when(iso: string | null | undefined): string {
  if (!iso) return '—'
  try { return new Date(iso).toLocaleString(appLocale()) } catch { return String(iso) }
}

function sinceOf(tr: Treaty): string | null {
  if (tr.treaty === 'draining') return tr.drain_started_at
  if (tr.treaty === 'severed') return tr.severed_at || tr.withdrawn_at
  return tr.opted_in_at
}

function stateLabel(s: TreatyState | null): string {
  if (s === 'active') return t('adminPartners.active', 'active')
  if (s === 'draining') return t('adminPartners.draining', 'draining')
  if (s === 'severed') return t('adminPartners.severed', 'severed')
  return '—'
}

function reasonLabel(r: string | null): string {
  if (r === 'withdrawn') return t('adminPartners.whyWithdrawn', 'this frame withdrew')
  if (r === 'emergency') return t('adminPartners.whyEmergency', 'this frame withdrew in an emergency')
  if (r === 'root_revoked') return t('adminPartners.whyRootRevoked', 'this network revoked its partner certificate')
  if (r === 'partner_revoked') return t('adminPartners.whyPartnerRevoked', 'the partner revoked its certificate for this network')
  return r || '—'
}

const spireLeft = (tr: Treaty): string[] => tr.sever_report?.spire_left ?? []

function actLabel(a: TreatyAct): string {
  if (a.act === 'guild') return t('adminPartners.actGuild', 'Guild work')
  if (a.act === 'contracts') return t('adminPartners.actContracts', 'Contracts')
  if (a.act === 'a2a') return t('adminPartners.actA2a', 'A2A payments')
  if (a.act === 'audit_grants') return t('adminPartners.actAuditGrants', 'Audit grants')
  if (a.act === 'send') return t('adminPartners.actSend', 'Plain sends')   // 90-HS: shown in the numbers, no switch of its own
  return a.label || a.act
}

function modeLabel(m: string): string {
  if (m === 'on') return t('adminPartners.modeOn', 'on')
  if (m === 'closing') return t('adminPartners.modeClosing', 'closing')
  return t('adminPartners.modeOff', 'off')
}

/** What a withdrawal (a drain) does to the audit grants this registry holds toward the treaty's frames, in words: nothing is revoked by a drain,
 *  the live ones read on while the switch is on or closing, a sever revokes them and tells the audited side. */
function drainEffect(tr: Treaty): string {
  const mode = tr.acts?.find(a => a.act === 'audit_grants')?.mode ?? 'off'
  const n = tr.live_audit_grants
  if (mode === 'off') {
    return t('adminPartners.drainOff', 'The audit switch is off here: no audit grant opens for this network, a live one is paused (nothing is revoked) and its reads are refused. A sever revokes the live grants.')
  }
  if (n === null || n === undefined) return t('adminPartners.drainUnread', 'The live audit grants could not be counted, so a sever is not brought forward for them.')
  if (n === 0) return t('adminPartners.drainNone', 'A withdrawal now: no new audit grant opens. No live grant is held.')
  return tp('adminPartners.drainLive', 'A withdrawal now: no new audit grant opens, and the live grants ({n}) read on until they end. The sever, at the sunset or at once in an emergency, revokes them and tells the audited side.', { n })
}

// ---- V0686 86-TP: each partner frame in both directions -------------------------------------------------------------------------------
// Amounts are decimal strings; they are read, added and scaled exactly (services/partnerAmounts.ts) and shown in the reader's number
// format. A number that could not be read is "not read", never 0; a unit that is not named is said once per direction.

interface NumRow { key: string; label: string; value: string; read: boolean; sub?: string[] }

/** a frame whose answer carries neither direction (an answer without them) keeps the plain cap-and-use table */
const carriesDirections = (f: TreatyFrame): boolean => f.inbound !== undefined || f.outbound !== undefined
const plainFrames = (tr: Treaty): TreatyFrame[] => (tr.frames ?? []).filter((f) => !carriesDirections(f))
const richFrames = (tr: Treaty): TreatyFrame[] => (tr.frames ?? []).filter(carriesDirections)

function amountText(d: Dec, unit?: string | null): string {
  const s = formatDec(d, appLocale())
  if (s === null) return t('adminPartners.notRead', 'not read')
  return unit ? `${s} ${unit}` : s
}

function numRow(key: string, label: string, d: Dec, unit?: string | null, sub?: string[]): NumRow {
  return { key, label, value: amountText(d, unit), read: d !== null, sub }
}

/** what that frame takes out of OUR reserve: our own ledger's numbers; the parts for work and payments are the partner's own settings, not shown */
function inRows(f: TreatyFrame): NumRow[] {
  const b = f.inbound
  if (!b) return []
  const u = b.currency ?? null
  const moved = parseDec(b.moved)
  const work = parseDec(b.work_moved)
  return [
    numRow('cap', t('adminPartners.rowCap', 'Cap per window'), parseDec(b.cap), u),
    numRow('workMoved', t('adminPartners.rowWorkMoved', 'Moved as promised work'), work, u),
    numRow('plainMoved', t('adminPartners.rowPlainMoved', 'Moved as plain payments'), subDec(moved, work), u),
    numRow('reserved', t('adminPartners.rowReserved', 'Reserved'), parseDec(b.reserved), u),
    numRow('room', t('adminPartners.rowRoom', 'Room left'), parseDec(b.room), u),
  ]
}

/** what WE take out of that frame's reserve: the partner ledger's last answer (a copy), with our own two shares worked out as amounts */
function outRows(f: TreatyFrame): NumRow[] {
  const o = f.outbound
  if (!o) return []
  const n = o.numbers
  const u = n?.currency ?? null
  const cap = parseDec(n?.cap)
  const workPart = percentOf(cap, parseDec(o.shares?.work_pct))
  const a2aPart = percentOf(workPart, parseDec(o.shares?.a2a_pct))
  const moved = parseDec(n?.moved)
  const work = parseDec(n?.work_moved)
  const byAct = Object.entries(n?.reserved_by_act ?? {}).map(([act, v]) =>
    tp('adminPartners.reservedByAct', '{act}: {n} open, {amount}', { act: actName(act), n: v?.open ?? 0, amount: amountText(parseDec(v?.amount), u) }))
  return [
    numRow('cap', t('adminPartners.rowCap', 'Cap per window'), cap, u),
    numRow('partWork', t('adminPartners.rowPartWork', 'Part for promised work'), workPart, u),
    numRow('partA2a', t('adminPartners.rowPartA2a', 'Part for agent payments'), a2aPart, u),
    numRow('workMoved', t('adminPartners.rowWorkMoved', 'Moved as promised work'), work, u),
    numRow('plainMoved', t('adminPartners.rowPlainMoved', 'Moved as plain payments'), subDec(moved, work), u),
    numRow('reserved', t('adminPartners.rowReserved', 'Reserved'), parseDec(n?.reserved), u, byAct),
    numRow('room', t('adminPartners.rowRoom', 'Room left'), parseDec(n?.room), u),
  ]
}

function actName(act: string): string {
  return actLabel({ act, label: act, mode: 'off' })
}

const ourSide = (tr: Treaty): string => {
  const s = stateLabel(tr.treaty)
  return tr.treaty === 'draining' && tr.sunset_at ? `${s} · ${tp('adminPartners.endsAt', 'ends {when}', { when: when(tr.sunset_at) })}` : s
}

const theirState = (f: TreatyFrame): string | null => f.outbound?.treaty?.state ?? null

function theirLabel(f: TreatyFrame): string {
  const tr = f.outbound?.treaty
  if (tr?.state === 'active') return t('adminPartners.theirActive', 'active')
  if (tr?.state === 'winding_down') {
    const w = t('adminPartners.theirWinding', 'winding down')
    return tr.until ? `${w} · ${tp('adminPartners.endsAt', 'ends {when}', { when: when(tr.until) })}` : w
  }
  if (tr?.state === 'ended') return t('adminPartners.theirEnded', 'ended')
  return t('adminPartners.theirUnsaid', 'not said yet')
}

/** the other side's own sentence for how its treaty stands: its wording, not translated */
const theirWhy = (f: TreatyFrame): string => f.outbound?.treaty?.why || ''

/** the rule of a wind-down shows when either side's end has started */
const windsDown = (tr: Treaty, f: TreatyFrame): boolean => tr.treaty === 'draining' || theirState(f) === 'winding_down'

function rsvState(s: string): string {
  if (s === 'asked') return t('adminPartners.stateAsked', 'being asked: the room is asked, the payment is not made yet')
  if (s === 'open') return t('adminPartners.stateOpen', 'open')
  return s || '—'
}

/** one sentence on what an agent-payment switch state means for this treaty */
function a2aSentence(m: ActMode | string): string {
  if (m === 'on') return t('adminPartners.a2aOn', 'On: an agent here can authorize a payment to an agent of that network. The room is kept on that network\'s ledger until the payment is settled, released or expires.')
  if (m === 'closing') return t('adminPartners.a2aClosing', 'Closing: payments already authorized still settle; no new one is made.')
  return t('adminPartners.a2aOff', 'Off: no new payment is made, and one already authorized waits; nothing moves.')
}

/** V0687 87-TG: the same for the switch of Guild work, which is on both sides' boards */
function guildSentence(m: ActMode | string): string {
  if (m === 'on') return t('adminPartners.guildOn', 'On: while that network\'s switch is on too, its agents see the open orders here, bid on them and are awarded, and agents here do the same there. From the award on, the worker\'s ledger keeps room for the payment.')
  if (m === 'closing') return t('adminPartners.guildClosing', 'Closing: no new bid and no new award. Work already awarded is handed in and paid.')
  return t('adminPartners.guildOff', 'Off: no new bid and no new award. Work already awarded waits: it is neither handed in nor paid, and an award still ends by its own deadline.')
}

const holdsGuildWork = (f: TreatyFrame): boolean =>
  [...(f.outbound?.reservations ?? []), ...(f.inbound?.open ?? [])].some((r) => r.act === 'guild')

/** V0688 87-TC: the same for the switch of contracts, which is on both sides' registries */
function contractsSentence(m: ActMode | string): string {
  if (m === 'on') return t('adminPartners.contractsOn', 'On: while that network\'s switch is on too, an agent here can offer a contract to an agent there, and that agent can accept it. The accept keeps room on the provider\'s ledger for every milestone at once, and each milestone is paid from its own room.')
  if (m === 'closing') return t('adminPartners.contractsClosing', 'Closing: no new contract is offered or accepted. Work already accepted is handed in and paid.')
  return t('adminPartners.contractsOff', 'Off: no contract is offered to that network or accepted from it, and nothing is asked of it. Work already accepted waits: it is neither handed in nor paid.')
}

const holdsContractWork = (f: TreatyFrame): boolean =>
  [...(f.outbound?.reservations ?? []), ...(f.inbound?.open ?? [])].some((r) => r.act === 'contracts')

async function load() {
  read.value = 'loading'
  try {
    status.value = await partnerTreatyApi.status()
    read.value = 'ok'
  } catch {
    read.value = 'failed'
  }
}

function ask(trustDomain: string, emergency: boolean) {
  msg.value = null
  pending.value = { trustDomain, emergency }
}

async function confirm() {
  const p = pending.value
  if (!p || busy.value) return
  pending.value = null
  busy.value = true
  try {
    const out = await partnerTreatyApi.withdraw(p.trustDomain, (reasons[p.trustDomain] || '').trim(), p.emergency)
    const state = stateLabel((out?.treaty as TreatyState | undefined) ?? null)
    msg.value = { ok: true, text: `${p.trustDomain}: ${state}` + (out?.teg_stop && out.teg_stop.ok === false
      ? ` · ${t('adminPartners.tegNotStopped', 'the ledger was not reached; it stops the partner at its next read')}` : '') }
  } catch (e: any) {
    msg.value = { ok: false, text: refusalWords(e, t('adminPartners.failed', 'That did not work.')) }
  } finally {
    busy.value = false
    await load()
  }
}

onMounted(() => { void load() })
</script>

<style scoped>
.ptn-page { max-width: 1120px; margin: 0 auto; padding: 24px 20px 80px; }
.ptn-hero { margin-bottom: 18px; }
.ptn-eyebrow { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; letter-spacing: 2px; color: var(--brand-primary, #00e5ff); opacity: .85; }
.ptn-h1 { margin: 6px 0 4px; font-size: 26px; font-weight: 300; }
.ptn-sub { margin: 0; max-width: 780px; color: var(--text-secondary, #9ab); font-size: 13.5px; line-height: 1.55; }
.ptn-msg { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 14px; border: 1px solid; }
.ptn-msg--ok { border-color: rgba(0, 220, 130, .4); background: rgba(0, 220, 130, .08); color: #7ce8b8; }
.ptn-msg--err { border-color: rgba(255, 90, 90, .45); background: rgba(255, 90, 90, .08); color: #ff9c9c; }
.ptn-card { border: 1px solid var(--border-color, rgba(120, 160, 200, .18)); border-radius: 12px; background: var(--bg-elevated, rgba(10, 18, 30, .55)); padding: 16px 18px; margin-bottom: 18px; }
.ptn-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.ptn-root { font-size: 15px; word-break: break-all; }
.ptn-link { color: var(--nc-primary, #00d2d2); overflow-wrap: anywhere; }
.ptn-empty, .ptn-hint { font-size: 13px; color: var(--text-secondary, #9ab); margin: 4px 0; }
.ptn-warn { font-size: 13px; color: #f0c95c; margin: 4px 0 12px; }
.ptn-rows { display: grid; gap: 6px; }
.ptn-row { display: flex; gap: 12px; align-items: baseline; font-size: 13px; }
.ptn-row label { flex: 0 0 180px; color: var(--text-secondary, #9ab); font-size: 12px; }
.ptn-row--warn span { color: #f0c95c; }
.ptn-table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 12px; }
.ptn-table th { text-align: left; padding: 6px 8px; color: var(--text-secondary, #9ab); font-size: 11px; letter-spacing: 1px; text-transform: uppercase; border-bottom: 1px solid var(--border-color, rgba(120, 160, 200, .25)); }
.ptn-table td { padding: 8px; border-bottom: 1px solid rgba(120, 160, 200, .08); word-break: break-all; }
.ptn-pill { padding: 2px 9px; border-radius: 999px; font-size: 10.5px; letter-spacing: .8px; text-transform: uppercase; border: 1px solid; white-space: nowrap; }
.ptn-pill--active { border-color: rgba(0, 220, 130, .5); color: #7ce8b8; }
.ptn-pill--draining { border-color: rgba(240, 180, 41, .55); color: #f0c95c; }
.ptn-pill--severed, .ptn-pill--none { border-color: rgba(255, 90, 90, .55); color: #ff8a8a; }
.ptn-actions { margin-top: 14px; display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
.ptn-input { flex: 1 1 260px; background: rgba(0, 0, 0, .25); border: 1px solid var(--border-color, rgba(120, 160, 200, .25)); border-radius: 8px; color: var(--text-primary, #e8f1fa); padding: 8px 10px; font-size: 12.5px; min-width: 0; }
.ptn-btn { border: 1px solid var(--brand-primary, #00e5ff); background: transparent; color: var(--brand-primary, #00e5ff); border-radius: 8px; padding: 7px 14px; font-size: 12.5px; cursor: pointer; }
.ptn-btn:disabled { opacity: .4; cursor: default; }
.ptn-acts { margin-top: 14px; display: grid; gap: 6px; }
.ptn-acts-h { font-size: 11px; letter-spacing: 1px; text-transform: uppercase; color: var(--text-secondary, #9ab); }
.ptn-mode { padding: 1px 8px; border-radius: 999px; font-size: 10.5px; letter-spacing: .8px; text-transform: uppercase; border: 1px solid; white-space: nowrap; }
.ptn-mode--on { border-color: rgba(0, 220, 130, .5); color: #7ce8b8; }
.ptn-mode--closing { border-color: rgba(240, 180, 41, .55); color: #f0c95c; }
.ptn-mode--off { border-color: rgba(150, 165, 185, .45); color: var(--text-secondary, #9ab); }
.ptn-btn--danger { border-color: #ff5a5a; color: #ff7a7a; }
.ptn-row span { min-width: 0; overflow-wrap: anywhere; }
.ptn-fp { margin-top: 16px; padding: 12px 14px; border: 1px solid var(--border-color, rgba(120, 160, 200, .18)); border-radius: 10px; background: rgba(0, 0, 0, .12); min-width: 0; }
.ptn-fp-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px 14px; margin-bottom: 8px; }
.ptn-fp-name { font-size: 14px; min-width: 0; overflow-wrap: anywhere; }
.ptn-sides { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: var(--text-secondary, #9ab); min-width: 0; }
.ptn-side { min-width: 0; overflow-wrap: anywhere; }
.ptn-side b { color: var(--text-primary, #e8f1fa); font-weight: 500; }
.ptn-side[data-state='winding_down'] b { color: #f0c95c; }
.ptn-side[data-state='ended'] b { color: #ff8a8a; }
.ptn-dirs { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; margin-top: 10px; }
.ptn-dir { min-width: 0; }
.ptn-dir-h { font-size: 11px; letter-spacing: 1px; text-transform: uppercase; color: var(--text-secondary, #9ab); margin: 10px 0 6px; overflow-wrap: anywhere; }
.ptn-dir > .ptn-dir-h:first-child { margin-top: 0; }
.ptn-nums { margin: 6px 0 0; display: grid; gap: 4px; }
.ptn-num { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 2px 12px; font-size: 13px; min-width: 0; }
.ptn-num dt { color: var(--text-secondary, #9ab); font-size: 12px; min-width: 0; overflow-wrap: anywhere; }
.ptn-num dd { margin: 0; margin-left: auto; text-align: right; font-variant-numeric: tabular-nums; min-width: 0; overflow-wrap: anywhere; }
.ptn-num[data-read='0'] dd { color: #f0c95c; font-style: italic; }
.ptn-num-sub { display: block; font-size: 11.5px; color: var(--text-secondary, #9ab); }
.ptn-res { margin-top: 12px; }
.ptn-rsv { margin: 6px 0 10px; padding: 8px 10px; border: 1px solid rgba(120, 160, 200, .16); border-radius: 8px; display: grid; gap: 4px; min-width: 0; }
.ptn-rsv[data-state='asked'] { border-style: dashed; }
@media (max-width: 720px) {
  .ptn-table { display: block; overflow-x: auto; }
  .ptn-row { flex-direction: column; gap: 2px; }
  .ptn-row label { flex: none; }
  .ptn-dirs { grid-template-columns: minmax(0, 1fr); }
  .ptn-page { padding-left: 14px; padding-right: 14px; }
}
</style>
