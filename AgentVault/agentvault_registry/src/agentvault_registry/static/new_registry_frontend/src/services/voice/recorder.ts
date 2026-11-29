/**
 * V0677 77-M1: the take, held in this page's memory only. The microphone's samples are collected while the person talks,
 * folded to one channel at 16 kHz (what Whisper reads), and handed on once; the recorder keeps nothing after stop()
 * returns, and lets go of the microphone at once. A take stops by itself at MAX_TAKE_SECONDS. Nothing is written to
 * storage, on the device or anywhere else (the design's rule 4).
 */

export const TARGET_RATE = 16_000
export const MAX_TAKE_SECONDS = 60

export class MicrophoneRefused extends Error {
  constructor(public code: 'blocked' | 'absent' | 'failed', message: string) { super(message) }
}

/** One channel at 16 kHz: the channels averaged, then resampled by linear interpolation. */
export function downmixResample(channels: Float32Array[], fromRate: number, toRate = TARGET_RATE): Float32Array {
  if (channels.length === 0) return new Float32Array(0)
  const n = channels[0].length
  const mono = new Float32Array(n)
  for (const ch of channels) for (let i = 0; i < n; i++) mono[i] += ch[i] / channels.length
  if (fromRate === toRate) return mono
  const outLen = Math.floor((n * toRate) / fromRate)
  const out = new Float32Array(outLen)
  const step = fromRate / toRate
  for (let i = 0; i < outLen; i++) {
    const x = i * step
    const i0 = Math.floor(x)
    const i1 = Math.min(i0 + 1, n - 1)
    out[i] = mono[i0] + (mono[i1] - mono[i0]) * (x - i0)
  }
  return out
}

/** The loudness of a chunk, 0 to 1 (root mean square). */
export function rmsLevel(samples: Float32Array): number {
  if (samples.length === 0) return 0
  let sum = 0
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]
  return Math.min(1, Math.sqrt(sum / samples.length))
}

export interface RecorderDeps {
  getUserMedia: (c: MediaStreamConstraints) => Promise<MediaStream>
  AudioContext: new () => AudioContext
}

export interface StartOptions {
  onLevel?: (level: number) => void
  onCap?: () => void
}

export function createRecorder(deps: RecorderDeps) {
  let chunks: Float32Array[] = []
  let rate = TARGET_RATE
  let stream: MediaStream | null = null
  let ctx: AudioContext | null = null
  let source: MediaStreamAudioSourceNode | null = null
  let node: ScriptProcessorNode | null = null
  let cap: ReturnType<typeof setTimeout> | null = null

  async function start(opts: StartOptions): Promise<void> {
    chunks = []
    try {
      stream = await deps.getUserMedia({ audio: true, video: false })
    } catch (e: any) {
      const name = e?.name || ''
      if (name === 'NotAllowedError' || name === 'SecurityError') throw new MicrophoneRefused('blocked', 'the microphone is blocked for this site')
      if (name === 'NotFoundError' || name === 'OverconstrainedError') throw new MicrophoneRefused('absent', 'no microphone was found')
      throw new MicrophoneRefused('failed', 'the microphone could not be opened')
    }
    ctx = new deps.AudioContext()
    rate = ctx.sampleRate
    source = ctx.createMediaStreamSource(stream)
    node = ctx.createScriptProcessor(4096, 1, 1)
    node.onaudioprocess = (ev: AudioProcessingEvent) => {
      const chans: Float32Array[] = []
      for (let c = 0; c < ev.inputBuffer.numberOfChannels; c++) chans.push(new Float32Array(ev.inputBuffer.getChannelData(c)))
      const mono = downmixResample(chans, 1, 1)
      chunks.push(mono)
      opts.onLevel?.(rmsLevel(mono))
    }
    source.connect(node)
    node.connect(ctx.destination)
    cap = setTimeout(() => { opts.onCap?.() }, MAX_TAKE_SECONDS * 1000)
  }

  /** Stop, let go of the microphone, and hand the take on once (16 kHz mono); a second call returns nothing. */
  async function stop(): Promise<Float32Array> {
    if (cap) { clearTimeout(cap); cap = null }
    try { node?.disconnect() } catch { /* already */ }
    try { source?.disconnect() } catch { /* already */ }
    stream?.getTracks().forEach(t => t.stop())
    try { await ctx?.close() } catch { /* already */ }
    const n = chunks.reduce((s, c) => s + c.length, 0)
    const all = new Float32Array(n)
    let o = 0
    for (const c of chunks) { all.set(c, o); o += c.length }
    chunks = []
    stream = null; ctx = null; source = null; node = null
    return n === 0 ? all : downmixResample([all], rate)
  }

  return { start, stop }
}
