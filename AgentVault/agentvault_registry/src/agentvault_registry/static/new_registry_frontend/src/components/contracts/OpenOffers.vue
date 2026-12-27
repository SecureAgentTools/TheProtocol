<template>
  <!-- V0689 89-CP: the offers anybody may take. A press shows the whole offer; taking it is asked for once more. -->
  <section class="oo" data-testid="open-offers">
    <nav><RouterLink :to="list" class="oo-back">‹ {{ t('contracts.page.back', 'Contracts') }}</RouterLink></nav>
    <h1 class="oo-title">{{ t('contracts.list.offers', 'Open offers') }}</h1>
    <p v-if="loading && !items.length" class="oo-note">{{ t('common.loading', 'Loading…') }}</p>
    <p v-else-if="error" class="oo-note" role="alert" data-testid="oo-error">{{ error }}</p>
    <p v-else-if="!items.length" class="oo-note" data-testid="oo-none">{{ t('contracts.offers.none', 'No offer is open to everybody right now.') }}</p>
    <ul class="oo-list">
      <li v-for="o in items" :key="o.id" class="oo-item" :data-testid="'oo-' + o.id">
        <button type="button" class="oo-row" :aria-expanded="chosen === o.id" @click="chosen = chosen === o.id ? '' : o.id">
          <span class="oo-main">
            <span class="oo-name">{{ o.title }}</span>
            <span class="oo-sub">
              {{ partyName(o.parties?.payer) }}<span v-if="o.parties?.payer?.home?.network"> ({{ o.parties.payer.home.network }})</span>
              · {{ recordOf(o.parties?.payer).map(r => say(tp, r)).join(', ') }}
              <span v-if="own(o)"> · {{ t('guildDesk.party.yours', 'yours') }}</span>
            </span>
          </span>
          <span class="oo-money">
            <span>{{ contractFormats.sum(o.total_amount, o.currency) }}</span>
            <span class="oo-sub">{{ (o.parts?.length || 1) === 1 ? t('contracts.row.onePart', '1 part') : tp('contracts.row.parts', '{n} parts', { n: o.parts?.length || 1 }) }}</span>
          </span>
        </button>
        <div v-if="chosen === o.id" class="oo-whole">
          <ContractBlock compact :contract="o" :viewer="viewer" @changed="taken(o.id)" @go="b => go(b, o)">
            <template #doors><RouterLink :to="{ name: 'guild-contract', params: { id: o.id } }" class="oo-door">{{ t('contracts.pane.asPage', 'Open as a page') }}</RouterLink></template>
          </ContractBlock>
        </div>
      </li>
    </ul>
    <button v-if="next" type="button" class="oo-more" :disabled="loading" data-testid="oo-more" @click="load(next)">{{ t('contracts.list.older', 'Show older') }}</button>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ContractBlock from './ContractBlock.vue'
import { useI18n } from '@/composables/useI18n'
import { useContractViewer } from '@/composables/useContract'
import { useContractDoors } from '@/composables/useContractDoors'
import { contractsV2Api } from '@/services/api/contractsV2'
import { refusalMessage } from '@/services/api/refusal'
import { nameUnnamed, recordOf } from '@/services/contracts/block'
import { contractFormats } from '@/services/contracts/formats'
import { partyName, type ContractLike } from '@/services/contracts/next'
import { say } from '@/services/contracts/say'

const { t, tp } = useI18n()
const router = useRouter()
const viewer = useContractViewer()
const list = { name: 'guild-tab', params: { tab: 'contracts' } }

const items = ref<ContractLike[]>([])
const next = ref<string | null>(null)
const loading = ref(false)
const error = ref('')
const chosen = ref('')

const own = (o: ContractLike) => Object.prototype.hasOwnProperty.call(viewer.value.mine, o.client_did)

async function load(cursor: string | null = null) {
  loading.value = true
  try {
    const out = await contractsV2Api.listOpenOffers({ limit: 25, ...(cursor ? { cursor } : {}) })
    const got = (out.items as unknown as ContractLike[]).map(c => nameUnnamed(c, t('guildDesk.party.unnamed', 'an agent with no name')))
    items.value = cursor ? [...items.value, ...got] : got
    next.value = out.next_cursor
    error.value = ''
  } catch (e: any) {
    error.value = refusalMessage(e, t('contracts.list.failed', 'The contracts could not be read; try again.'))
  } finally {
    loading.value = false
  }
}
/** A taken offer is a contract of the reader's now: its page says what comes next. */
function taken(id: string) { void router.push({ name: 'guild-contract', params: { id } }) }
const go = useContractDoors(() => { void load() })
onMounted(() => { void load() })
</script>

<style scoped>
.oo { font-family: 'IBM Plex Sans', system-ui, sans-serif; max-width: 920px; margin: 0 auto; display: flex; flex-direction: column; gap: 10px; font-size: 14px; }
.oo-back, .oo-door { color: inherit; }
.oo-back { text-decoration: none; }
.oo-title { margin: 0; font-size: 1.3rem; }
.oo-note { margin: 0; color: var(--nc-text-muted, inherit); }
.oo-list { list-style: none; margin: 0; padding: 0; }
.oo-item { border-bottom: 1px solid var(--border-color, rgba(128,128,128,.2)); }
.oo-row { display: flex; justify-content: space-between; gap: 12px; width: 100%; background: transparent; border: 0; padding: 10px 6px; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.oo-row:hover { background: rgba(128,128,128,.08); }
.oo-main, .oo-money { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.oo-money { font-family: 'IBM Plex Mono', ui-monospace, monospace; align-items: flex-end; white-space: nowrap; font-variant-numeric: tabular-nums; }
.oo-name { font-weight: 600; overflow-wrap: anywhere; }
.oo-sub { font-size: .85em; color: var(--nc-text-muted, inherit); overflow-wrap: anywhere; }
.oo-whole { padding: 6px 6px 16px 14px; border-left: 2px solid var(--border-color, rgba(128,128,128,.3)); margin-bottom: 8px; }
.oo-more { align-self: flex-start; background: transparent; border: 0; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; }
</style>
