/**
 * V0677 77-M2: the assistant dock and Pocket's assistant use the shared microphone button. A take lands in the box after
 * what is typed, for the person to send; nothing is handled by itself (77-M3 adds "send on release", off by default).
 * BASE (v0676/cut): each had its own button that handed every take straight to the assistant.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// the test DOM has no microphone interface: give it one before useVoice reads what this browser can do
vi.hoisted(() => { Object.defineProperty(globalThis.navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => ({}) } }) })
const brains = vi.hoisted(() => ({ handle: vi.fn() }))
vi.mock('@/composables/useAssistantBrains', async () => {
  const { ref } = await import('vue')
  return { useAssistantBrains: () => ({
    brain: ref('grammar'), status: ref(null), busy: ref(false), msgs: ref([]), caps: ref([]), brainLabel: ref('Commands'),
    brainNote: ref(''), byoKey: ref(''), saveByoKey: vi.fn(), openDoor: vi.fn(), clearConversation: vi.fn(),
    handle: brains.handle, loadCtx: vi.fn(async () => {}), loadStatus: vi.fn(async () => {}),
  }) }
})
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => ({ query: {}, params: {} }) }))

import AssistantDock from '@/components/bridge/AssistantDock.vue'
import PocketAssistant from '@/views/pocket/PocketAssistant.vue'
import { configureVoice, resetVoiceForTests } from '@/composables/useVoice'
import { PACK } from '@/services/voice/speechPack.fixture'

const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
let now = 1_000
beforeEach(() => {
  localStorage.clear(); resetVoiceForTests(); brains.handle.mockClear(); now = 1_000
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  const recorder = { start: vi.fn(async () => {}), stop: vi.fn(async () => new Float32Array(16_000)) }
  configureVoice({ readPack: async () => PACK, packReady: async () => true, download: async () => {}, recorder: () => recorder,
    device: { load: async () => {}, transcribe: async () => 'balance', close: () => {} }, post: vi.fn() as any,
    family: 'chromium', phone: false, isolated: false, locale: () => 'en' } as any)
})
afterEach(() => { vi.restoreAllMocks() })

for (const [name, comp, prefix] of [['the assistant dock', AssistantDock, 'ad'], ["Pocket's assistant", PocketAssistant, 'pa']] as const) {
  describe(name, () => {
    it('puts a take in the box after the typed text and handles nothing by itself', async () => {
      const w = mount(comp as any, { global: { stubs: { Icon: true } } })
      await settle()
      await w.find(`[data-testid="${prefix}-input"]`).setValue('my')
      const mic = w.find(`[data-testid="${prefix}-mic"]`)
      expect(mic.exists()).toBe(true)
      await mic.trigger('pointerdown'); await settle()
      now += 2_000
      await mic.trigger('pointerup'); await settle()
      expect((w.find(`[data-testid="${prefix}-input"]`).element as HTMLInputElement).value).toBe('my balance')
      expect(brains.handle).not.toHaveBeenCalled()
    })

    it('77-M3: hands the take to the assistant on release only once "send on release" is switched on', async () => {
      localStorage.setItem('tp_voice_send_on_release', 'on')
      resetVoiceForTests()
      const recorder = { start: vi.fn(async () => {}), stop: vi.fn(async () => new Float32Array(16_000)) }
      configureVoice({ readPack: async () => PACK, packReady: async () => true, download: async () => {}, recorder: () => recorder,
        device: { load: async () => {}, transcribe: async () => 'balance', close: () => {} }, post: vi.fn() as any,
        family: 'chromium', phone: false, isolated: false, locale: () => 'en' } as any)
      const w = mount(comp as any, { global: { stubs: { Icon: true } } })
      await settle()
      const mic = w.find(`[data-testid="${prefix}-mic"]`)
      await mic.trigger('pointerdown'); await settle()
      now += 2_000
      await mic.trigger('pointerup'); await settle()
      expect(brains.handle).toHaveBeenCalledWith('balance')
      expect((w.find(`[data-testid="${prefix}-input"]`).element as HTMLInputElement).value).toBe('')
    })
  })
}
