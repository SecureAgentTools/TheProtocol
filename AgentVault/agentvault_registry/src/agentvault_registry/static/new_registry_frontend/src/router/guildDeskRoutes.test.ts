import { describe, expect, it } from 'vitest'
import router from './index'

// V0677 77-W2a (design 6): the work desk's tabs are addresses, and the old addresses keep landing on their row.
describe('the work desk routes', () => {
  it('each tab other than the Board is its own address, signed in', () => {
    for (const tab of ['my-work', 'my-orders', 'contracts', 'settled', 'all']) {
      const r = router.resolve(`/guild/${tab}`)
      expect(r.name).toBe('guild-tab')
      expect(r.params.tab).toBe(tab)
      expect(r.meta.requiresAuth).toBe(true)
    }
    expect(router.resolve('/guild/nothing-of-the-kind').name).not.toBe('guild-tab')
  })
  it('the board, its ?order= link and the order page stay as they were (controls)', () => {
    expect(router.resolve('/guild').name).toBe('guild')
    expect(router.resolve('/guild?order=gwo_abc').query.order).toBe('gwo_abc')
    expect(router.resolve('/guild/orders/gwo_abc').name).toBe('guild-order')
  })
  it("/contracts lands on the Contracts tab (V0677 77-W4: the legacy grid is retired), a contract named on its row", () => {
    const rec: any = router.getRoutes().find((r) => r.name === 'contracts')
    expect(rec.components?.default).toBeUndefined()                         // no page of its own any more
    expect(rec.redirect({ query: { ref: 'ctr_1', x: 'y' }, hash: '' })).toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { x: 'y', item: 'ctr_1' }, hash: '' })
    expect(rec.redirect({ query: {}, hash: '#contract-7' })).toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: { item: '7' }, hash: '' })
    expect(rec.redirect({ query: {}, hash: '' })).toEqual({ name: 'guild-tab', params: { tab: 'contracts' }, query: {}, hash: '' })
  })
})
