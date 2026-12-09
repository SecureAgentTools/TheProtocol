import { describe, expect, it, vi } from 'vitest'

/**
 * V0683 83-DW: the notice mail's cancel link calls the registry with the link's token in the request's body (an
 * address lands in access logs), and declares the 404 of a spent link as an answer the page reads, not an alarm.
 * BASE (4b8942a6a): no such call. V0683 83-DY: the 429 of too many tries is the page's to say too, without the
 * client's own rate notice.
 */
const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => ({}) }))
vi.mock('./client', () => ({ apiClient: { get: vi.fn(), post: h.post, put: vi.fn() } }))

import { liabilityApi } from './liability'

describe("the cancel link's call", () => {
  it('posts the token in the body, never in the address, and expects a spent link\'s 404 and a quiet 429', async () => {
    h.post.mockResolvedValue({ data: { ok: true, cancelled: true, devices: ['Phone A'] } })
    const res = await liabilityApi.cancelDeviceRemovalWithLink('tok_abcdefghijklmnopqrstuvwxyz')
    expect(res).toEqual({ ok: true, cancelled: true, devices: ['Phone A'] })
    const [url, body, cfg] = h.post.mock.calls[0]
    expect(url).toBe('/liability/device-removals/cancel-with-link')
    expect(url).not.toContain('tok_')
    expect(body).toEqual({ token: 'tok_abcdefghijklmnopqrstuvwxyz' })
    expect(cfg?.expectedStatuses).toEqual([404, 429])
    expect(cfg?.quietRateLimit).toBe(true)
  })
})
