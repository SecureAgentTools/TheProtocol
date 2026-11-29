// V0670 70-V5: the federated index's listed firms, as the one read Discovery's Firms strip and the Work records list share. A registry with no index, an index
// that predates the question and a read that failed are three different states (the caller says a different thing for each).
import { registryConfigWithin } from '@/composables/useRegistryConfig'
import { directoryService } from '@/services/api/directory'
import { firmFromDirectory, type FirmCard, type ThisRegistry } from '@/services/firmCard'

export type FederatedState = 'ready' | 'off' | 'unsupported' | 'failed'
export interface FederatedFirms { state: FederatedState; firms: FirmCard[]; mine: ThisRegistry | null }

export async function loadFederatedFirms(): Promise<FederatedFirms> {
  let mine: ThisRegistry | null = null
  try {
    const cfg: any = await registryConfigWithin(2500)
    const base = String(cfg?.directory_url || '').replace(/\/+$/, '')
    mine = { name: cfg?.self?.name || null, origin: cfg?.self?.public_url || null }
    if (cfg?.directory_discovery_enabled !== true || !base) return { state: 'off', firms: [], mine }
    const out = await directoryService.organizations(base, 200)
    if (!out.supported) return { state: 'unsupported', firms: [], mine }
    return { state: 'ready', firms: out.edges.map(firmFromDirectory), mine }
  } catch {
    return { state: 'failed', firms: [], mine }
  }
}
