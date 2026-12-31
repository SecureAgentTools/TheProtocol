// V0691 90-KY: the box with the new recovery keys stands at the root, outside the error boundary: a page that fails beneath it
// takes its own place and not the keys'.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent } from 'vue'

vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: false }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ setNotificationSystem: vi.fn(), initializeBrandTheme: vi.fn(), applyFrameTheme: vi.fn() }) }))
vi.mock('@/composables/useFrameManifest', () => ({ loadFrameManifest: async () => null }))
vi.mock('@/composables/useStartReadsFresh', () => ({ useStartReadsFresh: () => {} }))
vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k), tp: (_k: string, fb: string) => fb }) }))

import App from './App.vue'
import { showRecoveryKeys } from '@/composables/useRecoveryKeysHandover'

const KEYS = ['avrec-00000001-00000001-00000001']
const Broken = defineComponent({ setup() { throw new Error('this page fails') }, render: () => null })

describe('the box with the new recovery keys', () => {
  it('stays when the page beneath it fails', async () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/broken', component: Broken }] })
    await router.push('/broken')
    void showRecoveryKeys(KEYS, 'person@example.com')
    const w = mount(App, { global: { plugins: [router], stubs: { NotificationSystem: true, CommandPalette: true,
      ConsoleMovesBanner: true, LegalReconsentModal: true, Icon: true } } })
    await flushPromises()
    expect(w.text()).toContain('this page fails')            // the boundary caught the page (precondition)
    expect(w.find('[data-testid="recovery-saved"]').exists()).toBe(true)
    w.unmount()
    quiet.mockRestore()
  })
})
