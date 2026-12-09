import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import * as pages from './sessionFreePages'

/**
 * V0683 83-DY: a page a person opens from a mail without a session (the device removal's cancel link) is never sent to the
 * forced password change: an account whose password must change (an admin reset it, say) can still cancel a removal from
 * its mail. Every other page is, while the flag is set and a session is held, as before. The router asks this one
 * function, before that redirect.
 * BASE (39efdda7c): no such function (this file finds none); the router sent the link page to the password change.
 */
const forced = (pages as Record<string, any>).forcedPasswordChange as
  ((toName: unknown, toPath: string, isAuthenticated: boolean, mustChange: boolean) => boolean) | undefined

describe('the forced password change and the pages that need no session', () => {
  it('the device removal link page is never sent to it', () => {
    expect(typeof forced).toBe('function')
    expect(forced!('device-removal-cancel', '/device-removal/cancel', true, true)).toBe(false)
  })

  it('control: any other page is, while the flag is set and a session is held', () => {
    expect(typeof forced).toBe('function')
    expect(forced!('dashboard', '/dashboard', true, true)).toBe(true)
    expect(forced!('pocket', '/pocket/approvals', true, true)).toBe(true)
    expect(forced!('dashboard', '/dashboard', false, true), 'no session').toBe(false)
    expect(forced!('dashboard', '/dashboard', true, false), 'no flag').toBe(false)
    expect(forced!('force-password-change', '/force-password-change', true, true), 'its own page').toBe(false)
    expect(forced!('login', '/login', true, true), 'the sign-in page').toBe(false)
  })

  it('the router asks it for that redirect', () => {
    const router = readFileSync(resolve(__dirname, '../router/index.ts'), 'utf8')
    const at = router.indexOf("return next({ name: 'force-password-change', replace: true })")
    expect(at).toBeGreaterThan(0)
    const condition = router.slice(Math.max(0, at - 400), at)
    expect(condition).toMatch(/forcedPasswordChange\(\s*to\.name,\s*to\.path,\s*authStore\.isAuthenticated,\s*authStore\.mustChangePassword\s*\)/)
  })
})
