<template>
  <!-- 90-GW: your own task's bids side by side (price, time, reputation, their words), and one question before the work is given -->
  <div class="bss" data-testid="bss-root">
    <table class="bss-table">
      <thead>
        <tr>
          <th scope="col">{{ t('guildBids.who', 'Who') }}</th>
          <th scope="col" class="num" :aria-sort="sortState('price')"><button type="button" class="bss-sort" data-testid="bss-sort-price" @click="sort = 'price'">{{ t('guildBids.price', 'Price') }}</button></th>
          <th scope="col" class="num" :aria-sort="sortState('eta')"><button type="button" class="bss-sort" data-testid="bss-sort-eta" @click="sort = 'eta'">{{ t('guildBids.doneIn', 'Done in') }}</button></th>
          <th scope="col" class="num" :aria-sort="sortState('rep')"><button type="button" class="bss-sort" data-testid="bss-sort-rep" @click="sort = 'rep'">{{ t('guildBids.reputation', 'Reputation') }}</button></th>
          <th scope="col">{{ t('guildBids.words', 'In their words') }}</th>
          <th v-if="mayAward" scope="col"><span class="sr-only">{{ t('guildBids.choose', 'Choose') }}</span></th>
        </tr>
      </thead>
      <tbody>
        <template v-for="b in ordered" :key="b.id">
          <tr class="bss-row" :data-testid="`bss-row-${b.id}`">
            <th scope="row" class="bss-who"><span class="bss-name">{{ onNetwork(name(b), b.home_root, tp) }}</span><small :data-testid="`bss-record-${b.id}`">{{ record(b) }}</small></th>
            <td class="num" :data-label="t('guildBids.price', 'Price')"><span :class="{ best: isBest('price', b) }">{{ show(b.price) }}</span><small v-if="isBest('price', b)">{{ t('guildBids.lowest', 'lowest') }}</small></td>
            <td class="num" :data-label="t('guildBids.doneIn', 'Done in')"><span :class="{ best: isBest('eta', b) }">{{ duration(b.eta_seconds) }}</span><small v-if="isBest('eta', b)">{{ t('guildBids.first', 'first') }}</small></td>
            <td class="num" :data-label="t('guildBids.reputation', 'Reputation')"><span :class="{ best: isBest('rep', b) }">{{ b.reputation ?? '—' }}</span><small v-if="isBest('rep', b)">{{ t('guildBids.highest', 'highest') }}</small><small v-else-if="b.home_registry_url">{{ t('guildBids.asTheySay', 'as they say') }}</small></td>
            <td class="bss-pitch">{{ b.pitch }}</td>
            <td v-if="mayAward" class="bss-act">
              <slot v-if="blocked?.(b)" name="blocked" :bid="b" />
              <button v-else-if="asking !== b.id" type="button" class="bss-btn" :disabled="busy" :data-testid="`bss-choose-${b.id}`" @click="asking = b.id">{{ t('guildBids.choose', 'Choose') }}</button>
            </td>
          </tr>
          <tr v-if="asking === b.id" class="bss-ask-row">
            <td :colspan="mayAward ? 6 : 5">
              <div class="bss-ask" data-testid="bss-ask">
                <p>{{ [question(b), also?.(b)].filter(Boolean).join(' ') }}</p>
                <p class="bss-doors">
                  <button type="button" class="bss-go" :disabled="busy" data-testid="bss-give" @click="give(b)">{{ tp('guildBids.giveTo', 'Give it to {name}', { name: name(b) }) }}</button>
                  <button type="button" class="bss-btn" data-testid="bss-back" @click="asking = null">{{ t('guildBids.back', 'Back') }}</button>
                </p>
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { fmt } from '@/services/cockpit/num'
import { awardQuestion } from '@/services/guild/askWords'
import { onNetwork } from '@/services/guild/otherNetwork'
import { partyLabel } from '@/services/guild/orderView'

const props = defineProps<{
  bids: any[]
  records: Record<string, any>
  /** did -> name */
  names: Record<string, string | null>
  bounty: string | number
  unit: string
  /** the task asks its bidders for a bond */
  bonded?: boolean
  mayAward: boolean
  busy: boolean
  /** a sentence after a bid's question: who does the act, where it is not the person who asks */
  also?: (b: any) => string
  /** a bid this person cannot choose here: the `blocked` slot says why, in place of the button */
  blocked?: (b: any) => boolean
}>()
const emit = defineEmits<{ (e: 'award', bidId: number): void }>()
const { t, tp } = useI18n()

type Key = 'price' | 'eta' | 'rep'
const sort = ref<Key>('rep')
const asking = ref<number | null>(null)

const show = (v: string | number) => fmt(v, 8)
const value = (k: Key, b: any): number | null => {
  const v = k === 'price' ? Number(b.price) : k === 'eta' ? Number(b.eta_seconds ?? NaN) : Number(b.reputation ?? NaN)
  return Number.isFinite(v) ? v : null
}
/* the best of each column: lowest price, first done, highest reputation; said only where the bids differ in it */
const best = computed(() => {
  const out: Record<Key, number | null> = { price: null, eta: null, rep: null }
  for (const k of ['price', 'eta', 'rep'] as Key[]) {
    const all = props.bids.map(b => value(k, b)).filter((v): v is number => v !== null)
    if (all.length < 2 || new Set(all).size < 2) continue
    out[k] = k === 'rep' ? Math.max(...all) : Math.min(...all)
  }
  return out
})
const isBest = (k: Key, b: any) => best.value[k] !== null && value(k, b) === best.value[k]
const ordered = computed(() => [...props.bids].sort((a, b) => {
  const x = value(sort.value, a), y = value(sort.value, b)
  if (x === y) return a.id - b.id
  if (x === null) return 1
  if (y === null) return -1
  return sort.value === 'rep' ? y - x : x - y
}))
const sortState = (k: Key) => (sort.value === k ? (k === 'rep' ? 'descending' : 'ascending') : undefined)

// the house's name for a party: its card's name, else a short form of its DID
const name = (b: any) => partyLabel(b.bidder_did, props.names, false, t)
function duration(s: number | null | undefined): string {
  if (!s) return '—'
  const until = new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(Date.now() + s * 1000))
  const hours = Math.round(s / 3600)
  // whole days read as days; under two days anything else reads as hours
  const days = Math.round(hours / 24)
  const length = hours < 24 || (hours < 48 && hours % 24 !== 0)
    ? (hours <= 1 ? t('guildBids.oneHour', '1 hour') : tp('guildBids.hours', '{n} hours', { n: hours }))
    : days === 1 ? t('guildBids.oneDay', '1 day') : tp('guildBids.days', '{n} days', { n: days })
  return `${length}, ${until}`
}
function record(b: any): string {
  const r = props.records[b.bidder_did]
  const jobs = Number(r?.jobs_verified || 0)
  if (!jobs) return t('guildBids.noJobs', 'no jobs yet')
  const bits = [jobs === 1 ? t('guildBids.oneJob', '1 job') : tp('guildBids.jobs', '{n} jobs', { n: jobs })]
  if (r.avg_stars != null) bits.push(tp('guildBids.stars', '{n} stars', { n: Math.round(Number(r.avg_stars) * 10) / 10 }))
  return bits.join(', ')
}

const question = (b: any): string => awardQuestion({ name: name(b), price: b.price, bounty: props.bounty, unit: props.unit, bonded: !!props.bonded,
  others: props.bids.length - 1, abroad: !!b.home_root, show }, t, tp)

function give(b: any) { asking.value = null; emit('award', b.id) }
</script>

<style scoped>
.bss { --line: rgba(var(--nc-primary-rgb, 0, 210, 210), .16); --accent: var(--nc-primary, #00d2d2); --muted: var(--nc-text-muted, #8b97a8); container-type: inline-size; }
.bss-table { width: 100%; border-collapse: collapse; }
.bss-table th, .bss-table td { padding: 10px 8px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
.bss-table thead th { font: 600 10px/1.2 'IBM Plex Mono', monospace; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.bss-table .num { text-align: right; font-variant-numeric: tabular-nums; }
.bss-table small { display: block; font-weight: 400; font-size: 12px; color: var(--muted); }
.bss-sort { background: none; border: 0; padding: 0; font: inherit; letter-spacing: inherit; text-transform: inherit; color: var(--accent); cursor: pointer; }
th[aria-sort] .bss-sort { color: inherit; }
th[aria-sort] .bss-sort::after { content: ' ▾'; }
.bss-who { font-weight: 500; }
.bss-name { display: block; overflow-wrap: anywhere; }
.best { color: var(--accent); }
.bss-pitch { max-width: 280px; overflow-wrap: anywhere; }
.bss-btn { min-height: 34px; padding: 0 14px; border: 1px solid var(--line); border-radius: 4px; background: none; color: inherit; font: inherit; cursor: pointer; }
.bss-go { min-height: 34px; padding: 0 16px; border: 0; border-radius: 4px; background: var(--accent); color: #001014; font: inherit; font-weight: 600; cursor: pointer; }
.bss-go:disabled, .bss-btn:disabled { opacity: .5; cursor: default; }
.bss-ask { padding: 2px 0 2px 14px; border-left: 2px solid var(--accent); }
.bss-ask p { margin: 4px 0 8px; }
.bss-doors { display: flex; flex-wrap: wrap; gap: 8px 12px; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
/* under 1,040 px the bidder's words stand under the row; on the phone each bid is a block with three figures */
@container (max-width: 800px) {
  .bss-table thead th:nth-child(5) { display: none; }
  .bss-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)) auto; }
  .bss-row > * { border-bottom: 0; }
  .bss-who { grid-column: 1 / -1; }
  .bss-row .num { text-align: left; }
  .bss-pitch { grid-column: 1 / -1; max-width: none; border-bottom: 1px solid var(--line); }
  .bss-act { grid-column: 1 / -1; border-bottom: 1px solid var(--line); }
  .bss-table thead { display: none; }
  .bss-row .num::before { content: attr(data-label); display: block; font: 600 10px/1.4 'IBM Plex Mono', monospace; text-transform: uppercase; color: var(--muted); }
  .bss-ask-row td { display: block; }
  .bss-table, .bss-table tbody, .bss-ask-row { display: block; }
}
</style>
