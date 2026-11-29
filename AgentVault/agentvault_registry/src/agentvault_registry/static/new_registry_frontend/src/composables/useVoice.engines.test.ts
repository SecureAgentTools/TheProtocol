/**
 * V0677 77-M1: useVoice behind three engines, private first. A press never starts the browser's own engine unless the
 * person chose it; the device engine runs only on a downloaded, checked pack; the frame engine sends the take to this
 * registry only; a blocked microphone is said as blocked. No request leaves the page while the device engine listens
 * and transcribes.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'

const sr = vi.hoisted(() => {
  const started = vi.fn()
  class FakeSR { lang = ''; interimResults = false; continuous = false; onresult: any; onerror: any; onend: any
    start() { started() } stop() { this.onend?.() } }
  ;(globalThis as any).webkitSpeechRecognition = FakeSR
  return { started }
})

import { useVoice, configureVoice, resetVoiceForTests } from './useVoice'
import { PACK } from '@/services/voice/speechPack.fixture'

function withVoice() {
  let voice!: ReturnType<typeof useVoice>
  mount(defineComponent({ setup() { voice = useVoice(); return () => h('div') } }))
  return voice
}

const flush = async () => { for (let i = 0; i < 6; i++) { await Promise.resolve(); await nextTick() } }

function deps(o: Record<string, any> = {}) {
  const recorder = { start: vi.fn(async () => {}), stop: vi.fn(async () => new Float32Array(16_000)) }
  const device = { load: vi.fn(async () => {}), transcribe: vi.fn(async () => 'hello from the device'), close: vi.fn() }
  const post = vi.fn(async () => ({ data: { text: 'hello from the frame' } }))
  const d = {
    readPack: vi.fn(async () => PACK), packReady: vi.fn(async () => true), download: vi.fn(async () => {}),
    recorder: () => recorder, device, post, family: 'chromium', phone: false, isolated: false, locale: () => 'de', ...o,
  }
  configureVoice(d as any)
  return { d, recorder, device, post }
}

beforeEach(() => { localStorage.clear(); resetVoiceForTests(); sr.started.mockClear() })

describe('useVoice, the engines', () => {
  it("never starts the browser's own engine by itself: with no engine on offer it asks the person", async () => {
    deps({ readPack: vi.fn(async () => ({ ...PACK, mode: 'off' })) })
    const voice = withVoice()
    voice.start(() => {})
    await flush()
    expect(sr.started).not.toHaveBeenCalled()
    expect(voice.need.value).toBe('choose')
  })

  it("uses the browser's own engine only once the person chose it", async () => {
    deps({ readPack: vi.fn(async () => ({ ...PACK, mode: 'off' })) })
    const voice = withVoice()
    voice.setEngine('browser')
    voice.start(() => {})
    await flush()
    expect(sr.started).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('tp_voice_engine')).toBe('browser')
  })

  it('asks for the download, naming its size, before the device engine runs', async () => {
    const { d, recorder } = deps({ packReady: vi.fn(async () => false) })
    const voice = withVoice()
    voice.start(() => {})
    await flush()
    expect(recorder.start).not.toHaveBeenCalled()
    expect(voice.need.value).toBe('download')
    expect(voice.packSize.value).toBe(900 + 21_600 + 2 + 10_100)
    await voice.download()
    expect(d.download).toHaveBeenCalledTimes(1)
    expect(voice.need.value).toBe(null)
  })

  it('makes text on the device in the take language, with no request while it listens and transcribes', async () => {
    const { recorder, device, post } = deps()
    const fetchSpy = vi.spyOn(globalThis, 'fetch' as any)
    const voice = withVoice()
    const heard = vi.fn()
    voice.start(heard)
    await flush()
    expect(recorder.start).toHaveBeenCalledTimes(1)
    expect(voice.listening.value).toBe(true)
    voice.stop()
    await flush()
    expect(device.load).toHaveBeenCalledWith(expect.objectContaining({ mode: 'device+frame' }), 'tiny')
    expect(device.transcribe).toHaveBeenCalledWith(expect.any(Float32Array), 'de')
    expect(heard).toHaveBeenCalledWith('hello from the device')
    expect(post).not.toHaveBeenCalled()
    expect(fetchSpy).not.toHaveBeenCalled()
    expect(voice.listening.value).toBe(false)
    fetchSpy.mockRestore()
  })

  it('sends the take to this registry on the frame engine (Firefox here), and to nowhere else', async () => {
    const { post, device } = deps({ family: 'firefox' })
    const voice = withVoice()
    const heard = vi.fn()
    voice.start(heard)
    await flush()
    voice.stop()
    await flush()
    expect(post).toHaveBeenCalledTimes(1)
    expect((post.mock.calls[0] as any[])[0]).toBe('/speech/transcribe')
    expect(device.transcribe).not.toHaveBeenCalled()
    expect(heard).toHaveBeenCalledWith('hello from the frame')
  })

  it('says a blocked microphone as blocked and keeps nothing', async () => {
    const { recorder } = deps()
    recorder.start.mockRejectedValueOnce(Object.assign(new Error('no'), { code: 'blocked' }))
    const voice = withVoice()
    voice.start(() => {})
    await flush()
    expect(voice.need.value).toBe('blocked')
    expect(voice.listening.value).toBe(false)
  })

  it('takes the per-take language over the console language', async () => {
    const { device } = deps()
    const voice = withVoice()
    voice.setTakeLanguage('fr')
    voice.start(() => {})
    await flush()
    voice.stop()
    await flush()
    expect(device.transcribe).toHaveBeenCalledWith(expect.any(Float32Array), 'fr')
  })
})
