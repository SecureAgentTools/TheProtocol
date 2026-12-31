/**
 * V0691: a new account is shown its recovery keys once, on the page that made it (90-KY). The whole page is mounted; only the frame
 * around it is stood in for, so what the page shows is what it loads itself.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useRoute: () => ({ query: {}, params: {} }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ error: null, clearError: vi.fn() }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: h.post } }))

import RegisterRefined from './RegisterRefined.vue'

const KEYS = ['AAAA-1111-BBBB', 'CCCC-2222-DDDD', 'EEEE-3333-FFFF']
const shell = { template: '<div><slot /></div>' }
const link = { template: '<a><slot /></a>' }
const stubs = { AuthShell: shell, NeuralCard: shell, NeuralIcon: true, RouterLink: link, 'router-link': link }

afterEach(() => { vi.unstubAllGlobals() })

describe('the sign-up page shows the recovery keys the server hands out', () => {
  it.each([true, false])('verification mail asked: %s', async (mail) => {
    const cfg = { beta_invite_required: false, email_verification_required: mail }
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => cfg })))
    h.post.mockReset().mockResolvedValue({ data: { message: 'Account created.', recovery_keys: KEYS } })
    const w = mount(RegisterRefined, { global: { stubs } })
    await flushPromises()

    await w.find('input[type="text"]').setValue('Ada Example')
    await w.find('input[type="email"]').setValue('ada@example.test')
    for (const field of w.findAll('input[type="password"]')) await field.setValue('Str0ng!passphrase-x')
    for (const box of w.findAll('input[type="checkbox"]')) await box.setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()

    expect(h.post).toHaveBeenCalledWith('/auth/register', expect.objectContaining({ email: 'ada@example.test' }))
    for (const key of KEYS) expect(w.text(), `the key ${key} is not on the page`).toContain(key)
  })
})
