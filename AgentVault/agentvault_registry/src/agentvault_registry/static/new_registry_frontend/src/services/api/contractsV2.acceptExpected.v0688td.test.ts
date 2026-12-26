import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0688 88-TD part 4: a provider's accept can be refused with a 403 that is an answer (no reputation bond). The door that
 * draws the sentence says so in the call, so the client's global handler raises no "Access Denied: you do not have
 * permission" notice beside it. A caller that says nothing keeps the call exactly as it was.
 */
const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { get: vi.fn(), post: h.post, patch: vi.fn() } }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => ({}) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ agentToken: 'agent-jwt', activeAgent: null }) }))

import { contractsV2Api } from './contractsV2'

describe('accept says which statuses are an answer', () => {
  beforeEach(() => { h.post.mockReset().mockResolvedValue({ data: { id: 'ctr_1' } }) })

  it('a caller that names 403 as an answer: the call carries it, with the agent\'s own token still on it', async () => {
    await contractsV2Api.accept('ctr_1', { expectedStatuses: [403] })
    expect(h.post).toHaveBeenCalledTimes(1)
    const [url, body, config] = h.post.mock.calls[0]
    expect(url).toBe('/contracts/v2/ctr_1/accept')
    expect(body).toEqual({})
    expect(config.expectedStatuses).toEqual([403])
    expect(config.headers.Authorization).toBe('Bearer agent-jwt')
  })

  it('a caller that says nothing sends the call as before', async () => {
    await contractsV2Api.accept('ctr_1')
    const config = h.post.mock.calls[0][2]
    expect(config.expectedStatuses).toBeUndefined()
    expect(config.headers.Authorization).toBe('Bearer agent-jwt')
  })
})
