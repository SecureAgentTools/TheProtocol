/**
 * V0677 77-M1: the three engines behind useVoice, private first (design 8, as amended after 77-M0's measurements).
 *
 *   device   (tier A) Whisper on this device, in a worker: the audio goes nowhere
 *   frame    (tier B) this registry's own speech service (77-M5): the audio goes to this registry, by name, and nowhere else
 *   browser  (tier C) the browser's built-in engine: the audio goes to the browser's vendor; only ever an explicit choice
 *
 * The default follows the browser, as measured for a five-second take: a desktop Chromium takes the device with `tiny`
 * (`base` only where the page is cross-origin isolated); Firefox, WebKit and every phone take the frame where the
 * registry offers it. Where it does not, there is no default: the device is offered with the wait this browser measured,
 * in words, and never started unannounced. The browser engine is never a default.
 */
import type { ModelSize, SpeechPack } from './speechPack'

export type EngineId = 'device' | 'frame' | 'browser'
export type BrowserFamily = 'chromium' | 'firefox' | 'webkit' | 'other'
export type AudioGoesTo = 'nowhere' | 'registry' | 'browser-vendor'

export interface EngineOffer {
  id: EngineId
  available: boolean
  audioGoesTo: AudioGoesTo
  model?: ModelSize
  /** seconds 77-M0 measured for a five-second take in this browser (the device engine) */
  waitSeconds?: number
  registryName?: string | null
}

export interface EngineContext {
  pack: SpeechPack
  family: BrowserFamily
  phone: boolean
  isolated: boolean
  /** the browser has a built-in speech engine (Web Speech API) */
  browserEngine: boolean
}

export function browserFamily(ua: string): BrowserFamily {
  if (/Firefox\/|FxiOS\//.test(ua)) return 'firefox'
  if (/Chrome\/|Chromium\/|Edg\/|CriOS\//.test(ua) && !/CriOS\//.test(ua)) return 'chromium'
  if (/AppleWebKit\//.test(ua) && /Safari\//.test(ua)) return 'webkit'
  return 'other'
}

export function isPhone(ua: string, maxTouchPoints = 0): boolean {
  if (/iPhone|iPod|Android.*Mobile|Mobile Safari|Windows Phone/.test(ua)) return true
  return /iPad|Android/.test(ua) && maxTouchPoints > 0
}

/** `base` only on a desktop Chromium whose page is cross-origin isolated; `tiny` everywhere else (77-M0). */
export function modelFor(family: BrowserFamily, phone: boolean, isolated: boolean): ModelSize {
  return family === 'chromium' && !phone && isolated ? 'base' : 'tiny'
}

/** 77-M0's measured time to text for a five-second take, rounded up (sessionlogs2026/handins_v0677/77-M0.md). */
const MEASURED: Record<BrowserFamily, Record<string, number>> = {
  chromium: { tiny: 3, base: 6, 'tiny/isolated': 2, 'base/isolated': 3 },
  firefox: { tiny: 24, base: 57, 'tiny/isolated': 10, 'base/isolated': 22 },
  webkit: { tiny: 8, base: 13, 'tiny/isolated': 12, 'base/isolated': 11 },
  other: { tiny: 24, base: 57, 'tiny/isolated': 10, 'base/isolated': 22 },
}

export function measuredWaitSeconds(family: BrowserFamily, model: ModelSize, isolated: boolean): number {
  return MEASURED[family][isolated ? `${model}/isolated` : model]
}

export function engineOffers(ctx: EngineContext): EngineOffer[] {
  const { pack } = ctx
  const model = modelFor(ctx.family, ctx.phone, ctx.isolated)
  const deviceOn = pack.mode !== 'off' && !!pack.runtime && !!pack.models[model]
  const frameOn = pack.mode === 'device+frame' && pack.frame.available
  return [
    { id: 'device', available: deviceOn, audioGoesTo: 'nowhere', model,
      waitSeconds: measuredWaitSeconds(ctx.family, model, ctx.isolated) },
    { id: 'frame', available: frameOn, audioGoesTo: 'registry', registryName: pack.frame.registry_name },
    { id: 'browser', available: ctx.browserEngine, audioGoesTo: 'browser-vendor' },
  ]
}

/** The engine a take uses when the person chose none; null = ask (never the browser engine, never a long wait unannounced). */
export function defaultEngine(ctx: EngineContext): EngineId | null {
  const offers = engineOffers(ctx)
  const on = (id: EngineId) => offers.find(o => o.id === id)!.available
  const slow = ctx.phone || ctx.family !== 'chromium'
  if (slow) return on('frame') ? 'frame' : null
  return on('device') ? 'device' : on('frame') ? 'frame' : null
}
