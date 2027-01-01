<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
// ─────────────────────────────────────────────────────────────────────────────
// §FIRMBOOKS (O-F) — the firm's books: ONE merged, time-ordered statement.
// Read-side only; ADMIN-only even when the org is publicly transparent (the
// public feed is the outside surface — the books are the inside one). Each row
// names its source (receipt card vs audit row) and carries its ref.
// ─────────────────────────────────────────────────────────────────────────────
import { ref, watch, onMounted } from 'vue'
import Icon from '@/components/Icon.vue'
import ReadFailedNotice from '@/components/common/ReadFailedNotice.vue'
import { useI18n } from '@/composables/useI18n'
import { apiClient } from '@/services/api/client'
import { exchangeWords, fromWords, noteWords, type NoteWords } from '@/utils/arrivalWords'

const { t } = useI18n()
/** `moved` counts the acts on the page that may have moved units (91-IN): the statement is read again after each */
const props = defineProps<{ orgId: string; moved?: number }>()

const loading = ref(true)
const rows = ref<any[]>([])
const note = ref<string | null>(null)
const err = ref('')   // an export that failed (the rows stay)
const ledgerUnread = ref(false)   // 91-WP: the treasury's own list could not be read: payments from another registry are missing
// §FESUITE (V0577): the statement read failed: its error showed AND "No money records yet." under it (two separate
// v-if chains); a failed read now stands in the list's place, with Try again
const loadFailed = ref(false)

async function load() {
  loading.value = true; err.value = ''; loadFailed.value = false
  try {
    const { data } = await apiClient.get(`/organizations/${props.orgId}/statement`, { params: { limit: 200 } })
    rows.value = data?.rows || []
    note.value = data?.note || null
    ledgerUnread.value = !!data?.ledger_unread
  } catch {
    rows.value = []
    loadFailed.value = true
  } finally { loading.value = false }
}

async function exportCsv() {
  // desktop app context: a plain authenticated fetch → blob save
  try {
    const r = await apiClient.get(`/organizations/${props.orgId}/statement`,
      { params: { limit: 500, format: 'csv' }, responseType: 'blob' })
    const url = URL.createObjectURL(new Blob([r.data], { type: 'text/csv' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `org-statement-${props.orgId.slice(0, 8)}.csv`
    a.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    err.value = e?.detail || e?.message || 'Export failed'
  }
}

function fmtAt(iso: string | null): string {
  if (!iso) return '—'
  try { return new Date(iso).toLocaleString(appLocale(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) }
  catch { return iso }
}

const shortId = (did: string) => did.length > 26 ? did.slice(0, 22) + '…' : did

// V0690: a row's kind in words: a receipt's own kind, or the audit row's ("org.…"). An unknown one stays as it is.
const KIND_WORDS: Record<string, [string, string]> = {
  'treasury.fund': ['ourstate.card.owrFund', 'Treasury funded an agent'],
  'org.treasury_fund': ['ourstate.card.owrFund', 'Treasury funded an agent'],
  'treasury.remit': ['ourstate.card.owrRemit', 'Agent remitted to treasury'],
  'dividend.declared': ['ourstate.card.owrDividend', 'Distribution declared'],
  'guild.settled': ['ourstate.card.owrGuild', 'Firm engagement settled'],
  'work.commissioned': ['orgBooks.kinds.orderPaid', 'Work order paid'],
  'org.work_order_settled': ['orgBooks.kinds.orderPaid', 'Work order paid'],
  'org.treasury_sweep': ['orgBooks.kinds.swept', 'Treasury swept to an agent'],
  'org.treasury_created': ['orgBooks.kinds.created', 'Treasury created'],
  'payment.arrived': ['orgBooks.kinds.arrived', 'Payment from another registry'],
  'payment.came_back': ['statement.cameBack', 'came back from another registry'],
}
// a posted order is a hold, not a payment: its row says what became of the order
const POSTED_WORDS: Record<string, [string, string]> = {
  held: ['orgBooks.kinds.postedHeld', 'Work order posted (held)'],
  returned: ['orgBooks.kinds.postedReturned', 'Work order posted (held, returned since)'],
  paid: ['orgBooks.kinds.postedPaid', 'Work order posted (held, paid since)'],
}

function kindWords(row: { kind?: string | null; state?: string | null }): string {
  const hit = row.kind === 'org.work_order_posted'
    ? POSTED_WORDS[row.state || 'held']
    : KIND_WORDS[row.kind || '']
  return hit ? t(hit[0], hit[1]) : row.kind || ''
}

// 91-WP: a row from the ledger (a payment from another registry) has the payer's note; none or one
function notesOf(row: any): NoteWords[] {
  const note = row.source === 'ledger' ? noteWords(row.memo, row.work, t) : null
  return note ? [note] : []
}

watch(() => [props.orgId, props.moved], load)
onMounted(load)
</script>

<template>
  <section class="ob-root" data-testid="org-books">
    <div class="ob-head">
      <h3 class="ob-title"><Icon name="mdi:clipboard" /> {{ t('orgBooks.title', 'Books') }}</h3>
      <button class="ob-btn" :disabled="loading || !rows.length" data-testid="ob-export" @click="exportCsv">
        {{ t('orgBooks.export', 'Export CSV') }}
      </button>
    </div>
    <p class="ob-lede">{{ t('orgBooks.lede', 'The merged money statement — receipt cards and audit rows, newest first. Admin-only, even when the public feed is on.') }}</p>
    <p v-if="note" class="ob-note">{{ note }}</p>
    <p v-if="ledgerUnread" class="ob-note" data-testid="ob-ledger-unread">{{ t('orgBooks.ledgerUnread', 'Payments from another registry could not be read just now.') }}</p>
    <p v-if="err" class="ob-err" role="alert">{{ err }}</p>
    <div v-if="loading" class="ob-state">{{ t('orgBooks.loading', 'Loading…') }}</div>
    <ReadFailedNotice v-else-if="loadFailed" :retry="load" />
    <p v-else-if="!rows.length" class="ob-note" data-testid="ob-empty">{{ t('orgBooks.empty', 'No money records yet.') }}</p>
    <div v-else class="ob-tbl-wrap">
      <table class="ob-tbl" data-testid="ob-table">
        <thead><tr>
          <th>{{ t('orgBooks.when', 'When') }}</th>
          <th>{{ t('orgBooks.kind', 'Kind') }}</th>
          <th>{{ t('orgBooks.amount', 'Amount') }}</th>
          <th>{{ t('orgBooks.counterparty', 'Counterparty') }}</th>
          <th>{{ t('orgBooks.memo', 'Memo') }}</th>
          <th>{{ t('orgBooks.source', 'Source') }}</th>
        </tr></thead>
        <tbody>
          <tr v-for="(r, i) in rows" :key="i">
            <td>{{ fmtAt(r.at) }}</td>
            <td class="ob-kind">{{ kindWords(r) }}</td>
            <td class="ob-amt">{{ r.amount ?? '—' }} {{ r.currency || '' }}</td>
            <!-- 90-GD: the card's name; a DID only where no card names it, whole in the title -->
            <td class="ob-cp" :class="{ 'ob-cp--named': r.counterparty_name }" :title="r.counterparty || ''">
              <template v-if="r.kind === 'payment.arrived'">
                <span>{{ r.counterparty_name || (r.counterparty ? shortId(r.counterparty) : t(r.via === 'exchange' ? 'arrival.throughExchange' : 'arrival.payerUnnamed')) }}</span>
                <span v-if="r.registry || r.via !== 'exchange'" class="ob-from">{{ fromWords(r.registry, t) }}</span>
                <span v-if="exchangeWords({ ...r, payer: r.counterparty }, t)" class="ob-from">{{ exchangeWords({ ...r, payer: r.counterparty }, t) }}</span>
              </template>
              <template v-else>{{ r.counterparty_name || (r.counterparty ? shortId(r.counterparty) : '—') }}</template>
            </td>
            <td class="ob-memo" :title="notesOf(r)[0]?.words || r.memo || ''">
              <template v-for="n in notesOf(r)" :key="n.words">
                <router-link v-if="n.to" :to="n.to" class="ob-link">{{ n.words }}</router-link>
                <template v-else>{{ n.words }}</template>
              </template>
              <template v-if="!notesOf(r).length">{{ r.memo || '—' }}</template>
            </td>
            <td><span class="ob-chip" :class="'ob-chip--' + r.source">{{ r.source }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.ob-root { margin-top: 28px; }
.ob-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ob-title {
  display: flex; align-items: center; gap: 8px; margin: 0;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.62rem; font-weight: 700;
  letter-spacing: 0.15em; text-transform: uppercase; color: rgba(var(--nc-primary-rgb), 0.55);
}
.ob-btn {
  font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; font-weight: 600;
  padding: 6px 12px; border-radius: 6px; cursor: pointer;
  background: rgba(var(--nc-primary-rgb), 0.12); border: 1px solid rgba(var(--nc-primary-rgb), 0.3);
  color: rgba(var(--nc-primary-rgb), 0.9); transition: all 0.15s;
}
.ob-btn:hover:not(:disabled) { background: rgba(var(--nc-primary-rgb), 0.2); }
.ob-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.ob-lede { font-size: 0.76rem; color: rgba(148, 163, 184, 0.5); margin: 4px 0 10px; max-width: 640px; }
.ob-note { font-size: 0.74rem; color: rgba(148, 163, 184, 0.45); }
.ob-err { font-size: 0.76rem; color: rgba(239, 68, 68, 0.85); }
.ob-state { font-size: 0.78rem; color: rgba(148, 163, 184, 0.5); padding: 8px 0; }
.ob-tbl-wrap { overflow-x: auto; }
.ob-tbl { width: 100%; border-collapse: collapse; font-size: 0.76rem; }
.ob-tbl th { text-align: left; font-size: 0.6rem; text-transform: uppercase; letter-spacing: 0.06em; opacity: 0.4; padding: 5px 10px 5px 0; }
.ob-tbl td { padding: 5px 10px 5px 0; border-top: 1px solid rgba(255, 255, 255, 0.04); color: rgba(226, 232, 240, 0.75); }
.ob-kind { font-size: 0.76rem; }
.ob-amt { font-family: 'IBM Plex Mono', monospace; white-space: nowrap; }
.ob-cp { font-family: 'IBM Plex Mono', monospace; font-size: 0.68rem; opacity: 0.6; }
.ob-cp--named { font-family: inherit; font-size: 0.76rem; opacity: 0.85; }
.ob-from { display: block; font-family: inherit; font-size: 0.68rem; opacity: 0.8; }
.ob-link { color: rgba(var(--nc-primary-rgb), 0.9); }
.ob-chip--ledger { background: rgba(34, 211, 238, 0.1); color: rgba(34, 211, 238, 0.8); }
.ob-memo { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ob-chip { font-size: 0.58rem; padding: 1px 6px; border-radius: 999px; background: rgba(148, 163, 184, 0.1); text-transform: uppercase; letter-spacing: 0.05em; }
.ob-chip--receipt { background: rgba(var(--nc-primary-rgb), 0.1); color: rgba(var(--nc-primary-rgb), 0.8); }
.ob-chip--audit { background: rgba(251, 191, 36, 0.1); color: rgba(251, 191, 36, 0.8); }
/* 90-GD: on a phone each row stands as a block, so nothing is cut at the right edge */
@media (max-width: 560px) {
  .ob-tbl thead { display: none; }
  .ob-tbl, .ob-tbl tbody { display: block; }
  .ob-tbl tr { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 10px; padding: 7px 0; border-top: 1px solid rgba(255, 255, 255, 0.04); }
  .ob-tbl td { border-top: 0; padding: 0; min-width: 0; overflow-wrap: anywhere; }
  .ob-memo { max-width: none; flex-basis: 100%; white-space: normal; }
}
</style>
