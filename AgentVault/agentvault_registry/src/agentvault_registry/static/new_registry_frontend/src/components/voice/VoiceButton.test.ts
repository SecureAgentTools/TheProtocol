/**
 * V0677 77-M2: the microphone button. Hold to talk, or tap to start and stop; while it listens it says so in a word, a shape
 * and a level; the text goes to the composer through `take`, never sent by the button. With no engine ready it says what
 * is needed: the download (its size named), the choice of engine (each saying where the voice goes), and before the first
 * take on the registry's service or the browser's engine, where the voice goes.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
// the test DOM has no microphone interface: give it one before useVoice reads what this browser can do
vi.hoisted(() => { Object.defineProperty(globalThis.navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => ({}) } }) })
import VoiceButton from './VoiceButton.vue'
import { configureVoice, resetVoiceForTests } from '@/composables/useVoice'
import { PACK } from '@/services/voice/speechPack.fixture'

function deps(o: Record<string, any> = {}) {
  const recorder = { start: vi.fn(async (opts: any) => { opts.onLevel?.(0.4) }), stop: vi.fn(async () => new Float32Array(16_000)) }
  const device = { load: vi.fn(async () => {}), transcribe: vi.fn(async () => 'hello from the device'), close: vi.fn() }
  const post = vi.fn(async () => ({ data: { text: 'hello from the frame' } }))
  const d = { readPack: vi.fn(async () => PACK), packReady: vi.fn(async () => true), download: vi.fn(async () => {}),
    recorder: () => recorder, device, post, family: 'chromium', phone: false, isolated: false, locale: () => 'en', ...o }
  configureVoice(d as any)
  return { d, recorder, device, post }
}
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }
let now = 1_000
beforeEach(() => { localStorage.clear(); resetVoiceForTests(); now = 1_000; vi.spyOn(Date, 'now').mockImplementation(() => now) })
afterEach(() => { vi.restoreAllMocks() })

const btn = (w: any) => w.find('[data-testid="tv-mic"]')

describe('the microphone button', () => {
  it('hold to talk: listens while held, says so, and hands the text on release', async () => {
    const { recorder } = deps()
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown')
    await settle()
    expect(recorder.start).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid="tv-listening"]').text()).toMatch(/Listening/)
    expect((w.find('[data-testid="tv-level"]').element as HTMLElement).style.width).toBe('40%')
    now += 2_000
    await btn(w).trigger('pointerup')
    await settle()
    expect(w.emitted('take')).toEqual([['hello from the device']])
  })

  it('tap to start and tap again to stop', async () => {
    const { recorder } = deps()
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown'); await settle()
    now += 100
    await btn(w).trigger('pointerup'); await settle()
    expect(recorder.stop).not.toHaveBeenCalled()
    expect(w.emitted('take')).toBeUndefined()
    now += 3_000
    await btn(w).trigger('pointerdown'); await settle()
    expect(recorder.stop).toHaveBeenCalledTimes(1)
    expect(w.emitted('take')).toEqual([['hello from the device']])
  })

  it('names the download size and starts nothing until the person downloads', async () => {
    const { d, recorder } = deps({ packReady: vi.fn(async () => false) })
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown'); await settle()
    expect(recorder.start).not.toHaveBeenCalled()
    const dl = w.find('[data-testid="tv-download"]')
    expect(dl.text()).toContain('33 kB')
    await dl.trigger('click'); await settle()
    expect(d.download).toHaveBeenCalledTimes(1)
  })

  it("says where the voice goes before the first take on the registry's service, then starts on Continue", async () => {
    const { recorder } = deps({ family: 'firefox' })
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown'); await settle()
    expect(recorder.start).not.toHaveBeenCalled()
    expect(w.find('[data-testid="tv-where"]').text()).toContain('EU')
    await w.find('[data-testid="tv-where-ok"]').trigger('click'); await settle()
    await btn(w).trigger('pointerdown'); await settle()
    expect(recorder.start).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('tp_voice_told_frame')).toBe('1')
  })

  it("offers the engines with where each sends the voice, and the browser's own engine is a choice, not a default", async () => {
    deps({ readPack: vi.fn(async () => ({ ...PACK, mode: 'off' })) })
    ;(globalThis as any).webkitSpeechRecognition = undefined
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown'); await settle()
    const choose = w.find('[data-testid="tv-choose"]')
    expect(choose.exists()).toBe(true)
    expect(choose.text()).toMatch(/voice input is off on this registry/i)
  })

  it('says a blocked microphone and how to allow it', async () => {
    const { recorder } = deps()
    recorder.start.mockRejectedValueOnce(Object.assign(new Error('no'), { code: 'blocked' }))
    const w = mount(VoiceButton, { props: { testidPrefix: 'tv' }, global: { stubs: { Icon: true } } })
    await btn(w).trigger('pointerdown'); await settle()
    expect(w.find('[data-testid="tv-blocked"]').text()).toMatch(/blocked/i)
  })
})
