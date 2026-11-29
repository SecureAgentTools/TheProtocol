/**
 * V0663 (order gwo_e3187dbb237a06e8261c1dfc): where the console draws an outside image from (a peer registry's logo, a
 * developer's avatar, a flare logo). Never the address a record names: every reader's browser dialled it, and whoever
 * runs that host learned who looked. The registry this console talks to serves an address one of its records names,
 * fetched once through its outbound guard (GET /public/images?src=; a card icon has its own route, cardIconSrc).
 *   - an absolute http(s) address, or a data:image one: the registry's route;
 *   - a path on this origin (the registry's own routes and static files): as it is;
 *   - anything else (scheme-relative, javascript:, another data: type): null, which draws the initial.
 */
import { config } from '@/config'

/** T10: the server's key for a registry name (core/federation_view.key_of): lower case, every run of other characters one '-', no '-' at either end. */
export function registryKey(name: unknown): string {
  return typeof name === 'string' ? name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') : ''
}

/**
 * T10 (Batch B P5 O2): a PEER registry's logo, by NAME: GET /public/registry-cards/{name}/icon, which this registry serves from the peer's own icon (read over the
 * federation channel it already trusts) or through its outbound guard. Never the address the peer's card names: a peer on this registry's own host resolves to a private
 * address in its container and the guard refuses it. The key is reduced as the server reduces it, so the name can carry no address and no path.
 */
export function registryIconSrc(name: unknown): string | null {
  const key = registryKey(name)
  return key ? `${config.api.baseURL}/public/registry-cards/${key}/icon` : null
}

export function registryImageSrc(address: unknown): string | null {
  if (typeof address !== 'string') return null
  const a = address.trim()
  if (!a) return null
  if (a.startsWith('/')) return a.startsWith('//') ? null : a
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  if (origin && a.startsWith(`${origin}/`)) return a
  if (!/^(https?:\/\/|data:image\/)/i.test(a)) return null
  return `${config.api.baseURL}/public/images?src=${encodeURIComponent(a)}`
}
