/**
 * 90-MV: settle (e2e/suite/support/ui.ts) waits for the reads a tracked page has in flight, counted from the page's first
 * request (trackRequests, the page fixture), not only for those that start after it was called. The security walk's
 * sign-in with the old password went out while POST /auth/set-new-password was still running under load, and the old
 * password still signed in (sbx-beta, V0690's console proof). Pinned on a stand-in page with its own clock: a read that
 * began before settle is waited for; an event source, a fetch answered as a stream and a read older than SETTLE_SINCE_MS
 * are not; the cap holds; an untracked page is listened to from the call, as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@playwright/test', () => ({ expect: () => undefined }))
vi.mock('../../e2e/suite/support/env', () => ({ consoleUrl: () => 'https://console.test' }))
vi.mock('../../e2e/suite/support/accounts', () => ({ passReconsent: async () => undefined }))

import { SETTLE_SINCE_MS, settle, trackRequests } from '../../e2e/suite/support/ui'

type Handler = (arg: any) => void

/** A page whose time moves only in waitForTimeout; what is scheduled happens when the clock passes it. */
class StandInPage {
  now = 1_000_000
  private handlers = new Map<string, Set<Handler>>()
  private due: Array<{ at: number; fire: () => void }> = []

  on(ev: string, fn: Handler) { if (!this.handlers.has(ev)) this.handlers.set(ev, new Set()); this.handlers.get(ev)!.add(fn) }
  off(ev: string, fn: Handler) { this.handlers.get(ev)?.delete(fn) }
  emit(ev: string, arg: any) { for (const fn of [...(this.handlers.get(ev) || [])]) fn(arg) }
  at(ms: number, fire: () => void) { this.due.push({ at: this.now + ms, fire }) }
  async waitForLoadState() { /* loaded */ }
  async waitForTimeout(ms: number) {
    const until = this.now + ms
    for (;;) {
      const next = this.due.filter((d) => d.at <= until).sort((a, b) => a.at - b.at)[0]
      if (!next) break
      this.due.splice(this.due.indexOf(next), 1)
      this.now = next.at
      next.fire()
    }
    this.now = until
  }
}

function request(type: string, path = '/api/v1/auth/set-new-password', method = 'POST') {
  return { resourceType: () => type, method: () => method, url: () => `https://console.test${path}` }
}

let page: StandInPage

beforeEach(() => {
  page = new StandInPage()
  vi.spyOn(Date, 'now').mockImplementation(() => page.now)
})
afterEach(() => { vi.restoreAllMocks() })

/** settle on the page, and how long it took on the page's clock. */
async function settled(): Promise<number> {
  const t0 = page.now
  await settle(page as any)
  return page.now - t0
}

describe('settle on a tracked page', () => {
  it('waits for a read that began before it was called', async () => {
    trackRequests(page as any)
    const set = request('xhr')
    page.emit('request', set)                       // the submit's call, under way before settle
    page.at(1_200, () => page.emit('requestfinished', set))
    const took = await settled()
    expect(took).toBeGreaterThanOrEqual(1_200 + 500)
    expect(took).toBeLessThan(1_200 + 500 + 200)
  })

  it('waits for a read that starts while it waits, and returns 500 ms after the last one lands', async () => {
    trackRequests(page as any)
    const late = request('fetch', '/api/v1/auth/me', 'GET')
    page.at(300, () => page.emit('request', late))
    page.at(900, () => page.emit('requestfailed', late))
    const took = await settled()
    expect(took).toBeGreaterThanOrEqual(900 + 500)
    expect(took).toBeLessThan(900 + 500 + 200)
  })

  it('does not wait for an event source, nor for a fetch answered as a stream once its headers came', async () => {
    trackRequests(page as any)
    page.emit('request', request('eventsource', '/api/v1/events', 'GET'))
    const stream = request('fetch', '/mcp/stream', 'GET')
    page.emit('request', stream)
    page.emit('response', { headers: () => ({ 'content-type': 'text/event-stream; charset=utf-8' }), request: () => stream })
    expect(await settled()).toBeLessThan(500 + 200)
  })

  it('does not wait for a read that began more than SETTLE_SINCE_MS before it was called', async () => {
    trackRequests(page as any)
    page.emit('request', request('xhr', '/api/v1/long-poll', 'GET'))
    await page.waitForTimeout(SETTLE_SINCE_MS + 1_000)
    expect(await settled()).toBeLessThan(500 + 200)
  })

  it('ends at its cap when a read never lands', async () => {
    trackRequests(page as any)
    page.emit('request', request('xhr', '/api/v1/slow', 'GET'))
    const took = await settled()
    expect(took).toBeGreaterThanOrEqual(10_000)
    expect(took).toBeLessThan(10_000 + 200)
  })
})

describe('settle on an untracked page', () => {
  it('listens from the call, as before: a read that began earlier is not seen', async () => {
    page.at(1_200, () => page.emit('requestfinished', request('xhr')))
    expect(await settled()).toBeLessThan(500 + 200)
  })
})
