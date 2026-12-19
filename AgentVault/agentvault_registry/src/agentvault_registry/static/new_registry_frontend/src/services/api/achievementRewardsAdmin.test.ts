/** V0686 86-TR: the console's calls for the tutorial rewards: the two routes, the method of each, and what a change sends. */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a), post: (...a: unknown[]) => h.post(...a) } }))

import { achievementRewardsAdminService } from './achievementRewardsAdmin'

describe('the tutorial rewards calls', () => {
  beforeEach(() => { h.get.mockReset(); h.put.mockReset(); h.post.mockReset() })

  it('reads the list with a GET of the admin route', async () => {
    h.get.mockResolvedValue({ data: { rewards: [], max_payout: '1000', max_decimals: 4 } })
    const out = await achievementRewardsAdminService.list()
    expect(h.get).toHaveBeenCalledWith('/admin/achievement-rewards')
    expect(out.max_payout).toBe('1000')
  })

  it('sets a row with a PUT of the row\'s own path and exactly the change', async () => {
    h.put.mockResolvedValue({ data: { status: 'updated', reward: {} } })
    await achievementRewardsAdminService.set('tutorial_federation', { payout_avt: '2.5' })
    expect(h.put).toHaveBeenCalledWith('/admin/achievement-rewards/tutorial_federation', { payout_avt: '2.5' })
    expect(h.post).not.toHaveBeenCalled()
  })

  it('writes a row name that is not a plain word as one path segment', async () => {
    h.put.mockResolvedValue({ data: {} })
    await achievementRewardsAdminService.set('a/b c', { enabled: false })
    expect(h.put.mock.calls[0][0]).toBe('/admin/achievement-rewards/a%2Fb%20c')
  })
})
