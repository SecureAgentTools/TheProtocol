import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

/**
 * V0677 77-M3: the microphone settings (the permission row, the engine choice, send on release) sit in Pocket and in the desktop
 * settings' Preferences tab. V0685 85-PM: in Pocket they moved from the options page (now Settings, the device and its security) to
 * the Assistant, where the microphone is. BASE (V0684 cut): the Assistant held no microphone settings and the options page did.
 */
vi.mock('@/composables/useAssistantBrains', () => ({
  useAssistantBrains: () => ({
    brain: ref('grammar'), status: ref(null), busy: ref(false), msgs: ref([]), caps: ref([]), brainLabel: ref('Commands'), brainNote: ref(''),
    byoKey: ref(''), saveByoKey: vi.fn(), openDoor: vi.fn(), clearConversation: vi.fn(), handle: vi.fn(),
    loadCtx: vi.fn(), loadStatus: vi.fn().mockResolvedValue(undefined),
  }),
}))
vi.mock('@/composables/useVoice', () => ({
  useVoice: () => ({
    supported: false, voiceReplies: ref(false), sendOnRelease: ref(false), error: ref(''), listening: ref(false), interim: ref(''),
    speak: vi.fn(), toggleReplies: vi.fn(),
  }),
}))
import PocketAssistant from './PocketAssistant.vue'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const opts = { global: { stubs: { Icon: true, VoiceButton: true, VoiceSettings: true } } }

describe('the microphone settings', () => {
  it("are in the Assistant, behind its voice settings button", async () => {
    const w = mount(PocketAssistant, opts)
    await flushPromises()
    expect(w.find('[data-testid="pm-voice"]').exists()).toBe(false)
    await w.find('[data-testid="pa-voice-settings"]').trigger('click')
    expect(w.find('[data-testid="pm-voice"]').exists()).toBe(true)
    expect(w.findComponent({ name: 'VoiceSettings' }).exists()).toBe(true)
    await w.find('[data-testid="pa-voice-settings"]').trigger('click')
    expect(w.find('[data-testid="pm-voice"]').exists()).toBe(false)
    w.unmount()
  })

  it("are no longer on the settings page (a second copy would be two homes)", () => {
    const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), 'PocketMore.vue'), 'utf8')
    expect(src).not.toContain('VoiceSettings')
  })

  it("are in the desktop settings' Preferences tab", () => {
    const src = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '..', 'Settings.vue'), 'utf8')
    const prefs = src.slice(src.indexOf("activeTab === 'preferences'"))
    expect(prefs.indexOf('<VoiceSettings')).toBeGreaterThan(0)
    expect(src).toMatch(/import VoiceSettings from '@\/components\/voice\/VoiceSettings\.vue'/)
  })
})
