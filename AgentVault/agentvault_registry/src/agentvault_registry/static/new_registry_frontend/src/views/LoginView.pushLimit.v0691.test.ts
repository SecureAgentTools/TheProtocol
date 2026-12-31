import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// 90-SM: where the phone is not asked (the hour's limit, or it was asked about another sign-in a moment ago) the page says so
// at once instead of waiting, and an account with a second factor goes on to the code with the same sentence above it.
const h = vi.hoisted(() => ({ answer: {} as Record<string, unknown> }))
vi.mock('@/services/auth', () => ({
  authService: {
    login: vi.fn(async () => h.answer), isAuthenticated: () => false, getAccessToken: () => null, getRefreshToken: () => null,
    getSessionInfo: () => null, getTokenExpiry: () => null, onTokens: vi.fn(), clearAuth: vi.fn(), logout: vi.fn(),
    refreshAccessToken: vi.fn(), scheduleTokenRefresh: vi.fn(), setTokens: vi.fn(), verifySession: vi.fn(),
  },
}))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, path: '/login' }),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn().mockResolvedValue(undefined) }),
  RouterLink: { template: '<a><slot /></a>' },
}))

import LoginView from './LoginView.vue'

const SENTENCE = 'Too many sign-in questions. Wait an hour, or sign in with your password and code. If these questions were not yours, set a new password.'
const MINUTE = 'Your phone was asked about another sign-in less than a minute ago. If that was not you, refuse it there. Try again in a minute.'
const opts = {
  global: {
    stubs: { AuthShell: { template: '<div><slot /></div>' }, NeuralCard: { template: '<div><slot /></div>' }, Icon: true,
      RouterLink: true, TwoFactorLoginModal: { props: ['isOpen', 'notice'], template: '<div v-if="isOpen" data-testid="code-step">{{ notice }}</div>' } },
  },
}

async function signIn() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const w = mount(LoginView, { global: { ...opts.global, plugins: [pinia] } })
  const [email, password] = [w.find('input[type="email"], input[autocomplete="username"], input'), w.find('input[type="password"]')]
  await email.setValue('dev@example.org')
  await password.setValue('a-password')
  await w.find('form').trigger('submit')
  await flushPromises()
  return w
}

describe('the sign-in page past the limit on questions to the phone', () => {
  beforeEach(() => { document.body.innerHTML = '' })

  it('says so at once: no waiting card and no code step', async () => {
    h.answer = { requires_push_approval: true, push_limited: 'hour', approval_id: 'lgn_1', tokens: { access_token: '' } }
    const w = await signIn()
    expect(w.text()).toContain(SENTENCE)
    expect(w.find('[data-testid="lg-push-wait"]').exists()).toBe(false)
    expect(w.find('[data-testid="code-step"]').exists()).toBe(false)
    w.unmount()
  })

  it('asks for the code with the sentence above it', async () => {
    h.answer = { requires_2fa: true, push_limited: 'hour', partial_token: 'p', tokens: { access_token: '' } }
    const w = await signIn()
    expect(w.find('[data-testid="code-step"]').text()).toBe(SENTENCE)
    w.unmount()
  })

  it('says the other sentence where the phone was asked a moment ago, with and without a code', async () => {
    h.answer = { requires_push_approval: true, push_limited: 'minute', approval_id: 'lgn_1', tokens: { access_token: '' } }
    let w = await signIn()
    expect(w.text()).toContain(MINUTE)
    expect(w.text()).not.toContain(SENTENCE)
    w.unmount()
    h.answer = { requires_2fa: true, push_limited: 'minute', partial_token: 'p', tokens: { access_token: '' } }
    w = await signIn()
    expect(w.find('[data-testid="code-step"]').text()).toBe(MINUTE)
    w.unmount()
  })

  it('says nothing of it at an ordinary code step', async () => {
    h.answer = { requires_2fa: true, partial_token: 'p', tokens: { access_token: '' } }
    const w = await signIn()
    expect(w.find('[data-testid="code-step"]').text()).toBe('')
    expect(w.text()).not.toContain(SENTENCE)
    w.unmount()
  })
})
