/**
 * A peer registry's asset address (§FESUITE, the rule RegistryHoverCard has carried since 2026-06-14).
 *
 * A registry card stores its icon SAME-ORIGIN-relative (/static/registry-cards/...: the upload endpoint and the
 * receiving registry's sync normalisation both enforce it). Rendered as-is on another frame's console it resolves
 * against the VIEWER's origin and answers 404 there; resolved against the peer's own public address it is the peer's
 * icon. An absolute address, or a relative one with no host to resolve it against (our own registry), passes through.
 */
import { registryIconSrc, registryImageSrc } from './registryImage'

/**
 * T10: the address a site draws a registry's logo from. A PEER registry: by name from this registry's route (registryIconSrc), whatever its card names and wherever its
 * public address is. THIS registry (isSelf): its own logo stays where it is, a path on its own origin as it is and an absolute address through the registry
 * (resolvePeerAsset). A card that names no icon draws none: undefined is the site's own placeholder (UserAvatar also falls back to the initials when an image fails).
 */
export function registryLogo(name: unknown, icon: string | null | undefined, peerPublicUrl: string | null | undefined, isSelf: boolean): string | undefined {
  if (typeof icon !== 'string' || !icon.trim()) return undefined
  return isSelf ? resolvePeerAsset(icon.trim(), peerPublicUrl) : (registryIconSrc(name) ?? undefined)
}

export function resolvePeerAsset(url: string | null | undefined, peerPublicUrl: string | null | undefined): string | undefined {
  if (!url) return undefined
  // V0663: the peer's asset is drawn from THIS registry (registryImageSrc), which fetched it once through its guard
  if (/^https?:\/\//i.test(url)) return registryImageSrc(url) ?? undefined
  const host = (peerPublicUrl || '').trim()
  if (url.startsWith('/') && /^https?:\/\//i.test(host)) return registryImageSrc(host.replace(/\/+$/, '') + url) ?? undefined
  return url
}
