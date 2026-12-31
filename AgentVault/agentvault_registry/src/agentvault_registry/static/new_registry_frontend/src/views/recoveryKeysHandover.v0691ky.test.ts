/**
 * V0691 90-KY: every new password answers three new recovery keys, shown once. Each of the three pages that sets one shows
 * them and goes on only when the person says they saved them.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const KEYS = ['avrec-00000001-00000001-00000001', 'avrec-00000002-00000002-00000002', 'avrec-00000003-00000003-00000003']

const h = vi.hoisted(() => ({
  calls: [] as string[],
  push: vi.fn(async (..._: unknown[]) => {}),
  ending: async () => {},
  replace: vi.fn(async (..._: unknown[]) => {}),
  post: vi.fn(),
  resetPassword: vi.fn(),
}))
vi.mock('vue-router', () => ({
  useRoute: () => reactive({ name: 'x', query: { token: 'tok', recovery: '1' } }),
  useRouter: () => ({ push: h.push, replace: h.replace }),
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => reactive({
    token: 'session', error: null, user: { email: 'person@example.com' }, resetPassword: h.resetPassword,
    endLocalSession: vi.fn(async () => {
      h.calls.push(handover.value ? 'session ended with the box up' : 'session ended before the box')
      await h.ending()
    }),
  }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), tp: (_k: string, fb: string) => fb }) }))
vi.mock('@/services/api/client', () => ({ default: { post: h.post }, apiClient: { post: h.post, get: vi.fn() } }))
vi.mock('@/services/api/auth', () => ({ authApi: { requestPasswordReset: vi.fn() } }))

import { handover, recoveryKeysSaved } from '@/composables/useRecoveryKeysHandover'
import { usePasswordChange } from '@/composables/usePasswordChange'
import RecoveryKeysHandover from '@/components/auth/RecoveryKeysHandover.vue'
import ResetPasswordView from './ResetPasswordView.vue'
import ForgotPasswordView from './ForgotPasswordView.vue'

const STRONG = 'Aa1!aaaaaaaaaa'
const stubs = { AuthShell: { template: '<div><slot /></div>' }, NeuralCard: { template: '<div><slot /></div>' }, NeuralIcon: true, Icon: true, RouterLink: true }
const settle = async () => { for (let i = 0; i < 4; i++) await flushPromises() }

async function pressSaved() {
  const w = mount(RecoveryKeysHandover, { global: { stubs } })
  expect(w.findAll('.nc-recovery-value').map(e => e.text())).toEqual(KEYS)
  expect(w.text()).toContain('Your earlier recovery keys no longer work.')
  await w.find('[data-testid="recovery-saved"]').trigger('click')
  await settle()
  expect(w.find('.nc-recovery-key').exists()).toBe(false)
  w.unmount()
}

beforeEach(() => {
  recoveryKeysSaved()
  h.ending = async () => {}
  h.calls.length = 0
  h.push.mockClear(); h.replace.mockClear(); h.post.mockReset(); h.resetPassword.mockReset()
})

describe('a password change from the settings', () => {
  it('ends the session, shows the keys, and goes to the sign-in only after they are saved', async () => {
    h.post.mockResolvedValue({ data: { status: 'password_changed', recovery_keys: KEYS } })
    const change = usePasswordChange()
    change.currentPassword.value = 'the old one'
    change.newPassword.value = change.confirmPassword.value = STRONG
    const done = change.submit()
    await settle()
    expect(h.calls).toEqual(['session ended with the box up'])     // no dead token meets the server while the keys are read
    expect(handover.value?.keys).toEqual(KEYS)
    expect(h.replace).not.toHaveBeenCalled()
    await pressSaved()
    await expect(done).resolves.toBe(true)
    expect(h.replace).toHaveBeenCalledWith({ path: '/login', query: { email: 'person@example.com' } })
  })

  it('shows the keys while the ending of the session has not answered yet', async () => {
    h.post.mockResolvedValue({ data: { status: 'password_changed', recovery_keys: KEYS } })
    h.ending = () => new Promise<void>(() => {})
    const change = usePasswordChange()
    change.currentPassword.value = 'the old one'
    change.newPassword.value = change.confirmPassword.value = STRONG
    void change.submit()
    await settle()
    expect(handover.value?.keys).toEqual(KEYS)
  })

  it('holds the keyboard in the box', async () => {
    const w = mount(RecoveryKeysHandover, { global: { stubs }, attachTo: document.body })
    handover.value = { keys: KEYS, email: 'person@example.com' }
    await settle()
    expect(w.find('[role="dialog"]').element.contains(document.activeElement)).toBe(true)
    w.unmount()
  })

  it('an answer without keys goes straight on', async () => {
    h.post.mockResolvedValue({ data: { status: 'password_changed', recovery_keys: [] } })
    const change = usePasswordChange()
    change.currentPassword.value = 'the old one'
    change.newPassword.value = change.confirmPassword.value = STRONG
    await change.submit()
    expect(handover.value).toBeNull()
    expect(h.replace).toHaveBeenCalled()
  })
})

describe('the page behind the mailed link', () => {
  afterEach(() => { vi.useRealTimers() })

  it('starts its way to the sign-in only after the keys are saved', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    h.resetPassword.mockResolvedValue(KEYS)
    const w = mount(ResetPasswordView, { global: { stubs } })
    const pw = w.findAll('input')
    await pw[0].setValue(STRONG)
    await pw[1].setValue(STRONG)
    await w.find('form').trigger('submit')
    await settle()
    expect(handover.value?.keys).toEqual(KEYS)
    vi.advanceTimersByTime(10_000)
    expect(h.push).not.toHaveBeenCalledWith('/login')
    await pressSaved()
    vi.advanceTimersByTime(3100)
    expect(h.push).toHaveBeenCalledWith('/login')
    w.unmount()
  })

  it('a page left while the keys are up starts no way to anywhere', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    h.resetPassword.mockResolvedValue(KEYS)
    const w = mount(ResetPasswordView, { global: { stubs } })
    const pw = w.findAll('input')
    await pw[0].setValue(STRONG)
    await pw[1].setValue(STRONG)
    await w.find('form').trigger('submit')
    await settle()
    w.unmount()
    await pressSaved()
    vi.advanceTimersByTime(10_000)
    expect(h.push).not.toHaveBeenCalledWith('/login')
  })
})

describe('a new password after a recovery key', () => {
  it('shows the new keys before it says done', async () => {
    h.post.mockImplementation(async (path: string) => path === '/auth/recover-account'
      ? { data: { access_token: 'temp' } }
      : { data: { message: 'ok', recovery_keys: KEYS } })
    const w = mount(ForgotPasswordView, { global: { stubs } })
    await w.find('input[type="email"]').setValue('person@example.com')
    await w.find('[data-testid="fp-recovery-key"]').setValue('avrec-1a2b3c4d-5e6f7a8b-9c0d1e2f')
    await w.find('form').trigger('submit')
    await settle()
    const pw = w.findAll('input')
    await pw[0].setValue(STRONG)
    await pw[1].setValue(STRONG)
    await w.find('form').trigger('submit')
    await settle()
    expect(h.calls).toEqual(['session ended with the box up'])
    expect(handover.value).toEqual({ keys: KEYS, email: 'person@example.com' })
    expect(w.text()).not.toContain('RETURN TO LOGIN')
    await pressSaved()
    expect(w.text()).toContain('RETURN TO LOGIN')
    w.unmount()
  })
})
