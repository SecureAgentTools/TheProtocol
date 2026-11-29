import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0677 77-M3: Pocket's options carry the microphone settings (the permission row, the engine choice, send on release),
 * and so does the desktop settings' Preferences tab. The harness is PocketMore.reads.test.ts's. BASE (v0676/cut): neither.
 */
const h = vi.hoisted(() => ({ get: vi.fn(async () => ({ data: {} })), put: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, put: h.put, post: h.post, delete: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', isAuthenticated: true, logout: vi.fn() }) }))
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), available: vi.fn().mockResolvedValue(false), disable: vi.fn(), enroll: vi.fn(),
    vaultInfo: () => ({ sealed: false, method: null }), sealCredentials: vi.fn(), sealCredentialsDeviceKey: vi.fn(), unsealCredentialsToPlain: vi.fn() }) }
})
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getAllCredentials: () => ({}) } }))
vi.mock('@/views/Tutorials/guided/tourStore', () => ({ useGuidedTourStore: () => ({ start: vi.fn() }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined) }), useRoute: () => ({ query: {}, path: '/pocket/more' }) }))

import PocketMore from './PocketMore.vue'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const opts = { global: { stubs: { Icon: true, PocketFrame: true, RouterLink: true, 'router-link': true, Teleport: true, teleport: true, VoiceSettings: true } } }

describe('the microphone settings', () => {
  it("are in Pocket's options", async () => {
    const w = mount(PocketMore, opts)
    await flushPromises()
    expect(w.find('[data-testid="pm-voice"]').exists()).toBe(true)
    expect(w.findComponent({ name: 'VoiceSettings' }).exists()).toBe(true)
  })

  it("are in the desktop settings' Preferences tab", () => {
    const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '..', 'Settings.vue'), 'utf8')
    const prefs = src.slice(src.indexOf("activeTab === 'preferences'"))
    expect(prefs.indexOf('<VoiceSettings')).toBeGreaterThan(0)
    expect(src).toMatch(/import VoiceSettings from '@\/components\/voice\/VoiceSettings\.vue'/)
  })
})
