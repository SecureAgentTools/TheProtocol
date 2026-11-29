/** V0677 77-M2/M3: the words the microphone button and the microphone settings share: each engine says where the voice goes. */
import type { EngineOffer } from '@/services/voice/engines'

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export function sizeWords(bytes: number): string {
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`
  return `${Math.max(1, Math.round(bytes / 1e3))} kB`
}

export function offerWords(o: EngineOffer, t: T, tp: TP): string {
  if (o.id === 'device') return o.waitSeconds && o.waitSeconds > 6
    ? tp('voice.button.offerDeviceSlow', 'On this device: your voice stays here (about {n} seconds for a five-second take in this browser)', { n: o.waitSeconds })
    : t('voice.button.offerDevice', 'On this device: your voice stays here')
  if (o.id === 'frame') return tp('voice.button.offerFrame', 'On {registry}: your voice goes to this registry only', { registry: o.registryName || t('voice.button.thisRegistry', 'this registry') })
  return t('voice.button.offerBrowser', "Your browser's own engine: your voice goes to your browser's maker")
}
