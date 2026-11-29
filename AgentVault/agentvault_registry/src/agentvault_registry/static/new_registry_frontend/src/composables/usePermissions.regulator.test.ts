import { describe, expect, it, vi } from 'vitest'

// V0675 75-RO (order gwo_42098e75b0f77d6697f66e29): a regulator frame's officials hold the NARROW admin_regulator flag, never platform admin.
// The console's rule mirrors security.require_admin_flag_any("admin_regulator", "admin_platform"): 'regulator' is opened by the narrow flag
// and still by platform admin; the narrow flag opens no other area. RED before: there was no 'regulator' permission.
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('./useMainframe', () => ({ useMainframe: () => ({ isMainframe: { value: false } }) }))

import { hasAdminFlag } from './usePermissions'

describe("the regulator officials' narrow flag", () => {
  it('opens the regulator area for a holder of only admin_regulator', () => {
    expect(hasAdminFlag({ is_admin: false, admin_regulator: true }, 'regulator')).toBe(true)
  })

  it('keeps opening it for platform admin and the super-flag', () => {
    expect(hasAdminFlag({ is_admin: false, admin_platform: true }, 'regulator')).toBe(true)
    expect(hasAdminFlag({ is_admin: true }, 'regulator')).toBe(true)
  })

  it('opens no other area, and no other flag opens the regulator area', () => {
    const official = { is_admin: false, admin_regulator: true }
    for (const a of ['treasury', 'support', 'enforcement', 'federation', 'platform'] as const) {
      expect(hasAdminFlag(official, a)).toBe(false)
    }
    expect(hasAdminFlag({ is_admin: false, admin_federation: true, admin_support: true }, 'regulator')).toBe(false)
    expect(hasAdminFlag({ is_admin: false }, 'regulator')).toBe(false)
  })
})
