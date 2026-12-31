<!-- V0691 91-CH: what was asked, round by round, and how each was answered. On the order's page and for those who rule. -->
<template>
  <ol class="rnd" data-testid="rounds">
    <li v-for="r in rows" :key="`${r.part}-${r.round}`" data-testid="round-row">
      <div class="rnd-head">
        <span>{{ head(r) }}</span>
        <span class="rnd-word" data-testid="round-word">{{ word(r) }}</span>
      </div>
      <p class="rnd-words">{{ r.words }}</p>
    </li>
  </ol>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { roundWord, type RoundRow } from '@/services/guild/rounds'

const props = defineProps<{ rows: RoundRow[]; /** the rows are of a contract: each names its part */ parts?: boolean }>()
const { t, tp } = useI18n()
const day = (iso: string) => new Intl.DateTimeFormat(appLocale(), { day: 'numeric', month: 'short' }).format(new Date(iso))
function head(r: RoundRow): string {
  const said = tp('guildOrderPage.roundHead', 'Round {n}, until {date}', { n: r.round, date: day(r.until) })
  return props.parts ? `${tp('guildOrderPage.roundPart', 'Part {n}', { n: r.part })}: ${said}` : said
}
function word(r: RoundRow): string {
  switch (roundWord(r)) {
    case 'handed_in': return t('guildOrderPage.wordHandedIn', 'handed in again')
    case 'stays': return t('guildOrderPage.wordStays', 'they said it stays')
    case 'accepted': return t('guildOrderPage.wordAccepted', 'accepted')
    case 'disputed': return t('guildOrderPage.wordDisputed', 'in dispute')
    case 'open': return t('guildOrderPage.wordOpen', 'open')
    default: return tp('guildOrderPage.wordUnanswered', 'no answer by {date}', { date: day(r.until) })
  }
}
</script>

<style scoped>
.rnd { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.rnd-head { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; font-size: .9rem; }
.rnd-word { opacity: .7; }
.rnd-words { margin: 4px 0 0; padding: 8px 12px; white-space: pre-wrap; overflow-wrap: anywhere; border: 1px solid rgba(128, 128, 128, .3); border-radius: 6px; }
</style>
