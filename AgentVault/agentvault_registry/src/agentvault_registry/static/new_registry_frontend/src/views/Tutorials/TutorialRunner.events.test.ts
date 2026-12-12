import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-TU: the runner's live-events view dialled /sandbox-ws/events, a path no console serves (404 on each visit of the
 * V0682 walk). Nothing is dialled now, and the panel says what it cannot show. RED on fe0bba062: a socket is opened.
 */
const dialled = vi.hoisted(() => [] as string[])
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn().mockResolvedValue({ data: {} }), get: vi.fn().mockResolvedValue({ data: {} }) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null, token: 'console-session' }) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: { trackId: 'agent-lifecycle' } }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))

import TutorialRunner from './TutorialRunner.vue'

class Socket {
  static OPEN = 1
  readyState = 0
  constructor(url: string) { dialled.push(url) }
  close() {}
  send() {}
}

describe('the live events view of a tutorial', () => {
  beforeEach(() => {
    dialled.length = 0
    vi.stubGlobal('WebSocket', Socket)
    setActivePinia(createPinia())
    localStorage.setItem('theprotocol_event_panel_open', 'true')
  })
  afterEach(() => { vi.unstubAllGlobals(); localStorage.clear() })

  it('dials nothing and says it cannot show the sandbox\'s events', async () => {
    const w = mount(TutorialRunner, {
      global: { stubs: { Icon: true, TutorialProgress: true, StepExplainer: true, ApiCallCard: true, EntityInspector: true, RouterLink: true } }
    })
    await flushPromises()
    expect(dialled).toEqual([])
    expect(w.get('[data-testid="tutorial-events"]').text()).toMatch(/not shown here/)
    w.unmount()
  })
})
