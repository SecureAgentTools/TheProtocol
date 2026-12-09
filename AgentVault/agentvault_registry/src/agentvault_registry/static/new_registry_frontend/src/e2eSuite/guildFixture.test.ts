/**
 * V0681 80-FT: the console suite's fixture tag and the cleanup 21-guild runs after a failed test (e2e/suite/support/guildFixture.ts).
 * The cleanup cancels only an order that is still open, finds a run's order by its title among the account's own orders (never the
 * board, which a tagged order is not on), and never throws: a cleanup cannot fail the run it tidies.
 */
import { describe, expect, it } from 'vitest'
import { FIXTURE_TAGS, boardLeavesFixturesOut, cancelIfOpen } from '../../e2e/suite/support/guildFixture'

function fakeApi(order: { id: string; title: string; status: string } | null, opts: { cancelStatus?: number; throws?: boolean } = {}) {
  const calls: string[] = []
  const api = {
    async json(method: string, path: string, _o: any) {
      calls.push(`${method} ${path}`)
      if (opts.throws) throw new Error('the registry is unreachable')
      if (path.startsWith('/api/v1/guild/owned')) return { status: 200, body: { orders: order ? [{ id: order.id, title: order.title }] : [] } }
      if (method === 'GET' && order && path === `/api/v1/guild/orders/${order.id}`) return { status: 200, body: { order: { status: order.status } } }
      if (method === 'POST' && order && path === `/api/v1/guild/orders/${order.id}/cancel`) return { status: opts.cancelStatus ?? 200, body: {} }
      return { status: 404, body: {} }
    },
  }
  return { api, calls }
}
const who = { devToken: 'dev', agentToken: 'agent' }

describe('the console suite\'s Guild fixture (80-FT)', () => {
  it('tags with the router\'s marker, from the release that serves it', () => {
    expect(FIXTURE_TAGS).toEqual(['fixture:console-suite'])
    expect([0, 680, 681, 700].map(boardLeavesFixturesOut)).toEqual([false, false, true, true])
  })

  it('cancels an order a failed run left open', async () => {
    const { api, calls } = fakeApi({ id: 'gwo_open', title: 'task-1', status: 'open' })
    expect(await cancelIfOpen(api, { oid: 'gwo_open', title: 'task-1', ...who })).toMatch(/^cancelled the open order gwo_open/)
    expect(calls).toEqual(['GET /api/v1/guild/orders/gwo_open', 'POST /api/v1/guild/orders/gwo_open/cancel'])
  })

  it('finds the order by its title among the account\'s own when the run never learned its id', async () => {
    const { api, calls } = fakeApi({ id: 'gwo_late', title: 'task-2', status: 'open' })
    expect(await cancelIfOpen(api, { oid: '', title: 'task-2', ...who })).toMatch(/^cancelled the open order gwo_late/)
    expect(calls[0]).toBe('GET /api/v1/guild/owned?limit=200')
    expect(calls.some((c) => c.includes('status_filter'))).toBe(false)          // never the board's list
  })

  it('leaves a settled, awarded or cancelled order alone, and says so', async () => {
    for (const status of ['settled', 'awarded', 'cancelled']) {
      const { api, calls } = fakeApi({ id: 'gwo_x', title: 't', status })
      expect(await cancelIfOpen(api, { oid: 'gwo_x', title: 't', ...who })).toBe(`the order is ${status}: nothing to cancel`)
      expect(calls.filter((c) => c.startsWith('POST'))).toEqual([])
    }
  })

  it('says what it could not do, and never throws', async () => {
    expect(await cancelIfOpen(fakeApi(null).api, { oid: '', title: 'none', ...who })).toBe('no order of this run was found: nothing to cancel')
    expect(await cancelIfOpen(fakeApi({ id: 'gwo_y', title: 't', status: 'open' }, { cancelStatus: 409 }).api, { oid: 'gwo_y', title: 't', ...who }))
      .toBe('the cancel of gwo_y answered 409')
    expect(await cancelIfOpen(fakeApi(null, { throws: true }).api, { oid: 'gwo_z', title: 't', ...who }))
      .toMatch(/^the cleanup could not run: the registry is unreachable/)
  })
})
