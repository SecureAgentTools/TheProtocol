import { afterEach, describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { SESSION_FREE_PAGES, hashPagePath, isSessionFreePage, restoreSessionBefore } from './sessionFreePages'

/**
 * V0683 83-DX: the console's pages a person opens from a mail without a session. The device removal's cancel link is one:
 * its tab may hold a session the remover revoked, and the page neither restores it nor sends the person to sign in. On
 * the way into such a page the router restores nothing; on the way out of it, the session it never restored is restored
 * (when the tab holds one), as on any first page.
 * BASE (a089184e7): no such list (this file cannot import it).
 */
afterEach(() => { window.location.hash = '' })

describe('the pages that need no session', () => {
  it('the device removal link page is one, whatever its query', () => {
    expect(SESSION_FREE_PAGES).toContain('/device-removal/cancel')
    expect(isSessionFreePage('/device-removal/cancel')).toBe(true)
    expect(isSessionFreePage('/device-removal/cancel?token=abc')).toBe(true)
  })

  it('no other page is (control)', () => {
    for (const p of ['/', '/mission-control', '/login', '/device-removal', '/device-removal/cancel/x', '']) {
      expect(isSessionFreePage(p), p).toBe(false)
    }
  })

  it('asked with no page, it reads the page the tab shows', () => {
    window.location.hash = '#/device-removal/cancel?token=abc'
    expect(hashPagePath()).toBe('/device-removal/cancel')
    expect(isSessionFreePage()).toBe(true)
    window.location.hash = '#/mission-control'
    expect(isSessionFreePage()).toBe(false)
  })

  it('the router restores nothing on the way in, and the session on the way out', () => {
    expect(restoreSessionBefore('/device-removal/cancel', undefined, false, true), 'a first page').toBe(false)
    expect(restoreSessionBefore('/device-removal/cancel', '/mission-control', false, true)).toBe(false)
    expect(restoreSessionBefore('/login', '/device-removal/cancel', false, false), 'the store holds no token yet').toBe(true)
    expect(restoreSessionBefore('/mission-control', '/device-removal/cancel', false, false)).toBe(true)
    expect(restoreSessionBefore('/mission-control', '/device-removal/cancel', true, true), 'already restored').toBe(false)
  })

  it('control: any other navigation keeps the old rule (a token and no user restores)', () => {
    expect(restoreSessionBefore('/mission-control', undefined, false, true)).toBe(true)
    expect(restoreSessionBefore('/mission-control', '/explore', false, false)).toBe(false)
    expect(restoreSessionBefore('/mission-control', '/explore', true, true)).toBe(false)
  })

  it("the router's guard asks it before it restores a session", () => {
    const src = readFileSync(resolve(__dirname, '../router/index.ts'), 'utf8')
    expect(src).toMatch(/if \(restoreSessionBefore\(to\.path, from\?\.path, !!authStore\.user, !!authStore\.token\)\) \{\n[^\n]*\n\s*await authStore\.initializeAuth\(\)/)
  })
})
