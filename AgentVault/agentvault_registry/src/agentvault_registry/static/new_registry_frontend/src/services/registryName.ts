/**
 * V0672 72-OP3 (order gwo_638e07c16d3571d6d28518e6): one name per registry, the signed card's. Pure, beside the registry config
 * reader rather than in it (54 tests stand that module in, and a name rule must not depend on a stand-in).
 */
import type { RegistryConfig } from '@/composables/useRegistryConfig'

/** V0672 72-OP3: the name a person reads for this registry: its signed card's display name (the frame manifest's own entry),
 *  else `registry_name`. On a cloud operator `registry_name` is its container's label (REGISTRY_NAME, `cloud-op-shenzhen`),
 *  which its public header, its governance page and its onboarding showed while its card says "Shenzhen". */
export function registryDisplayName(c: Pick<RegistryConfig, 'self' | 'registry_name'> | null | undefined): string {
  return String(c?.self?.display_name || c?.registry_name || '').trim()
}

/** V0672 72-OP3: every name this registry goes by (its card's name and display name, its key, its container label), lower
 *  case, so a list from elsewhere (the federated index) recognises it as itself under any of them. */
export function registrySelfNames(c: Pick<RegistryConfig, 'self' | 'registry_name'> | null | undefined): Set<string> {
  const out = new Set<string>()
  for (const v of [c?.self?.name, c?.self?.display_name, c?.self?.key, c?.registry_name]) {
    const s = String(v || '').trim().toLowerCase()
    if (s) out.add(s)
  }
  return out
}
