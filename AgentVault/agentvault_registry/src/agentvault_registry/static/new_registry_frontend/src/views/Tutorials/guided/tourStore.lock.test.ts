/**
 * V0680 80-R1 (session-lead, work room 13:31Z): the tour store's lock asks what the hub asks. TutorialHub.isLocked reads `requireAdmin`
 * as auth.isAdmin (any admin flag, admin_regulator included), and the store's _isLockedForUser read it as `is_admin` alone: with the
 * officials' tour given `requireAdmin`, an official holding only the regulator flag saw it open in the hub and start() refused it, with a
 * console warning only. The real auth store answers isAdmin here (no copy of its rule in the test); only the router is a stand-in.
 * RED on 3d8217e84: the official's start() was refused.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// V0681 80-RT: the officials' tour is offered only on a regulator frame (tourStore.frameLock.test.ts judges the frame); these cases judge
// the person, so they run on a frame whose config states the role
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  registryConfigWithin: vi.fn(async () => ({ regulator_role_enabled: true })),
}))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))

import { useAuthStore } from '@/stores/auth'
import { useGuidedTourStore } from './tourStore'

async function startAs(user: Record<string, unknown> | null, tourId = 'regulator-officials') {
  setActivePinia(createPinia())
  const auth = useAuthStore()
  ;(auth as any).user = user
  const store = useGuidedTourStore()
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  await store.start(tourId)
  const refused = warn.mock.calls.some((c) => String(c[0]).includes('is locked for the current user'))
  warn.mockRestore()
  return { active: store.isActive && store.tour?.id === tourId, refused }
}

const person = (flags: Record<string, boolean>) => ({ id: 7, email: 'p@example.org', is_admin: false, ...flags })

describe('the tour store locks what the hub locks (80-R1)', () => {
  beforeEach(() => { localStorage.clear() })

  it('an official holding only the regulator flag starts the officials\' tour', async () => {
    expect(await startAs(person({ admin_regulator: true }))).toEqual({ active: true, refused: false })
  })

  it('a member does not', async () => {
    expect(await startAs(person({}))).toEqual({ active: false, refused: true })
  })

  it('an administrator holding only another flag (treasury) does not: the tour needs the regulator flag', async () => {
    expect(await startAs(person({ admin_treasury: true }))).toEqual({ active: false, refused: true })
  })

  it('the superuser still does, by its bypass', async () => {
    expect(await startAs({ ...person({}), is_admin: true })).toEqual({ active: true, refused: false })
  })
})
