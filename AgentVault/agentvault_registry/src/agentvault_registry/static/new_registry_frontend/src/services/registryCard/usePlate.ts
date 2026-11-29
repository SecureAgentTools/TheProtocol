/**
 * V0677 77-KP: a card's plates, computed in this browser and kept for a while, so the hover card can show a plate that
 * verified when the card was opened (DESIGN_2026-11-25_REGISTRY_CARD.md, Console, "The plate"). The hover never fetches:
 * it draws only what a verification already earned, and nothing for a registry it has not seen verified.
 */
import { ref, watch, type Ref } from 'vue'
import { whenFrameManifest } from '@/composables/useFrameManifest'
import { fetchJson, loadLicenceChain } from '@/services/regulator/licenceAnchor'
import { cardPlates, regulatorFramePlate, type PlateDeps, type RegulatedPlate, type RegulatorFramePlate } from './plate'
import { viaRegistry } from './frameDocuments'

const TTL_MS = 10 * 60 * 1000
interface Entry { plates: RegulatedPlate[], frame: RegulatorFramePlate | null, at: number }
const cache = new Map<string, Entry>()

const norm = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')

/** The cache key of a card or a topology row: its trust domain, else its registry name. */
export function plateKey(o: { trust_domain?: string | null, trustDomain?: string | null, name?: string | null, identity?: any } | null | undefined): string {
  if (!o) return ''
  return norm(o.identity?.trust_domain || o.trust_domain || o.trustDomain || o.identity?.registry_name || o.name)
}

/** What a verification already earned for this registry, while it is fresh; null otherwise. */
export function cachedPlates(key: string, now: number = Date.now()): Entry | null {
  const e = key ? cache.get(key) : undefined
  if (!e || now - e.at > TTL_MS) return null
  return e
}

export function rememberPlates(key: string, plates: RegulatedPlate[], frame: RegulatorFramePlate | null, now: number = Date.now()): void {
  if (key) cache.set(key, { plates, frame, at: now })
}

async function defaultDeps(): Promise<PlateDeps> {
  const manifest = await whenFrameManifest().catch(() => null)
  const frames = [manifest?.self, ...(manifest?.peers ?? [])].filter(Boolean)
    .map((f: any) => ({ trust_domain: f.trust_domain ?? null, public_url: f.public_url ?? null }))
  // V0677 77-KH: a known frame's documents through this registry, never a cross-origin read that a host without CORS refuses
  return { frames, fetchJson: viaRegistry(frames, { fetch: fetchJson }), licenceChain: (l) => loadLicenceChain(l, (f) => viaRegistry(f, { fetch: fetchJson })) }
}

export function useCardPlate(card: Ref<unknown>, deps?: () => Promise<PlateDeps>) {
  const plates = ref<RegulatedPlate[]>([])
  const frame = ref<RegulatorFramePlate | null>(null)
  const pending = ref(false)
  let run = 0
  watch(card, async (c) => {
    const mine = ++run
    plates.value = []
    frame.value = null
    if (!c || typeof c !== 'object') return
    pending.value = true
    try {
      const d = await (deps ? deps() : defaultDeps())
      const [results, own] = await Promise.all([cardPlates(c, d), regulatorFramePlate(c, d).catch(() => null)])
      if (mine !== run) return
      plates.value = results.map((r) => r.plate).filter((p): p is RegulatedPlate => !!p)
      frame.value = own
      for (const k of new Set([plateKey(c as any), norm((c as any)?.identity?.registry_name)])) rememberPlates(k, plates.value, own)
    } catch {
      if (mine === run) { plates.value = []; frame.value = null }
    } finally {
      if (mine === run) pending.value = false
    }
  }, { immediate: true })
  return { plates, frame, pending }
}
