<script setup lang="ts">
// V0692 92-CN point 6 (orders_v0692/DESIGN_92CN): the partners the ledger lacks, and those taken off its list and not
// added again, by name; beside a name the act that puts it back. Read only, except the reactivation that exists.
import { computed, onMounted, ref } from 'vue'
import Icon from '@/components/Icon.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'
import { apiClient } from '@/services/api/client'
import { useUIStore } from '@/stores/ui'
import { useI18n } from '@/composables/useI18n'
import { usePermissions } from '@/composables/usePermissions'
import { useAlive } from '@/composables/useAlive'
import { appLocale } from '@/services/appLocale'

interface TakenOff {
  teg_id: string
  peer_id: number | null
  name: string | null
  at: string
  by: string
  heard: boolean
  put_back: 'reactivate_peer' | 'lift_quarantine' | 'reinstate_licence' | null
}
interface LedgerPartners {
  holds: string[] | null
  missing: { teg_id: string; name: string }[] | null
  taken_off: TakenOff[]
}

const emit = defineEmits<{ changed: [] }>()
const { t, tp } = useI18n()
const ui = useUIStore()
const { canPlatform } = usePermissions()
const alive = useAlive()

const read = ref<LedgerPartners | null>(null)
const failed = ref(false)
const asking = ref<TakenOff | null>(null)
const busy = ref(false)

async function load() {
  try {
    // admin-guarded: Federation.vue mounts this line only with canFederation
    const { data } = await apiClient.get('/admin/federation/ledger-partners')
    if (!alive()) return
    read.value = data && Array.isArray(data.taken_off) ? data : null
    failed.value = !read.value
  } catch {
    if (alive()) failed.value = true
  }
}

const missing = computed(() => read.value?.missing ?? [])
const takenOff = computed(() => read.value?.taken_off ?? [])
const unasked = computed(() => !!read.value && read.value.holds === null)
const shown = computed(() => failed.value || unasked.value || missing.value.length > 0 || takenOff.value.length > 0)

const nameOf = (row: TakenOff) => row.name || row.teg_id

function byWords(by: string): string {
  if (by === 'PeerRegistryDeactivated') return t('ledgerPartners.byDeactivation', 'deactivated')
  if (by === 'RegistryQuarantined') return t('ledgerPartners.byQuarantine', 'quarantined')
  if (by === 'FederationLicenseSuspended') return t('ledgerPartners.byLicence', 'licence suspended')
  return t('ledgerPartners.byOther', 'another act here')
}

function when(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(appLocale(), { dateStyle: 'medium', timeStyle: 'short' })
}

// the dialog's message is rendered as HTML, and a partner chooses its own name
const escaped = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

const question = computed(() => asking.value
  ? tp('ledgerPartners.confirmBody', 'Reactivate {name}? It becomes an active partner again and is added to the ledger\'s list.',
      { name: escaped(nameOf(asking.value)) })
  : '')

async function reactivate() {
  const row = asking.value
  if (!row?.peer_id || busy.value) return
  busy.value = true
  try {
    // admin-guarded: Federation.vue mounts this line only with canFederation
    await apiClient.post(`/admin/federation/peers/${row.peer_id}/reactivate`)
    if (!alive()) return
    asking.value = null
    ui.showSuccess(t('ledgerPartners.reactivated', 'Partner reactivated'), nameOf(row))
    emit('changed')
    await load()
  } catch (e: any) {
    if (!alive()) return
    asking.value = null
    const said = e?.response?.data?.detail
    ui.showError(t('ledgerPartners.reactivateFailed', 'The partner was not reactivated'),
                 typeof said === 'string' ? said : nameOf(row))
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <section v-if="shown" class="lp" data-test="ledger-partners" :aria-label="t('ledgerPartners.title', 'Ledger partners')">
    <Icon name="mdi:power-plug-off-outline" :size="16" aria-hidden="true" />
    <div class="lp-body">
      <p v-if="failed" class="lp-line" data-test="lp-failed">
        {{ t('ledgerPartners.readFailed', 'The ledger\'s partner list could not be read.') }}
        <button type="button" class="lp-act" @click="load">{{ t('ledgerPartners.retry', 'Read again') }}</button>
      </p>
      <p v-else-if="unasked" class="lp-line" data-test="lp-unasked">
        {{ t('ledgerPartners.unasked', 'The ledger cannot be asked for its partner list right now.') }}
        <button type="button" class="lp-act" @click="load">{{ t('ledgerPartners.retry', 'Read again') }}</button>
      </p>
      <p v-if="missing.length" class="lp-line" data-test="lp-missing">
        {{ t('ledgerPartners.missing', 'Active partners the ledger does not have:') }}
        <strong>{{ missing.map(m => m.name).join(', ') }}</strong>
      </p>
      <template v-if="takenOff.length">
        <p class="lp-line">{{ t('ledgerPartners.takenOff', 'Taken off the ledger\'s partner list:') }}</p>
        <ul class="lp-list">
          <li v-for="row in takenOff" :key="row.teg_id" data-test="lp-taken">
            <strong>{{ nameOf(row) }}</strong>
            <span class="lp-meta">{{ byWords(row.by) }}, {{ when(row.at) }}</span>
            <span v-if="!row.heard" class="lp-meta">{{ t('ledgerPartners.notHeard', 'the ledger has not answered yet') }}</span>
            <button v-if="row.put_back === 'reactivate_peer' && row.peer_id" type="button" class="lp-act"
                    data-test="lp-reactivate" @click="asking = row">
              {{ t('ledgerPartners.reactivate', 'Reactivate') }}
            </button>
            <template v-else-if="row.put_back === 'lift_quarantine'">
              <router-link v-if="canPlatform" class="lp-act" data-test="lp-lift" :to="{ name: 'consul-compliance-monitor' }">
                {{ t('ledgerPartners.lift', 'Lift the quarantine') }}
              </router-link>
              <span v-else class="lp-meta">{{ t('ledgerPartners.liftByOther', 'a platform administrator lifts the quarantine') }}</span>
            </template>
            <router-link v-else-if="row.put_back === 'reinstate_licence'" class="lp-act" data-test="lp-licence"
                         :to="{ name: 'operator-management' }">
              {{ t('ledgerPartners.reinstate', 'Reinstate the licence') }}
            </router-link>
          </li>
        </ul>
      </template>
    </div>
    <ConfirmActionModal
      :show="!!asking"
      :title="t('ledgerPartners.confirmTitle', 'Reactivate this partner')"
      :message="question"
      :confirm-text="t('ledgerPartners.reactivate', 'Reactivate')"
      :busy="busy"
      @confirm="reactivate"
      @close="asking = null"
    />
  </section>
</template>

<style scoped>
.lp {
  position: relative; z-index: 1;
  display: flex; align-items: flex-start; gap: 10px;
  padding: 10px 14px; margin-bottom: 16px;
  background: rgba(245, 158, 11, 0.1);
  border: 1px solid rgba(245, 158, 11, 0.3);
  border-radius: 6px; color: var(--fed-discovered);
  font-size: 13px;
}
.lp-body { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; }
.lp-line { margin: 0; overflow-wrap: anywhere; }
.lp-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.lp-list li { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; overflow-wrap: anywhere; }
.lp-meta { opacity: 0.8; }
.lp-act {
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.4);
  color: var(--fed-discovered);
  padding: 4px 10px; border-radius: 4px;
  font-family: 'IBM Plex Mono', monospace; font-size: 11px;
  cursor: pointer; text-decoration: none;
}
.lp-act:hover { background: rgba(245, 158, 11, 0.2); }
</style>
