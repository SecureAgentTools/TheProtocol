/**
 * V0683 83-PB: the console's reads of a machine's physical profile (GET /api/v1/physical/agents/{did}) and of an agent's
 * compute workload (GET /api/v1/compute/agents/{did}). Each route answers only where the frame serves its extension;
 * callers ask only then (composables/usePhysicalProfiles.ts, composables/useComputeWorkloads.ts).
 *
 * The physical read goes through the API client so a signed-in owner, or a party to an agreement with the machine,
 * carries their token and reads the machine's state word; anyone else reads whether it is available. One promise per DID
 * for the page's life; "none" is an answer (no card, or no extension on it), a failed read is not and is read again on
 * the next mount. The physical read asks with optional=true, so an ordinary agent answers 200 "none" and not 404; a 404
 * is still named as an answer, so the client shows no general notice over the page for it.
 */
import { apiClient } from '@/services/api/client'
import type { PhysicalRead } from '@/services/physical/physicalCard'
import type { ComputeRead } from '@/services/compute/computeCard'

export type ExtensionReadState<T> = { state: 'ok'; read: T } | { state: 'none' } | { state: 'failed' }

function cachedRead<T>(cache: Map<string, Promise<ExtensionReadState<T>>>, path: string, did: string,
                       params?: Record<string, unknown>): Promise<ExtensionReadState<T>> {
  const key = (did || '').trim()
  if (!key.startsWith('did:')) return Promise.resolve({ state: 'none' })
  const hit = cache.get(key)
  if (hit) return hit
  const p: Promise<ExtensionReadState<T>> = apiClient.get(`${path}/${encodeURIComponent(key)}`,
    { expectedStatuses: [404], ...(params ? { params } : {}) })
    .then((r): ExtensionReadState<T> => {
      const d = r?.data
      return d && typeof d === 'object' && d.agent_did && d.profile !== 'none' ? { state: 'ok', read: d as T } : { state: 'none' }
    })
    .catch((e: any): ExtensionReadState<T> => {
      if (e?.response?.status === 404) return { state: 'none' }
      cache.delete(key)
      return { state: 'failed' }
    })
  cache.set(key, p)
  return p
}

const physicalCache = new Map<string, Promise<ExtensionReadState<PhysicalRead>>>()
const computeCache = new Map<string, Promise<ExtensionReadState<ComputeRead>>>()

export function readPhysicalAgent(did: string): Promise<ExtensionReadState<PhysicalRead>> {
  return cachedRead(physicalCache, '/physical/agents', did, { optional: true })
}

export function readComputeAgent(did: string): Promise<ExtensionReadState<ComputeRead>> {
  return cachedRead(computeCache, '/compute/agents', did)
}

/** Tests only. */
export function _resetExtensionReads(): void { physicalCache.clear(); computeCache.clear() }
