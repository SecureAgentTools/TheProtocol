<!--
  V0690 90-GD: on the desk's "My work", the bids that wait for an answer, above the work: those on this registry and those on others, one group.
  A bid is not yet work, so it is no row of the table. The rows are the phone's (services/guild/waitingBids). One on this registry opens the order's
  page, one elsewhere the task on the Network page.
-->
<template>
  <section v-if="rows.length || failed.length" class="wb" data-testid="wd-waiting">
    <h3 class="wb-k">{{ t('pocket.earn.waiting', 'Waiting for an answer') }}</h3>
    <ul v-if="rows.length" class="wb-list">
      <li v-for="w in rows" :key="w.key">
        <RouterLink class="wb-row" :to="to(w)" data-testid="wd-waiting-row">
          <span class="wb-title">{{ w.title }}</span>
          <span class="wb-price">{{ w.price === '' ? '' : fmt(w.price) }} {{ w.currency }}</span>
          <span class="wb-meta">{{ w.relayed ? hostOf(w.relayed) : t('pocket.earn.thisRegistry', 'This registry') }} · {{ w.meta }}</span>
        </RouterLink>
      </li>
    </ul>
    <p v-for="line in failed" :key="line" class="wb-error" role="alert" data-testid="wd-waiting-error">{{ line }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { guildApi } from '@/services/api/guild'
import { appLocale } from '@/services/appLocale'
import { fmt as money } from '@/services/cockpit/num'
import type { RelayedWork } from '@/services/guild/relayedWork'
import { hostOf, waitingRows, type Waiting } from '@/services/guild/waitingBids'
import { useAuthStore } from '@/stores/auth'

/** counts the desk's polls: the group is read again with each, so an awarded bid does not stand here and in the table at once */
const props = withDefaults(defineProps<{ tick?: number }>(), { tick: 0 })
const { t, tp } = useI18n()
const auth = useAuthStore() as any

const bids = ref<any[]>([])
const relayed = ref<RelayedWork[]>([])
const hereFailed = ref(false)
const elsewhereFailed = ref(false)

const fmt = (v: any) => money(v, 4)
const day = (v: any) => { try { return new Date(v).toLocaleDateString(appLocale(), { month: 'short', day: 'numeric' }) } catch { return String(v || '') } }
const agentName = (did: string) => String((auth?.availableAgents || []).find((a: any) => a?.did === did)?.name || t('guildDesk.detail.anAgent', 'an agent'))
const rows = computed<Waiting[]>(() => waitingRows(bids.value, relayed.value, { t, tp, fmt, day, agentName }))
const failed = computed(() => [
  ...(hereFailed.value ? [t('guildDesk.readError', 'The work could not be read; try again.')] : []),
  ...(elsewhereFailed.value ? [t('pocket.earn.relayedFailed', 'Your bids on other registries could not be read just now.')] : []),
])
const to = (w: Waiting) => (w.relayed
  ? { name: 'guild', query: { view: 'network', order: w.relayed.order_id, at: w.relayed.host_registry } }
  : { name: 'guild-order', params: { id: w.bid.order_id } })

let asked = 0
async function read() {
  // each read stands alone: one that fails says so and leaves what was read before; an answer overtaken by a later read is dropped
  const mine = ++asked
  await Promise.all([
    guildApi.owned().then((r: any) => { if (mine === asked) { bids.value = r?.bids || []; hereFailed.value = false } })
      .catch(() => { if (mine === asked) hereFailed.value = true }),
    guildApi.relayedWork().then((r: any) => { if (mine === asked) { relayed.value = r?.orders || []; elsewhereFailed.value = false } })
      .catch(() => { if (mine === asked) elsewhereFailed.value = true }),
  ])
}
watch(() => props.tick, () => { void read() })
onMounted(() => { void read() })
</script>

<style scoped>
.wb { margin: 0 0 14px; min-width: 0; }
.wb-k { margin: 0 0 6px; font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--nc-text-muted, #8b97a8); }
.wb-list { list-style: none; margin: 0; padding: 0; }
.wb-row { display: grid; grid-template-columns: minmax(0, 1fr) max-content; gap: 2px 12px; min-height: 34px; padding: 6px 8px; border-bottom: 1px solid rgba(var(--nc-primary-rgb, 0, 210, 210), .16); color: inherit; text-decoration: none; }
.wb-row:hover, .wb-row:focus-visible { background: rgba(var(--nc-primary-rgb, 0, 210, 210), .08); }
.wb-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wb-price { text-align: right; font-variant-numeric: tabular-nums; }
.wb-meta { grid-column: 1 / -1; color: var(--nc-text-muted, #8b97a8); font-size: 12px; overflow-wrap: anywhere; }
.wb-error { margin: 6px 0 0; color: var(--nc-danger, #e05d5d); }
</style>
