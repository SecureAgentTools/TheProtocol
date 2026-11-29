// V0677 77-M1: a take is held in the page's memory only, at 16 kHz mono, stops itself at 60 seconds, and is dropped once
// it is handed on; the level the button shows is the take's own loudness.
import { describe, it, expect, vi, afterEach } from 'vitest'
import { downmixResample, rmsLevel, createRecorder, MAX_TAKE_SECONDS, TARGET_RATE } from './recorder'

afterEach(() => { vi.useRealTimers() })

describe('the take', () => {
  it('folds channels to one and resamples to 16 kHz', () => {
    const left = new Float32Array(48_000).fill(0.5)
    const right = new Float32Array(48_000).fill(-0.5)
    const out = downmixResample([left, right], 48_000)
    expect(TARGET_RATE).toBe(16_000)
    expect(out.length).toBe(16_000)
    expect(Math.max(...Array.from(out.slice(0, 100)).map(Math.abs))).toBeLessThan(1e-6)
    const mono = downmixResample([new Float32Array([0, 1, 0, -1, 0, 1, 0, -1])], 16_000)
    expect(Array.from(mono)).toEqual([0, 1, 0, -1, 0, 1, 0, -1])
  })

  it('measures the level between 0 and 1', () => {
    expect(rmsLevel(new Float32Array(100))).toBe(0)
    expect(rmsLevel(new Float32Array(100).fill(1))).toBe(1)
    expect(rmsLevel(new Float32Array(100).fill(0.25))).toBeCloseTo(0.25, 5)
  })
})

function fakeAudio(rate = 16_000) {
  const track = { stop: vi.fn() }
  const stream = { getTracks: () => [track] }
  let onaudio: ((ev: any) => void) | null = null
  const node = {
    connect: vi.fn(), disconnect: vi.fn(),
    set onaudioprocess(f: any) { onaudio = f }, get onaudioprocess() { return onaudio },
  }
  const ctx = {
    sampleRate: rate, destination: {},
    createMediaStreamSource: vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() })),
    createScriptProcessor: vi.fn(() => node),
    close: vi.fn(async () => {}),
  }
  const feed = (samples: Float32Array) => onaudio?.({ inputBuffer: { numberOfChannels: 1, getChannelData: () => samples } })
  return { track, stream, ctx, feed, getUserMedia: vi.fn(async () => stream), AudioContext: vi.fn(function () { return ctx }) as any }
}

describe('the recorder', () => {
  it('asks for the microphone only, collects the take, and lets go of the device when it stops', async () => {
    const a = fakeAudio()
    const rec = createRecorder({ getUserMedia: a.getUserMedia as any, AudioContext: a.AudioContext })
    const levels: number[] = []
    await rec.start({ onLevel: (l) => levels.push(l) })
    expect(a.getUserMedia).toHaveBeenCalledWith({ audio: true, video: false })
    a.feed(new Float32Array(4096).fill(0.5))
    a.feed(new Float32Array(4096).fill(0.5))
    const take = await rec.stop()
    expect(take.length).toBe(8192)
    expect(levels.length).toBe(2)
    expect(a.track.stop).toHaveBeenCalled()
    expect(a.ctx.close).toHaveBeenCalled()
    expect((await rec.stop()).length).toBe(0)   // nothing is kept once handed on
  })

  it('stops by itself at 60 seconds and says so', async () => {
    vi.useFakeTimers()
    const a = fakeAudio()
    const rec = createRecorder({ getUserMedia: a.getUserMedia as any, AudioContext: a.AudioContext })
    const capped = vi.fn()
    await rec.start({ onCap: capped })
    expect(MAX_TAKE_SECONDS).toBe(60)
    vi.advanceTimersByTime(59_999)
    expect(capped).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(capped).toHaveBeenCalledTimes(1)
  })

  it('reports a refused microphone as refused, and holds nothing', async () => {
    const a = fakeAudio()
    a.getUserMedia.mockRejectedValueOnce(Object.assign(new Error('no'), { name: 'NotAllowedError' }))
    const rec = createRecorder({ getUserMedia: a.getUserMedia as any, AudioContext: a.AudioContext })
    await expect(rec.start({})).rejects.toMatchObject({ code: 'blocked' })
    expect((await rec.stop()).length).toBe(0)
  })
})
