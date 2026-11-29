/**
 * V0669 T2 (order gwo_d9e0ead8): a ballot's votes, in the unit of the proposal. One composable for the views that show a ballot outside the Senate's own page
 * (the Code changes list and a change's own page): the registry's mode now (public registry config), the registry's published points_per_weight (public
 * membership stats, loaded only in member mode) and the one function services/governanceQuorum.ballotFigure.
 */
import { computed, watch } from 'vue'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useMembership } from '@/composables/useMembership'
import { governanceMode } from '@/services/membership/membership'
import { ballotFigure } from '@/services/governanceQuorum'
import { appLocale } from '@/services/appLocale'

export function useBallotUnit() {
  const { config } = useRegistryConfig()
  const { stats, load } = useMembership()
  const memberMode = computed(() => governanceMode(config.value) === 'member')
  watch(memberMode, (on) => { if (on) void load() }, { immediate: true })
  /** `weightMode` is the unit the proposal's tally stored (Tally.weightMode), or null while none is stored. */
  const figure = (points: string | number | null | undefined, weightMode: 'member' | 'lock' | null | undefined): string =>
    ballotFigure(points, { tallyWeightMode: weightMode ?? null }, { memberModeNow: memberMode.value, pointsPerWeight: stats.value?.points_per_weight, locale: appLocale() })
  return { figure, memberMode }
}
