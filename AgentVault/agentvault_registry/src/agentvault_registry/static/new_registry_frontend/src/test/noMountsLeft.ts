/**
 * V0686 86-VF: what a test mounts keeps running until it is unmounted. Its timers fire and its async children load while a
 * later test, or no test, is current, and what goes wrong then is reported for the whole run without a test's name (the
 * landing hero loads its globe 800 ms after it mounts). With requireNoMountsLeft(afterEach) the test that left a mount
 * behind fails by name instead, and the next test starts clean.
 */
import { config } from '@vue/test-utils'
import { expect } from 'vitest'
import type { App } from 'vue'

/** Follows every app the test utils create in this file from now on, through a helper or a direct mount(). The function it
 *  returns unmounts the ones that are still mounted and says how many there were. */
export function trackMounts(): () => number {
  const mounted = new Set<App>()
  config.global.plugins.push({
    install(app: App) {
      mounted.add(app)
      app.onUnmount(() => { mounted.delete(app) })
    },
  })
  return () => {
    const left = [...mounted]
    for (const app of left) app.unmount()
    return left.length
  }
}

/** Call it above the file's own afterEach: after hooks run last registered first, so this one reads what that one left. */
export function requireNoMountsLeft(hook: (check: () => void) => void): void {
  const unmountLeft = trackMounts()
  hook(() => {
    expect(unmountLeft(), 'mounts this test left behind (their timers and async children would run after it)').toBe(0)
  })
}
