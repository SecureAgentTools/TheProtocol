<template>
  <section class="trp" data-testid="trp-root">
    <div class="trp-notice" data-testid="trp-browser-report" role="note">
      <strong>{{ t('tutorialRewardsPanel.noticeTitle', 'A finished tutorial is the browser\'s report') }}</strong>
      {{ t('tutorialRewardsPanel.noticeBody', 'The console sends it to POST /achievements/record when a person finishes a track, and the registry does not check it. An amount above 0 is therefore paid once per account to whoever records it. Where registration is open, any amount above 0 is a faucet: each account can collect it once. Each frame decides, so every row pays 0 until you set it.') }}
    </div>
    <p class="trp-lede" data-testid="trp-path">
      {{ t('tutorialRewardsPanel.path', 'A payout keeps the one path it has: once per account and achievement, to an agent the person owns, through the funding waterfall. A track finished while its amount was 0 stays pending; raising the amount makes that record claimable, once, at the amount set then.') }}
    </p>

    <div v-if="loading && !list" class="trp-center" data-testid="trp-loading">{{ t('tutorialRewardsPanel.loading', 'Loading the tutorial grants…') }}</div>
    <div v-else-if="error && !list" class="trp-center" data-testid="trp-error">
      <p class="trp-error">{{ error }}</p>
      <button type="button" class="trp-btn" data-testid="trp-retry" @click="load">{{ t('tutorialRewardsPanel.retry', 'Retry') }}</button>
    </div>
    <template v-else-if="list">
      <p class="trp-bounds" data-testid="trp-bounds">
        {{ tp('tutorialRewardsPanel.bounds', 'An amount is in {unit}, from 0 to {max}, with at most {places} decimal places. 0 pays nothing.', { unit: currencyCode, max: list.max_payout, places: list.max_decimals }) }}
      </p>
      <table class="trp-table">
        <thead>
          <tr>
            <th scope="col">{{ t('tutorialRewardsPanel.colReward', 'Grant') }}</th>
            <th scope="col">{{ tp('tutorialRewardsPanel.colAmount', 'Amount ({unit})', { unit: currencyCode }) }}</th>
            <th scope="col">{{ t('tutorialRewardsPanel.colEnabled', 'Switched on') }}</th>
            <th scope="col"><span class="sr-only">{{ t('tutorialRewardsPanel.colSave', 'Save') }}</span></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in ordered" :key="row.achievement_type" :data-testid="`trp-row-${row.achievement_type}`">
            <td>
              <div class="trp-name">{{ row.achievement_name }}</div>
              <code class="trp-type">{{ row.achievement_type }}</code>
            </td>
            <td>
              <input
                v-model="drafts[row.achievement_type].amount"
                type="text"
                inputmode="decimal"
                autocomplete="off"
                class="trp-input"
                :class="{ 'trp-input--bad': problem(row.achievement_type) }"
                :aria-label="`${row.achievement_name}: ${t('tutorialRewardsPanel.amountLabel', 'amount')}`"
                :data-testid="`trp-amount-${row.achievement_type}`"
              />
              <div v-if="problem(row.achievement_type)" class="trp-problem" :data-testid="`trp-problem-${row.achievement_type}`">{{ problem(row.achievement_type) }}</div>
            </td>
            <td>
              <input
                v-model="drafts[row.achievement_type].enabled"
                type="checkbox"
                :aria-label="`${row.achievement_name}: ${t('tutorialRewardsPanel.colEnabled', 'Switched on')}`"
                :data-testid="`trp-enabled-${row.achievement_type}`"
              />
            </td>
            <td>
              <button
                type="button"
                class="trp-btn trp-btn--primary"
                :disabled="!canSave(row.achievement_type)"
                :data-testid="`trp-save-${row.achievement_type}`"
                @click="save(row.achievement_type)"
              >{{ busy === row.achievement_type ? t('tutorialRewardsPanel.saving', 'Saving…') : t('tutorialRewardsPanel.save', 'Save') }}</button>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </section>
</template>

<script setup lang="ts">
/**
 * V0686 86-TR: the tutorial rewards of THIS registry (the one that serves this console), read and set by an admin holding the
 * treasury flag. The amounts are what POST /achievements/record and /achievements/claim-pending read; nothing here pays.
 * Every row pays 0 until it is set, and the notice above the table says what a set amount means.
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useCurrency } from '@/composables/useCurrency'
import { useUIStore } from '@/stores/ui'
import {
  achievementRewardsAdminService, amountProblem,
  type TutorialReward, type TutorialRewardChange, type TutorialRewardList,
} from '@/services/api/achievementRewardsAdmin'

const { t, tp } = useI18n()
const { localCurrency } = useCurrency()
const uiStore = useUIStore()

const currencyCode = computed(() => String(localCurrency.value || 'units'))
const list = ref<TutorialRewardList | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const busy = ref<string | null>(null)
const drafts = reactive<Record<string, { amount: string, enabled: boolean }>>({})

const ALL = 'all_tutorials_complete'
/** finishing every track first, then the tracks by name */
const ordered = computed<TutorialReward[]>(() => {
  const rows = [...(list.value?.rewards || [])]
  return rows.sort((a, b) => (a.achievement_type === ALL ? -1 : b.achievement_type === ALL ? 1 : a.achievement_name.localeCompare(b.achievement_name)))
})

function shown(n: number): string {
  return String(n)
}
function seed(row: TutorialReward) {
  drafts[row.achievement_type] = { amount: shown(row.payout_avt), enabled: row.enabled }
}
function rowOf(type: string): TutorialReward | undefined {
  return list.value?.rewards.find((r) => r.achievement_type === type)
}
function problem(type: string): string | null {
  const d = drafts[type]
  if (!d || !list.value) return null
  return amountProblem(d.amount, list.value.max_payout, list.value.max_decimals)
}
function changeOf(type: string): TutorialRewardChange {
  const row = rowOf(type)
  const d = drafts[type]
  const change: TutorialRewardChange = {}
  if (!row || !d) return change
  if (d.amount.trim() !== shown(row.payout_avt)) change.payout_avt = d.amount.trim()
  if (d.enabled !== row.enabled) change.enabled = d.enabled
  return change
}
function canSave(type: string): boolean {
  return busy.value === null && !problem(type) && Object.keys(changeOf(type)).length > 0
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const out = await achievementRewardsAdminService.list()
    list.value = out
    for (const r of out.rewards) seed(r)
  } catch (e: any) {
    error.value = e?.response?.data?.detail || e?.message || t('tutorialRewardsPanel.loadFailed', 'The tutorial grants could not be read.')
  } finally {
    loading.value = false
  }
}

async function save(type: string) {
  if (!canSave(type) || !list.value) return
  const change = changeOf(type)
  busy.value = type
  try {
    const out = await achievementRewardsAdminService.set(type, change)
    const i = list.value.rewards.findIndex((r) => r.achievement_type === type)
    if (i >= 0) list.value.rewards[i] = out.reward
    seed(out.reward)
    uiStore.showSuccess?.(t('tutorialRewardsPanel.savedTitle', 'Tutorial grant'), out.status === 'unchanged'
      ? t('tutorialRewardsPanel.unchanged', 'Nothing changed.')
      : tp('tutorialRewardsPanel.saved', '{name} now pays {amount}.', { name: out.reward.achievement_name, amount: shown(out.reward.payout_avt) }))
  } catch (e: any) {
    uiStore.showError?.(t('tutorialRewardsPanel.savedTitle', 'Tutorial grant'),
      e?.response?.data?.detail || e?.message || t('tutorialRewardsPanel.saveFailed', 'The change was not made.'))
  } finally {
    busy.value = null
  }
}

onMounted(load)
</script>

<style scoped>
.trp { display: flex; flex-direction: column; gap: 0.75rem; }
.trp-notice { border: 1px solid rgba(245, 158, 11, 0.35); background: rgba(245, 158, 11, 0.07); color: #fcd34d; border-radius: 0.5rem; padding: 0.75rem 1rem; font-size: 0.8rem; line-height: 1.45; }
.trp-lede, .trp-bounds { color: #9ca3af; font-size: 0.78rem; line-height: 1.45; margin: 0; }
.trp-center { text-align: center; padding: 2rem 0; color: #9ca3af; }
.trp-error { color: #f87171; margin-bottom: 0.5rem; }
.trp-table { width: 100%; border-collapse: collapse; font-size: 0.8rem; }
.trp-table th { text-align: left; color: #9ca3af; font-weight: 600; padding: 0.4rem 0.5rem; border-bottom: 1px solid rgba(255, 255, 255, 0.08); }
.trp-table td { padding: 0.45rem 0.5rem; border-bottom: 1px solid rgba(255, 255, 255, 0.05); vertical-align: top; }
.trp-name { color: #e5e7eb; font-weight: 600; }
.trp-type { color: #6b7280; font-size: 0.7rem; }
.trp-input { width: 9rem; background: rgba(0, 0, 0, 0.35); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 0.375rem; color: #e5e7eb; padding: 0.3rem 0.5rem; font-family: ui-monospace, monospace; }
.trp-input--bad { border-color: #f87171; }
.trp-problem { color: #f87171; font-size: 0.7rem; margin-top: 0.2rem; max-width: 16rem; }
.trp-btn { border: 1px solid rgba(255, 255, 255, 0.2); background: transparent; color: #e5e7eb; border-radius: 0.375rem; padding: 0.3rem 0.75rem; cursor: pointer; }
.trp-btn--primary { border-color: rgba(34, 211, 238, 0.5); color: #67e8f9; }
.trp-btn:disabled { opacity: 0.4; cursor: not-allowed; }
</style>
