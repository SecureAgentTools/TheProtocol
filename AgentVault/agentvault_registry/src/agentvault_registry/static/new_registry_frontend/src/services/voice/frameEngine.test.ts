// V0677 77-M1: tier B, the frame's own speech service (77-M5 serves it; until it lands this is a double of its stated
// shape): a take of at most 60 seconds goes to this registry only, as 16 kHz mono WAV, and a busy service says so.
import { describe, it, expect, vi } from 'vitest'
import { encodeWav, transcribeOnFrame, FrameBusy, SPEECH_TRANSCRIBE_ROUTE } from './frameEngine'

describe('the frame engine', () => {
  it('writes a 16 kHz mono 16-bit WAV', () => {
    const wav = new DataView(encodeWav(new Float32Array([0, 1, -1, 0.5]), 16_000))
    const tag = (o: number) => String.fromCharCode(wav.getUint8(o), wav.getUint8(o + 1), wav.getUint8(o + 2), wav.getUint8(o + 3))
    expect(tag(0)).toBe('RIFF')
    expect(tag(8)).toBe('WAVE')
    expect(wav.getUint16(22, true)).toBe(1)          // one channel
    expect(wav.getUint32(24, true)).toBe(16_000)
    expect(wav.getUint16(34, true)).toBe(16)
    expect(wav.getUint32(40, true)).toBe(8)          // four samples, two bytes each
    expect([wav.getInt16(44, true), wav.getInt16(46, true), wav.getInt16(48, true)]).toEqual([0, 32767, -32768])
  })

  it('posts the take to this registry and returns its text', async () => {
    const post = vi.fn(async () => ({ data: { text: ' hello there ' } }))
    expect(await transcribeOnFrame(new Float32Array(1600), 'de', post)).toBe('hello there')
    const [route, body, cfg] = post.mock.calls[0] as any[]
    expect(route).toBe(SPEECH_TRANSCRIBE_ROUTE)
    expect(route.startsWith('/') && !route.startsWith('//')).toBe(true)
    expect(body).toBeInstanceOf(Blob)
    expect(cfg.headers['Content-Type']).toBe('audio/wav')
    expect(cfg.headers['X-Speech-Language']).toBe('de')
  })

  it('says busy when the service is busy, and refuses a take longer than 60 seconds before sending it', async () => {
    const busy = vi.fn(async () => { const e: any = new Error('busy'); e.response = { status: 503 }; throw e })
    await expect(transcribeOnFrame(new Float32Array(1600), 'en', busy)).rejects.toBeInstanceOf(FrameBusy)
    const post = vi.fn()
    await expect(transcribeOnFrame(new Float32Array(16_000 * 61), 'en', post as any)).rejects.toThrow(/60 seconds/)
    expect(post).not.toHaveBeenCalled()
  })
})
