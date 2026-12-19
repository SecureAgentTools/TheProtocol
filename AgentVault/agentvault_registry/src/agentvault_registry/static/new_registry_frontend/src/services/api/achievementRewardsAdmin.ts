/**
 * services/api/achievementRewardsAdmin.ts — the tutorial rewards a frame's admin can set (V0686 86-TR).
 *
 * Backend (routers/admin_achievement_rewards.py), the registry that serves this console, a frame and an operator alike:
 *   GET /admin/achievement-rewards                      the tutorial rows with their payout and switch
 *   PUT /admin/achievement-rewards/{achievement_type}   set a row's payout and/or its switch
 *
 * Auth: the admin_treasury flag (or is_admin). Every row pays 0 until an admin sets it. Nothing here pays anyone:
 * POST /achievements/record does, once per account and achievement, through the funding waterfall.
 */
import { apiClient } from './client'

export interface TutorialReward {
  achievement_type: string
  achievement_name: string
  description: string | null
  payout_avt: number
  enabled: boolean
}

export interface TutorialRewardList {
  rewards: TutorialReward[]
  /** the most a row may pay, a decimal string */
  max_payout: string
  /** the most decimal places an amount may have */
  max_decimals: number
}

export interface TutorialRewardChange {
  payout_avt?: string
  enabled?: boolean
}

export interface TutorialRewardSet {
  status: 'updated' | 'unchanged'
  reward: TutorialReward
  previous?: TutorialReward
}

/**
 * An amount as typed: '' is not an amount; a plain decimal (no sign, no exponent) of at most `maxDecimals` places and at most
 * `max`. Returns null when it is fine, otherwise the sentence to show beside the field. The route enforces the same bounds.
 */
export function amountProblem(text: string, max: string, maxDecimals: number): string | null {
  const s = (text ?? '').trim()
  if (s === '') return 'Enter an amount (0 pays nothing).'
  if (!/^\d+(\.\d+)?$/.test(s)) return 'An amount is a plain number, 0 or more (no sign, no exponent).'
  const places = (s.split('.')[1] || '').length
  if (places > maxDecimals) return `At most ${maxDecimals} decimal places.`
  if (Number(s) > Number(max)) return `At most ${max}.`
  return null
}

export const achievementRewardsAdminService = {
  async list(): Promise<TutorialRewardList> {
    const { data } = await apiClient.get<TutorialRewardList>('/admin/achievement-rewards')
    return data
  },
  async set(achievementType: string, change: TutorialRewardChange): Promise<TutorialRewardSet> {
    const { data } = await apiClient.put<TutorialRewardSet>(`/admin/achievement-rewards/${encodeURIComponent(achievementType)}`, change)
    return data
  },
}
