import { describe, expect, it } from 'vitest'

// V0675 75-RO: the console's pre-send guard reads the registry's route rule, which names the regulator routes 'regulator'
// (security.require_admin_flag_any("admin_regulator", "admin_platform")). It sends an official's call and a platform admin's, and refuses a
// member's and a holder of another flag; the narrow flag sends no platform call. RED before: there was no 'regulator' rule.
import { adminFlagsFor, mayCall } from './adminGuard'

describe("the admin guard and the regulator officials' flag", () => {
  it('reads the regulator routes as needing the regulator flag', () => {
    expect(adminFlagsFor('GET', '/admin/regulator/certificates')).toEqual(['regulator'])
    expect(adminFlagsFor('POST', '/admin/regulator/certificates/abc/withdraw')).toEqual(['regulator'])
    expect(adminFlagsFor('GET', '/admin/regulatory-certificates/held')).toEqual(['regulator'])
  })

  it('sends them for an official and a platform admin, and for no one else', () => {
    expect(mayCall({ admin_regulator: true }, ['regulator'])).toBe(true)
    expect(mayCall({ admin_platform: true }, ['regulator'])).toBe(true)
    expect(mayCall({ admin_federation: true }, ['regulator'])).toBe(false)
    expect(mayCall({}, ['regulator'])).toBe(false)
    expect(mayCall({ admin_regulator: true }, ['platform'])).toBe(false)
  })
})
