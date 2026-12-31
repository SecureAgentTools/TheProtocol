/**
 * Vitest global setup.
 *
 * `vitest.config.ts` has always referenced this file, but it did not exist —
 * which meant `npm run test:unit` could not start at all. Created 2026-08-18
 * (§BRIDGE #B1) so the grammar suite (and the pre-existing websocket suite) can
 * actually run.
 *
 * Deliberately minimal: happy-dom already supplies the DOM. Only globals that
 * jsdom/happy-dom lack and that our units touch belong here, and the two guards
 * every file needs (below): no request leaves a test, no mounted page outlives it.
 * Nothing of the app and no library a test may vi.mock is imported here: a module
 * imported by a setup file is cached and can no longer be mocked.
 */
import { afterEach } from 'vitest'
import { enableAutoUnmount } from '@vue/test-utils'

// What a test left mounted is taken down after each test: its timers, watchers and listeners would otherwise run into
// the next one. A file that shares one mounted page between its tests calls disableAutoUnmount() and says so.
enableAutoUnmount(afterEach)

// A request nobody stands in for fails at once and names its address (it used to really go out, to port 3000).
// A test that stubs fetch or XMLHttpRequest, or mocks its services, never gets here.
const noStandIn = (method: string, url: string) => `no stand-in for ${method} ${url}: stub this request in the test`
globalThis.fetch = ((input: any, init?: any) =>
  Promise.reject(new TypeError(noStandIn(init?.method || input?.method || 'GET', String(input?.url || input))))) as typeof fetch
if (typeof XMLHttpRequest === 'function') {
  const open = XMLHttpRequest.prototype.open
  const asked = new WeakMap<XMLHttpRequest, [string, string]>()
  XMLHttpRequest.prototype.open = function (this: XMLHttpRequest, ...args: any[]) {
    asked.set(this, [String(args[0]), String(args[1])])
    return (open as any).apply(this, args)
  } as typeof open
  XMLHttpRequest.prototype.send = function (this: XMLHttpRequest) {
    const [method, url] = asked.get(this) || ['GET', '?']
    queueMicrotask(() => {
      const failed: any = new Event('error')
      failed.message = noStandIn(method, url)        // axios says this as the error's message
      this.dispatchEvent(failed)
    })
  }
}

// happy-dom does not implement requestIdleCallback; several composables use it
// to defer non-critical work. A synchronous-ish shim keeps units deterministic.
if (typeof (globalThis as any).requestIdleCallback !== 'function') {
  ;(globalThis as any).requestIdleCallback = (cb: (deadline: any) => void): number =>
    setTimeout(() => cb({ didTimeout: false, timeRemaining: () => 50 }), 0) as unknown as number
  ;(globalThis as any).cancelIdleCallback = (id: number): void => clearTimeout(id)
}
