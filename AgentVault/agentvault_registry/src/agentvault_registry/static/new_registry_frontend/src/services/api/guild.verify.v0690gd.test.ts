import { describe, it, expect, vi, beforeEach } from 'vitest'

const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { post: h.post } }))

import { guildApi } from './guild'

/** 90-GD: no stars are set for anybody. What goes over the wire is the JSON of the body, where an unset star is absent. */
beforeEach(() => { h.post.mockReset(); h.post.mockResolvedValue({ data: { ok: true } }) })

const sent = () => JSON.parse(JSON.stringify(h.post.mock.calls[0]![1]))

describe('guildApi.verify', () => {
  it('an accept without stars sends none', async () => {
    await guildApi.verify('gwo_1', true)
    expect(h.post.mock.calls[0]![0]).toBe('/guild/orders/gwo_1/verify')
    expect(sent()).toEqual({ accept: true })
  })

  it('stars and a reason that are given are sent', async () => {
    await guildApi.verify('gwo_1', false, 2, 'the file is missing')
    expect(sent()).toEqual({ accept: false, stars: 2, feedback: 'the file is missing' })
  })
})
