/**
 * V0677 77-M3: the microphone row in Pocket's options and the desktop settings. Three honest states: not asked (a button
 * that asks), allowed (it says so, with a level meter to try it), blocked (the steps to change it in this browser, read
 * again when the page comes back; a blocked state never shows the ask button). Below it the engine choice, each engine
 * saying where the voice goes, and "send on release" for the assistants, off unless switched on.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

vi.hoisted(() => { Object.defineProperty(globalThis.navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => ({}) } }) })

import VoiceSettings from './VoiceSettings.vue'
import { configureVoice, resetVoiceForTests } from '@/composables/useVoice'
import { PACK } from '@/services/voice/speechPack.fixture'

const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }

function permDeps(initial: string) {
  const state = { now: initial }
  const getUserMedia = vi.fn(async () => { state.now = 'granted'; return { getTracks: () => [{ stop: vi.fn() }] } as any })
  return { state, deps: { permissions: { query: vi.fn(async () => ({ state: state.now })) }, getUserMedia, family: 'chromium' as const, phone: false } }
}

beforeEach(() => {
  localStorage.clear(); resetVoiceForTests()
  configureVoice({ readPack: async () => PACK, packReady: async () => false, download: async () => {},
    recorder: () => ({ start: async () => {}, stop: async () => new Float32Array(0) }),
    device: { load: async () => {}, transcribe: async () => '', close: () => {} }, post: vi.fn() as any,
    family: 'chromium', phone: false, isolated: false, locale: () => 'en' } as any)
})

const mountIt = (deps: any) => mount(VoiceSettings, { props: { permDeps: deps }, global: { stubs: { Icon: true } } })

describe('the microphone row', () => {
  it('not asked yet: a button that asks, then it reads allowed', async () => {
    const p = permDeps('prompt')
    const w = mountIt(p.deps); await settle()
    expect(w.find('[data-testid="vs-state"]').attributes('data-state')).toBe('prompt')
    await w.find('[data-testid="vs-ask"]').trigger('click'); await settle()
    expect(p.deps.getUserMedia).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="vs-state"]').attributes('data-state')).toBe('granted')
  })

  it('allowed: says so, offers the level meter, and no ask button', async () => {
    const w = mountIt(permDeps('granted').deps); await settle()
    expect(w.find('[data-testid="vs-ask"]').exists()).toBe(false)
    expect(w.find('[data-testid="vs-try"]').exists()).toBe(true)
  })

  it('blocked: the steps for this browser, never the ask button, read again when the page comes back', async () => {
    const p = permDeps('denied')
    const w = mountIt(p.deps); await settle()
    expect(w.find('[data-testid="vs-ask"]').exists()).toBe(false)
    expect(w.findAll('[data-testid="vs-steps"] li').length).toBeGreaterThan(1)
    p.state.now = 'granted'
    document.dispatchEvent(new Event('visibilitychange')); await settle()
    expect(w.find('[data-testid="vs-state"]').attributes('data-state')).toBe('granted')
  })

  it('where the browser cannot say, it offers to ask', async () => {
    const w = mountIt({ permissions: { query: async () => { throw new TypeError('x') } }, getUserMedia: vi.fn(), family: 'firefox', phone: false })
    await settle()
    expect(w.find('[data-testid="vs-ask"]').exists()).toBe(true)
  })

  it("on a phone it says the keyboard's own dictation works in every field", async () => {
    const w = mountIt({ ...permDeps('prompt').deps, phone: true }); await settle()
    expect(w.find('[data-testid="vs-keyboard"]').exists()).toBe(true)
  })
})

describe('the engine choice and send on release', () => {
  it('lists the engines with where each sends the voice, and keeps the choice', async () => {
    const w = mountIt(permDeps('granted').deps); await settle()
    const items = w.findAll('[data-testid^="vs-engine-"]')
    expect(items.map(i => i.attributes('data-testid'))).toEqual(['vs-engine-device', 'vs-engine-frame'])
    expect(w.find('[data-testid="vs-engine-frame"]').text()).toContain('EU')
    await w.find('[data-testid="vs-engine-frame"] input').setValue(true); await settle()
    expect(localStorage.getItem('tp_voice_engine')).toBe('frame')
  })

  it('send on release is off until switched on, and the choice is kept', async () => {
    const w = mountIt(permDeps('granted').deps); await settle()
    const box = w.find('[data-testid="vs-send-on-release"]')
    expect((box.element as HTMLInputElement).checked).toBe(false)
    await box.setValue(true); await settle()
    expect(localStorage.getItem('tp_voice_send_on_release')).toBe('on')
  })
})
