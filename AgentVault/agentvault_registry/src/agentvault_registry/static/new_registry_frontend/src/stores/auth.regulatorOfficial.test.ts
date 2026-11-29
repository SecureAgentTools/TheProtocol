import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// V0675 75-RO: a holder of only the narrow admin_regulator flag reaches the admin area (the 'admin' route gate and the admin menu), where each
// page still asks its own flag (the Regulator page asks 'regulator'; every other page refuses it). RED before: such an official was no admin.
import { authService } from '@/services/auth'
import { useAuthStore } from './auth'

describe("a regulator frame's official", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.spyOn(authService, 'isAuthenticated').mockReturnValue(true)
    vi.spyOn(authService, 'getAccessToken').mockReturnValue('signed-in')
  })

  it('counts as an admin with only the narrow flag', () => {
    const auth = useAuthStore()
    auth.user = { id: 7, is_admin: false, admin_regulator: true } as never
    expect(auth.isAdmin).toBe(true)
    expect(auth.checkAuth('admin')).toBe(true)
  })

  it('and a member with no admin flag does not (the control)', () => {
    const auth = useAuthStore()
    auth.user = { id: 8, is_admin: false } as never
    expect(auth.isAdmin).toBe(false)
    expect(auth.checkAuth('admin')).toBe(false)
  })
})
