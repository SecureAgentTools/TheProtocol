import { describe, it, expect, vi, beforeEach } from 'vitest'

/**
 * V0685 85-B3: the partners page's two calls. The read asks the admin route and always hands the view a list of treaties
 * (an answer without one reads as none, never as a crash); the withdrawal posts the trust domain, the reason and whether
 * it is the emergency sever, and returns the answer as the API gave it.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('./client', () => ({ apiClient: { get: h.get, post: h.post } }))

import { partnerTreatyApi } from './partnerTreaty'

beforeEach(() => { h.get.mockReset(); h.post.mockReset() })

describe('partnerTreatyApi.status', () => {
  it('reads the partners route and keeps the treaties it answers', async () => {
    const opt = { trust_domain: 'beta.example', treaty: 'active', frames: [] }
    h.get.mockResolvedValue({ data: { roots: [], opt_ins: [opt], fx_window_hours: 24 } })
    const out = await partnerTreatyApi.status()
    expect(h.get).toHaveBeenCalledWith('/admin/federation/partners')
    expect(out.opt_ins).toEqual([opt])
    expect(out.fx_window_hours).toBe(24)
  })

  it('an answer without a list of treaties reads as none', async () => {
    for (const data of [{ roots: [] }, { roots: [], opt_ins: null }, { roots: [], opt_ins: { trust_domain: 'x' } }]) {
      h.get.mockResolvedValue({ data })
      expect((await partnerTreatyApi.status()).opt_ins).toEqual([])
    }
  })
})

describe('partnerTreatyApi.withdraw', () => {
  it('posts the trust domain, the reason and the emergency flag, and returns the answer', async () => {
    h.post.mockResolvedValue({ data: { trust_domain: 'beta.example', treaty: 'draining', teg_stop: { asked: true, ok: true } } })
    const out = await partnerTreatyApi.withdraw('beta.example', 'their audit lapsed', false)
    expect(out.treaty).toBe('draining')
    expect(h.post).toHaveBeenCalledWith('/admin/federation/partners/withdraw',
      { trust_domain: 'beta.example', reason: 'their audit lapsed', emergency: false })
    h.post.mockResolvedValue({ data: { trust_domain: 'beta.example', treaty: 'severed' } })
    await partnerTreatyApi.withdraw('beta.example', '', true)
    expect(h.post).toHaveBeenLastCalledWith('/admin/federation/partners/withdraw',
      { trust_domain: 'beta.example', reason: '', emergency: true })
  })
})
