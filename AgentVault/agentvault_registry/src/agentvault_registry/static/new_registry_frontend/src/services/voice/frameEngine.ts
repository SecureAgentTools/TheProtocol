/**
 * V0677 77-M1: tier B, the frame's own speech service (77-M5 builds it; this client speaks the shape stated here, and
 * its tests use a double of it). A take of at most MAX_TAKE_SECONDS goes to THIS registry only, as one 16 kHz mono 16-bit
 * WAV, to SPEECH_TRANSCRIBE_ROUTE with the take's language in X-Speech-Language; the answer is { text }. The service holds
 * the take in memory and drops it when the text is made. A busy service (429 or 503) is said as busy.
 */
import { MAX_TAKE_SECONDS, TARGET_RATE } from './recorder'

export const SPEECH_TRANSCRIBE_ROUTE = '/speech/transcribe'   // under the API base: /api/v1/speech/transcribe

export class FrameBusy extends Error {
  constructor() { super('the speech service is busy, try again') }
}

export function encodeWav(samples: Float32Array, rate = TARGET_RATE): ArrayBuffer {
  const buf = new ArrayBuffer(44 + samples.length * 2)
  const v = new DataView(buf)
  const str = (o: number, s: string) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)) }
  str(0, 'RIFF'); v.setUint32(4, 36 + samples.length * 2, true); str(8, 'WAVE')
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true)
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true)
  str(36, 'data'); v.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    v.setInt16(44 + i * 2, s < 0 ? -32768 : Math.round(s * 32767), true)
  }
  return buf
}

type Post = (url: string, body: Blob, cfg: { headers: Record<string, string> }) => Promise<{ data: { text?: string } }>

export async function transcribeOnFrame(take: Float32Array, language: string, post: Post): Promise<string> {
  if (take.length > TARGET_RATE * MAX_TAKE_SECONDS) throw new Error(`a take is at most ${MAX_TAKE_SECONDS} seconds`)
  const body = new Blob([encodeWav(take)], { type: 'audio/wav' })
  try {
    const res = await post(SPEECH_TRANSCRIBE_ROUTE, body, { headers: { 'Content-Type': 'audio/wav', 'X-Speech-Language': language } })
    return String(res?.data?.text || '').trim()
  } catch (e: any) {
    const status = e?.response?.status
    if (status === 429 || status === 503) throw new FrameBusy()
    throw e
  }
}
