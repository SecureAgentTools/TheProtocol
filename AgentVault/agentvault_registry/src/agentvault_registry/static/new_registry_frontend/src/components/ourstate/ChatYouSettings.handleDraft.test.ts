import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0688 87-FU: the handle field keeps what the person typed when the read of the stored handle lands late.
 * The read filled the field whenever it landed, also after the person had started to type (the lifecycle
 * ourchat_handle_request_reply_block_unblock found it). The read fills the field only while it is untouched.
 */
const h = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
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

import ChatYouSettings from './ChatYouSettings.vue'

const opts = { global: { stubs: { Icon: true, PocketFrame: true, RouterLink: true, 'router-link': true, Teleport: true, teleport: true } } }

function routes(handleRead: () => Promise<{ data: unknown }>) {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/chat/handles/me') return handleRead()
    if (url === '/chat/pulse/me') return { data: { enabled: false, moments: [] } }
    if (url === '/chat/contact-policy/me') return { data: { policy: 'open', effective: 'open' } }
    if (url === '/developers/me/prefs/pocket.away') return { data: { value: { enabled: false } } }
    if (url === '/developers/me/agents') return { data: [] }
    if (url === '/chat/blocks') return { data: { blocks: [] } }
    return { data: {} }
  })
}

async function open(w: ReturnType<typeof mount>) {
  await w.find('[data-testid="pm-handle"]').trigger('click')
  await flushPromises()
  return w.find('[data-testid="pm-handle-input"]')
}

describe('the handle field and a read that lands late', () => {
  beforeEach(() => { h.get.mockReset(); h.put.mockReset(); h.post.mockReset() })

  it('keeps what the person typed when the read lands after they typed', async () => {
    let land: (v: { data: unknown }) => void = () => {}
    routes(() => new Promise((res) => { land = res }))
    const w = mount(ChatYouSettings, opts)
    const input = await open(w)
    await input.setValue('typed-by-me')
    land({ data: { handle: 'mira' } })
    await flushPromises()
    expect((w.find('[data-testid="pm-handle-input"]').element as HTMLInputElement).value).toBe('typed-by-me')
  })

  it('fills the field from the read while the person has not touched it (the control)', async () => {
    routes(async () => ({ data: { handle: 'mira' } }))
    const w = mount(ChatYouSettings, opts)
    const input = await open(w)
    expect((input.element as HTMLInputElement).value).toBe('mira')
  })
})
