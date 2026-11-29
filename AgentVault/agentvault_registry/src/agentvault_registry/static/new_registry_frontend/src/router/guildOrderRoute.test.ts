import { describe, it, expect } from 'vitest'
import router from './index'

// V0669 T14 (order gwo_4edace53): the desktop page of one Guild order. The board is public (a read needs no sign-in); the doors on the page are the signed-in agent's.
describe('the Guild order page route', () => {
  it('/guild/orders/:id resolves to the page with the id as its param', () => {
    const r = router.resolve('/guild/orders/gwo_abc123')
    expect(r.name).toBe('guild-order')
    expect(r.params.id).toBe('gwo_abc123')
  })
  it('is public to read, as the board is (the doors check the signed-in agent)', () => {
    const r = router.resolve('/guild/orders/gwo_abc123')
    expect(r.meta.requiresAuth).toBe(false)
    expect(r.meta.allowAnonymous).toBe(true)
  })
  it('the board and its ?order= link stay as they were (controls)', () => {
    expect(router.resolve('/guild').name).toBe('guild')
    expect(router.resolve('/guild?order=gwo_abc').name).toBe('guild')
  })
})
