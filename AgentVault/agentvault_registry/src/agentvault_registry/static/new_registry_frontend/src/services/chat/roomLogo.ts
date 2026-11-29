/**
 * V0670 70-C6 (order gwo_d70b46ba): the logo a room shows, as the registry answers it (its own, else its organization's;
 * a copy the one its host states). Hosted like an organization's logo (V0657: a logo on another host is never shown):
 * the console loads a path on this registry, or on a copy an https address the registry kept from the room's host, and
 * only under the two places a registry serves logos from. Anything else draws today's icon.
 */
const LOGO_PATHS = ['/api/v1/chat/rooms/', '/api/v1/organizations/']

export function safeRoomLogo(logo: string | null | undefined): string | null {
  const v = String(logo || '').trim()
  if (!v) return null
  if (v.startsWith('/')) return !v.startsWith('//') && LOGO_PATHS.some((p) => v.startsWith(p)) ? v : null
  let u: URL
  try { u = new URL(v) } catch { return null }
  if (u.protocol !== 'https:' || u.username || u.password) return null
  return LOGO_PATHS.some((p) => u.pathname.startsWith(p)) ? u.toString() : null
}
