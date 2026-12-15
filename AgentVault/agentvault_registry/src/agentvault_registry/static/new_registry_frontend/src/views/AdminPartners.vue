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
        <table v-if="tr.frames.length" class="ptn-table">
          <thead>
            <tr>
              <th>{{ t('adminPartners.colFrame', 'Frame') }}</th>
              <th>{{ t('adminPartners.colCap', 'FX cap per window') }}</th>
              <th>{{ t('adminPartners.colUsed', 'Taken in the last window') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in tr.frames" :key="f.trust_domain" data-testid="ptn-frame">
              <td>{{ f.trust_domain }}</td>
              <td>{{ f.fx_cap ?? t('adminPartners.notNamed', 'not named') }}</td>
              <td>{{ f.fx_used ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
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
        ? t('adminPartners.emergencyMessage', 'The treaty is severed at once: the partner\'s frames are refused, their trust is removed and swaps still parked are left to the dead-letter desk.')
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
import { partnerTreatyApi, type PartnersStatus, type Treaty, type TreatyState } from '@/services/api/partnerTreaty'
import { useAuthStore } from '@/stores/auth'

/**
 * V0685 85-B3: this frame's treaties with partner roots (GET /admin/federation/partners) and the withdrawal (POST
 * /admin/federation/partners/withdraw: a drain, or with `emergency` a sever at once). A read that failed says so and is
 * never drawn as "no treaty"; every refusal is shown as the API words it.
 */
const { t } = useI18n()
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
.ptn-btn--danger { border-color: #ff5a5a; color: #ff7a7a; }
@media (max-width: 720px) {
  .ptn-table { display: block; overflow-x: auto; }
  .ptn-row { flex-direction: column; gap: 2px; }
  .ptn-row label { flex: none; }
}
</style>
