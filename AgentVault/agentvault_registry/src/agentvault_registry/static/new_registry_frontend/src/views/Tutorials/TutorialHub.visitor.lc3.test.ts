/**
 * V0681 80-LC3 (the console proof's visitor sweep: /tutorials read a 401 on GET /achievements/me, 13 lines): the hub asks for the
 * person's own achievements only when someone is signed in, by the same guard the sandbox check uses (the auth token). The catalog is
 * public and is read for everyone. The real hub is mounted; the API client records every read. RED before: a visitor asked /me too.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ get: null as any }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(async () => {}) }), useRoute: () => ({ query: {}, path: '/tutorials' }) }))
vi.mock('@/router', () => ({
  default: { push: vi.fn(async () => {}), replace: vi.fn(async () => {}), currentRoute: { value: { path: '/tutorials', fullPath: '/tutorials', query: {} } } },
}))
vi.mock('@/services/api/client', () => {
  h.get = vi.fn(async (url: string) => ({
    data: url === '/achievements/me'
      ? { achievements: [{ type: 'tutorial_basics', payout_avt: 5, awarded_at: '2026-12-01T00:00:00Z' }] }
      : { achievements: [] },
  }))
  return { apiClient: { get: (...a: unknown[]) => h.get(...a), post: vi.fn(async () => ({ data: {} })) } }
})
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), locale: ref('en') }) }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({
  ...(await orig<typeof import('@/composables/useRegistryConfig')>()),
  useRegistryConfig: () => ({ localCurrency: ref('SBXB'), config: ref({}) }),
}))

import { useAuthStore } from '@/stores/auth'
import TutorialHub from './TutorialHub.vue'

async function hubAs(token: string | null) {
  setActivePinia(createPinia())
  h.get.mockClear()
  const auth = useAuthStore() as any
  auth.token = token
  auth.user = token ? { id: 7, email: 'm@example.org', is_admin: false } : null
  const w = mount(TutorialHub, { global: { stubs: { TrackCard: true, Icon: true, ReadFailedNotice: true, RouterLink: true } } })
  await flushPromises()
  const urls = h.get.mock.calls.map((c: unknown[]) => String(c[0]))
  return { w, urls }
}

describe('the hub asks for "my achievements" only when someone is signed in (80-LC3)', () => {
  it('a visitor: the public catalog only, never /achievements/me', async () => {
    const { w, urls } = await hubAs(null)
    expect(urls).toContain('/achievements/catalog')
    expect(urls).not.toContain('/achievements/me')
    w.unmount()
  })

  it('a member: the catalog and their own achievements', async () => {
    const { w, urls } = await hubAs('member-token')
    expect(urls).toContain('/achievements/catalog')
    expect(urls).toContain('/achievements/me')
    w.unmount()
  })
})
