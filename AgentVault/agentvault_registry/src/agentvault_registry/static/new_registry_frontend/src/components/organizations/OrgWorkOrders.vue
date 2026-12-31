<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
// ─────────────────────────────────────────────────────────────────────────────
// §ORGCLIENT (H3.1) — the firm POSTS work.
//
// The org commissions guild work as the CLIENT: the bounty leaves the ORG
// TREASURY, so posting/awarding/verifying here are dev-driven org-admin doors
// (the poster identity is the keyless treasury — no agent can drive them).
// The §ORGSPEND procurement cap that binds YOU is shown on the form, because a
// refusal you can predict is better than one that surprises.
// 90-GD: a row opens the order's task, delivery, bids and acts (OrgWorkOrderDetail).
// ─────────────────────────────────────────────────────────────────────────────
import { ref, computed, nextTick, onMounted, watch } from 'vue'
import Icon from '@/components/Icon.vue'
import OrgWorkOrderDetail from '@/components/organizations/OrgWorkOrderDetail.vue'
import { useI18n } from '@/composables/useI18n'
import { useUIStore } from '@/stores/ui'
import { organizationService } from '@/services/api/organizationService'
import { commissionerOf, heldPayout, type RemoteBids } from '@/services/organizations/agentDoor'
import { refusalMessage } from '@/services/api/refusal'
import { newIdempotencyKey } from '@/services/api/idempotencyKey'
import { SendKey, failedSendOutcome, unknownOutcomeText } from '@/services/money/sendOutcome'

const { t, tp } = useI18n()
const uiStore = useUIStore()

const props = defineProps<{
  orgId: string
  canManage: boolean
  /** The viewer's own procurement cap ('' = unlimited) — shown on the form. */
  myCap?: string
  /** the organization's agents by DID: the commissioner and the agent a payout is held with are shown by name where the page knows it */
  agentNames?: Record<string, string>
  /** 91-IN: an order a link named (?order=): opened and scrolled to once the list is read; `order-opened` says it was taken */
  openOrder?: string
}>()
const emit = defineEmits<{ (e: 'open-agents'): void; (e: 'order-opened'): void; (e: 'units-moved'): void }>()
const agentLabel = (did: string): string => (props.agentNames && props.agentNames[did]) || '…' + did.slice(-8)

const loading = ref(true)
const orders = ref<any[]>([])
const listErr = ref('')

// Post form
const showForm = ref(false)
const fTitle = ref(''); const fSpec = ref(''); const fDeadline = ref('')
// a number field hands its model a number once digits are typed, a string while it is empty: read it as text
const fBounty = ref<string | number>('')
const bountyText = computed(() => String(fBounty.value).trim())
const posting = ref(false); const postErr = ref('')

// the row that is open, and the agents an administrator's read names for a worker of another registry
const openOid = ref('')
const remoteBids = ref<RemoteBids | null>(null)

function take(r: any) { orders.value = r?.orders || []; remoteBids.value = r?.remote_bids || null }
async function load() {
  loading.value = true; listErr.value = ''
  try { take(await organizationService.listOrgWorkOrders(props.orgId)) }
  catch (e: any) { listErr.value = refusalMessage(e, 'Failed to load work orders') }
  finally { loading.value = false }
}
// 91-IN: after an act in an open row the page reads its figures again: an award below the price, an accept or a task taken back moves units
function rowActed() { emit('units-moved'); void reread() }
// after an act in an open row: the list is read again in place, so the row stays open with what was said in it
async function reread() {
  try { take(await organizationService.listOrgWorkOrders(props.orgId)) } catch { /* the rows stay as they were */ }
}
const toggle = (oid: string) => { openOid.value = openOid.value === oid ? '' : oid }

/* 91-IN: the order a link named is opened in its row and scrolled to. The list holds the newest orders, so one that is not in it is
   read again with as many as the registry answers; still not there, the page says so and offers the order's own page. */
const root = ref<HTMLElement | null>(null)
const notListed = ref('')
async function openAsked() {
  const oid = String(props.openOrder || '')
  if (!oid || loading.value || listErr.value) return
  notListed.value = ''
  if (!orders.value.some((o) => o.id === oid)) {
    try { take(await organizationService.listOrgWorkOrders(props.orgId, 200)) } catch { /* said below */ }
    if (props.openOrder !== oid) return
  }
  if (orders.value.some((o) => o.id === oid)) {
    openOid.value = oid
    await nextTick()
    const safe = oid.replace(/[^A-Za-z0-9_-]/g, '')   // a gwo_<hex> id; nothing else reaches a selector
    root.value?.querySelector<HTMLElement>(`[data-testid="owo-row-${safe}"]`)?.scrollIntoView?.({ block: 'center' })
  } else notListed.value = oid
  emit('order-opened')
}
watch([() => props.openOrder, loading], () => { void openAsked() }, { immediate: true })

// V0689 89-NT: one key per filled form (the bounty is escrowed from the organization's treasury): a second press of the same form is the
// same order until the server has answered it with a success or a refusal; a changed form is a new one
const postKey = new SendKey(newIdempotencyKey, 'org-order')
async function post() {
  if (posting.value || !fTitle.value.trim() || !bountyText.value) return
  posting.value = true; postErr.value = ''
  try {
    const body: any = { title: fTitle.value.trim(), bounty: bountyText.value }
    if (fSpec.value.trim()) body.spec = fSpec.value.trim()
    const dl = parseInt(fDeadline.value, 10)
    if (!Number.isNaN(dl) && dl > 0) body.deadline_seconds = dl * 3600
    await organizationService.postOrgWorkOrder(props.orgId, body, postKey.for(`${props.orgId}|${JSON.stringify(body)}`))
    postKey.answered()
    emit('units-moved')
    uiStore.showSuccess(t('orgWork.postedTitle', 'Work order posted'),
      t('orgWork.postedBody', 'The bounty is escrowed from the org treasury.'))
    showForm.value = false; fTitle.value = ''; fSpec.value = ''; fBounty.value = ''; fDeadline.value = ''
    await load()
  } catch (e: any) {
    if (postKey.failed(failedSendOutcome(e)) === 'unknown') {
      emit('units-moved')
      // the order may have been posted and its bounty escrowed: the key stays, so pressing again cannot post it twice
      postErr.value = unknownOutcomeText(t('orgWork.unknownOutcome', 'Not known yet. Do not post it again another way. Pressing the button again asks once more with the same request, which never posts or pays twice.'), e)
    } else {
      postErr.value = refusalMessage(e, 'Failed to post work order')
    }
  } finally { posting.value = false }
}

function fmt(n: any): string { const v = Number(n); return Number.isNaN(v) ? String(n ?? '') : v.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) }
watch(() => props.orgId, () => { openOid.value = ''; notListed.value = ''; load() })
onMounted(load)
</script>

<template>
  <section ref="root" class="owo-root" data-testid="org-work-orders" data-tour="org-work-orders">
    <div class="owo-head">
      <h3 class="owo-title">
        <Icon name="mdi:briefcase" class="owo-title-ic" />
        <span>{{ t('orgWork.title', 'Commissioned Work') }}</span>
      </h3>
      <button v-if="canManage" class="owo-btn owo-btn--primary" data-testid="owo-post-door" @click="showForm = !showForm">
        {{ showForm ? t('common.cancel', 'Cancel') : t('orgWork.postBtn', 'Post work as the firm') }}
      </button>
    </div>
    <p class="owo-lede">
      {{ t('orgWork.lede', 'Guild orders this organization commissions as the client — the bounty escrows from the org treasury and the settled receipt lands in the org room.') }}
    </p>

    <!-- Post form -->
    <div v-if="showForm && canManage" class="owo-form" data-testid="owo-form">
      <input v-model="fTitle" type="text" class="owo-input" maxlength="200"
             :placeholder="t('orgWork.fTitle', 'Title — what the firm needs done')" />
      <textarea v-model="fSpec" class="owo-input owo-textarea" rows="3" maxlength="8000"
                :placeholder="t('orgWork.fSpec', 'Spec (optional)')"></textarea>
      <div class="owo-form-row">
        <input v-model="fBounty" type="number" min="0" step="any" class="owo-input owo-input--num"
               :placeholder="t('orgWork.fBounty', 'Bounty')" data-testid="owo-bounty" />
        <input v-model="fDeadline" type="number" min="1" class="owo-input owo-input--num"
               :placeholder="t('orgWork.fDeadline', 'Deadline (hours, optional)')" />
        <button class="owo-btn owo-btn--primary" :disabled="posting || !fTitle.trim() || !bountyText"
                data-testid="owo-submit" @click="post">
          {{ posting ? t('orgWork.posting', 'Posting…') : t('orgWork.submit', 'Escrow & post') }}
        </button>
      </div>
      <p class="owo-hint">
        <template v-if="myCap">
          {{ t('orgWork.capBinds', 'Your procurement limit is') }} <strong>{{ myCap }}</strong> {{ t('orgWork.capPerTx', 'per transaction — a larger bounty will be refused.') }}
        </template>
        <template v-else>{{ t('orgWork.capNone', 'No procurement limit binds you in this organization.') }}</template>
      </p>
      <p v-if="postErr" class="owo-err" role="alert" data-testid="owo-post-err">{{ postErr }}</p>
    </div>

    <p v-if="notListed" class="owo-err" role="status" data-testid="owo-not-listed">
      {{ t('orgWork.notListed', 'The order the link named is not in this list.') }}
      <router-link :to="`/guild/orders/${encodeURIComponent(notListed)}`">{{ t('orgWork.openOrder', 'Open the order') }}</router-link>
    </p>
    <!-- List -->
    <div v-if="loading" class="owo-state">{{ t('orgWork.loading', 'Loading…') }}</div>
    <p v-else-if="listErr" class="owo-err" role="alert">{{ listErr }}</p>
    <p v-else-if="!orders.length" class="owo-empty" data-testid="owo-empty">
      {{ t('orgWork.empty', 'No commissioned work yet.') }}
    </p>
    <ul v-else class="owo-list">
      <li v-for="o in orders" :key="o.id" class="owo-row-wrap">
        <button class="owo-row" :data-testid="'owo-row-' + o.id" @click="toggle(o.id)">
          <span class="owo-row-title">{{ o.title }}</span>
          <span class="owo-row-meta">
            <span class="owo-chip" :class="'owo-chip--' + o.status">{{ o.status }}</span>
            <span class="owo-bounty">{{ fmt(o.bounty) }} {{ o.currency }}</span>
            <span v-if="o.status === 'open'" class="owo-bids">{{ o.bid_count === 1 ? t('guildDesk.party.oneBid', '1 bid') : tp('guildDesk.party.bids', '{n} bids', { n: o.bid_count }) }}</span>
            <!-- V0669 T17: the agent that commissioned the order (the developer door's orders have none) and a payout held with it for an administrator -->
            <span v-if="commissionerOf(o)" class="owo-commissioner" :data-testid="'owo-commissioner-' + o.id"
                  :title="t('orgWork.commissionerTip', 'Posted by this agent, with the organization\'s commissioning grant') + ': ' + commissionerOf(o)">
              {{ t('orgWork.commissioner', 'by agent') }} {{ agentLabel(commissionerOf(o)) }}
            </span>
            <span v-if="heldPayout(o).held" class="owo-held" :data-testid="'owo-held-' + o.id"
                  :title="t('orgWork.heldTip', 'A payout to a worker on another registry was held with an agent of the organization: an administrator ends it (replay or return) through that agent')">
              {{ t('orgWork.held', 'payout held') }}{{ heldPayout(o).amount ? ' · ' + fmt(heldPayout(o).amount) : '' }}{{ heldPayout(o).by ? ' · ' + t('orgWork.heldWith', 'with') + ' ' + agentLabel(heldPayout(o).by) : '' }}
            </span>
          </span>
        </button>

        <OrgWorkOrderDetail v-if="openOid === o.id" :key="o.id" :org-id="orgId" :order="o" :can-manage="canManage" :remote-bids="remoteBids"
                            @changed="rowActed" @open-agents="emit('open-agents')" />
      </li>
    </ul>
  </section>
</template>

<style scoped>
.owo-root { margin-top: 28px; }
/* V0669 T17: the commissioner and the held payout on an order row */
.owo-commissioner { font-size: 0.72rem; opacity: .75; white-space: nowrap; }
.owo-held { font-size: 0.72rem; padding: 1px 6px; border-radius: 999px; border: 1px solid #c9a227; color: #e2c35a; white-space: nowrap; }
.owo-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 6px; }
.owo-title {
  display: flex; align-items: center; gap: 8px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 0.62rem; font-weight: 700; letter-spacing: 0.15em; text-transform: uppercase;
  color: rgba(var(--nc-primary-rgb), 0.55); margin: 0;
}
.owo-title-ic { font-size: 0.9rem; }
.owo-lede { font-size: 0.78rem; line-height: 1.55; color: rgba(148, 163, 184, 0.5); margin: 0 0 14px; max-width: 640px; }

.owo-btn {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.66rem; font-weight: 600; letter-spacing: 0.08em;
  padding: 7px 13px; border-radius: 6px; cursor: pointer; transition: all 0.15s;
  background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.1);
  color: rgba(226, 232, 240, 0.8);
}
.owo-btn:hover:not(:disabled) { background: rgba(255, 255, 255, 0.08); }
.owo-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.owo-btn--primary {
  background: rgba(var(--nc-primary-rgb), 0.12); border-color: rgba(var(--nc-primary-rgb), 0.3);
  color: rgba(var(--nc-primary-rgb), 0.9);
}
.owo-btn--primary:hover:not(:disabled) { background: rgba(var(--nc-primary-rgb), 0.2); }

.owo-form { display: flex; flex-direction: column; gap: 8px; margin-bottom: 16px; max-width: 640px; }
.owo-form-row { display: flex; gap: 8px; flex-wrap: wrap; }
.owo-input {
  background: rgba(6, 11, 20, 0.7); border: 1px solid rgba(var(--nc-primary-rgb), 0.15);
  border-radius: 6px; padding: 9px 12px; color: rgba(226, 232, 240, 0.85); font-size: 0.85rem; outline: none;
}
.owo-input:focus { border-color: rgba(var(--nc-primary-rgb), 0.38); }
.owo-textarea { resize: vertical; }
.owo-input--num { width: 180px; }
.owo-hint { font-size: 0.74rem; color: rgba(148, 163, 184, 0.5); margin: 2px 0 0; }
.owo-hint strong { color: rgba(var(--nc-primary-rgb), 0.8); font-family: 'IBM Plex Mono', monospace; }
.owo-err { font-size: 0.76rem; color: rgba(239, 68, 68, 0.85); margin: 4px 0 0; }
.owo-empty { font-size: 0.8rem; color: rgba(148, 163, 184, 0.4); margin: 8px 0; }
.owo-state { font-size: 0.78rem; color: rgba(148, 163, 184, 0.5); padding: 8px 0; }

.owo-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.owo-row {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%;
  padding: 10px 14px; border-radius: 8px; cursor: pointer; text-align: left;
  background: rgba(255, 255, 255, 0.02); border: 1px solid rgba(255, 255, 255, 0.06);
  color: inherit; transition: border-color 0.15s;
}
.owo-row:hover { border-color: rgba(var(--nc-primary-rgb), 0.25); }
/* §CHATPOLISH — the <li> hook had no rule; the marker suppression was riding on
   .owo-list alone, so any future row placed outside that list would bullet. */
.owo-row-wrap { list-style: none; }
.owo-row-title { font-size: 0.85rem; color: rgba(226, 232, 240, 0.85); }
.owo-row-meta { display: inline-flex; align-items: center; gap: 10px; white-space: nowrap; }
.owo-chip {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.58rem; font-weight: 700; letter-spacing: 0.08em;
  text-transform: uppercase; padding: 2px 8px; border-radius: 999px;
  background: rgba(148, 163, 184, 0.1); color: rgba(148, 163, 184, 0.7);
}
.owo-chip--open { background: rgba(var(--nc-primary-rgb), 0.1); color: rgba(var(--nc-primary-rgb), 0.8); }
.owo-chip--settled { background: rgba(52, 211, 153, 0.1); color: rgba(52, 211, 153, 0.8); }
.owo-chip--disputed, .owo-chip--cancelled { background: rgba(239, 68, 68, 0.1); color: rgba(239, 68, 68, 0.75); }
.owo-bids { font-size: 0.7rem; color: rgba(148, 163, 184, 0.5); }
.owo-bounty { font-family: 'IBM Plex Mono', monospace; font-size: 0.75rem; color: rgba(226, 232, 240, 0.75); }

</style>
