import { describe, it, expect, vi, beforeEach } from 'vitest'

/**
 * V0684 83-PF: the owner rail (GET /phone/sessions/mine, read with the agent's own credentials) answers 403 for an agent
 * that is suspended or revoked; the caller says that in place (PocketApprovals.panicFrozen.test.ts), so the request names
 * 403 as an answer and the client shows no global "Access Denied" notice beside it. BASE (fe0bba062): no expected status.
 */
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))
import { apiClient } from '@/services/api/client'
import { phoneFabricApi } from './phoneFabric'

const get = apiClient.get as any
beforeEach(() => { get.mockReset().mockResolvedValue({ data: { sessions: [], total: 0 } }) })

describe('the phone rails and the statuses they expect', () => {
  it('the owner rail expects a 403 as an answer', async () => {
    await phoneFabricApi.mySessions()
    expect(get).toHaveBeenCalledWith('/phone/sessions/mine', expect.objectContaining({ expectedStatuses: [403] }))
  })

  it('control: the admin oversight read is asked as before', async () => {
    await phoneFabricApi.sessions()
    expect(get).toHaveBeenCalledWith('/admin/phone/sessions')
  })
})
