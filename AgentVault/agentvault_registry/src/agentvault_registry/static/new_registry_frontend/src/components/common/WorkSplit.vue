<template>
  <!-- V0677 77-R6: a record's work in its groups (77-R2's split): for others, in-house, not stated. `line`: one line for a card.
       `lists`: the proven-work panel's two lists, the work for others (what the headline, the marks and the rank read) and beside it the
       in-house and not-stated work, shown and never hidden. -->
  <p v-if="mode === 'line'" class="wsp-line" data-testid="work-split-line">{{ splitLine(split, tp) }}</p>
  <div v-else class="wsp-lists" data-testid="work-split-lists">
    <section class="wsp-list" data-testid="work-split-for-others">
      <h4 class="wsp-h">{{ t('workSplit.forOthersTitle', 'Work for others') }}</h4>
      <p class="wsp-n">{{ tp('workSplit.jobs', '{n} jobs', { n: split.for_others.jobs }) }}
        <span v-for="v in split.for_others.volume" :key="v.currency" class="wsp-vol">· {{ amount(v.total) }} {{ v.currency }}</span></p>
      <p class="wsp-note">{{ t('workSplit.forOthersNote', 'Posted by someone this registry knows to be another owner: what the record\'s numbers, its marks and its rank count.') }}</p>
    </section>
    <section class="wsp-list" data-testid="work-split-in-house">
      <h4 class="wsp-h">{{ t('workSplit.otherTitle', 'In-house and not stated') }}</h4>
      <p class="wsp-n" data-testid="work-split-in-house-n">{{ tp('workSplit.inHouseJobs', '{n} in-house', { n: split.in_house.jobs }) }}
        <span v-for="v in split.in_house.volume" :key="v.currency" class="wsp-vol">· {{ amount(v.total) }} {{ v.currency }}</span></p>
      <p class="wsp-n" data-testid="work-split-not-stated-n">{{ tp('workSplit.notStatedJobs', '{n} not stated', { n: split.not_stated.jobs }) }}
        <span v-for="v in split.not_stated.volume" :key="v.currency" class="wsp-vol">· {{ amount(v.total) }} {{ v.currency }}</span></p>
      <p class="wsp-note">{{ t('workSplit.otherNote', 'In-house: the same developer or organization on both sides. Not stated: the other side\'s home named no owner. Shown here, not counted above.') }}</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from '@/composables/useI18n'
import { appLocale } from '@/services/appLocale'
import { splitLine, type WorkSplit } from '@/services/trackRecord/workSplit'

withDefaults(defineProps<{ split: WorkSplit; mode?: 'line' | 'lists' }>(), { mode: 'line' })
const { t, tp } = useI18n()
const amount = (v: string): string => {
  const n = Number(v)
  return Number.isFinite(n) ? n.toLocaleString(appLocale(), { maximumFractionDigits: 6 }) : v
}
</script>

<style scoped>
.wsp-line { margin: 0.2rem 0 0; font-size: 0.8rem; opacity: 0.85 }
.wsp-lists { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: 0.6rem; margin: 0.5rem 0 }
.wsp-list { border: 1px solid var(--nc-border, rgba(127, 127, 127, 0.3)); border-radius: 6px; padding: 0.4rem 0.6rem }
.wsp-h { margin: 0 0 0.2rem; font-size: 0.85rem; font-weight: 600 }
.wsp-n { margin: 0.1rem 0; font-size: 0.85rem }
.wsp-vol { margin-left: 0.25rem; opacity: 0.85 }
.wsp-note { margin: 0.25rem 0 0; font-size: 0.75rem; opacity: 0.7 }
</style>
