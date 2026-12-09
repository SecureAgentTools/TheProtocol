/**
 * V0681 80-RT: the tour store refuses the regulator officials' tour on a frame that does not state the regulator role, by the hub's rule
 * (frameLock.ts), and starts it on a regulator frame. The config is read before judging (registryConfigWithin), so a refusal is about
 * the frame, never about timing. The superuser is used so the person's own lock (80-R1's) never decides here.
 * RED before: the store started the tour on any frame (EU, 2026-11-30).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const h = vi.hoisted(() => ({ cfg: {} as Record<string, unknown>, asked: 0 }))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  registryConfigWithin: vi.fn(async () => { h.asked += 1; return h.cfg }),
}))

import { useAuthStore } from '@/stores/auth'
import { useGuidedTourStore } from './tourStore'

async function startOn(cfg: Record<string, unknown>, tourId = 'regulator-officials') {
  h.cfg = cfg
  h.asked = 0
  setActivePinia(createPinia())
  ;(useAuthStore() as any).user = { id: 1, email: 'admin@example.org', is_admin: true }
  const store = useGuidedTourStore()
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  await store.start(tourId)
  const refused = warn.mock.calls.some((c) => String(c[0]).includes('is not offered on this frame (This frame is not a regulator)'))
  warn.mockRestore()
  return { active: store.isActive && store.tour?.id === tourId, refused, asked: h.asked }
}

describe('the tour store offers the officials\' tour only on a regulator frame (80-RT)', () => {
  beforeEach(() => { localStorage.clear() })

  it('a regulator frame: it starts, after reading the frame\'s config', async () => {
    expect(await startOn({ regulator_role_enabled: true })).toEqual({ active: true, refused: false, asked: 1 })
  })

  it('a frame that is not a regulator: refused, with the reason', async () => {
    expect(await startOn({ regulator_role_enabled: false })).toEqual({ active: false, refused: true, asked: 1 })
  })

  it('a config that states nothing: refused', async () => {
    expect(await startOn({})).toEqual({ active: false, refused: true, asked: 1 })
  })

  it('the visitor\'s tour of the public regulator page: refused on a frame that is not a regulator, started on one', async () => {
    expect(await startOn({ regulator_role_enabled: false }, 'regulator-visitor')).toEqual({ active: false, refused: true, asked: 1 })
    expect(await startOn({ regulator_role_enabled: true }, 'regulator-visitor')).toEqual({ active: true, refused: false, asked: 1 })
  })

  it('a tour that names no frame role starts anywhere, without asking', async () => {
    expect(await startOn({ regulator_role_enabled: false }, 'guild')).toEqual({ active: true, refused: false, asked: 0 })
  })
})
