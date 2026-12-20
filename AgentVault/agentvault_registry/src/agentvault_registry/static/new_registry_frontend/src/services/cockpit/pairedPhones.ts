/**
 * The phones an account has paired (V0687 87-PP). A pairing is an API key that carries the scope `pocket:device`: the
 * Pocket page's "Pair this phone" makes one per press and shows it once as a code, and the account's key list
 * (GET /auth/api-keys, the route the Developer page reads) is where it lives afterwards. A key of any other kind (an
 * MCP connector's, a full key) never counts here: the scope is the only test, the name is only what the page shows.
 */
import type { ApiKey } from '@/services/api/developer'

/** the scope the pairing gives the phone for its push registration, the same string the pairing asks for */
export const PAIR_SCOPE = 'pocket:device'
/** the page names a pairing's key `POCKET FRAME: <device label>`; the list shows the label */
export const PAIR_NAME_PREFIX = 'POCKET FRAME: '
export const NAMELESS_PHONE = 'A phone with no name'

export interface PairedPhone {
  /** the key's id, as the revoke route takes it */
  id: string
  /** what the person called the phone when pairing */
  name: string
  /** ISO time the pairing was made */
  pairedOn: string
  /** ISO time the pairing stops working, or null for one that does not expire */
  expiresOn: string | null
  /** the expiry has passed (the key still sits in the account's list until it is taken away) */
  expired: boolean
  /** ISO time the phone last used its key, or null for one that was never used */
  lastUsed: string | null
}

/** the label a person typed, from the key's description */
export function pairingName(description: string | null | undefined): string {
  const d = String(description ?? '').trim()
  const name = d.startsWith(PAIR_NAME_PREFIX) ? d.slice(PAIR_NAME_PREFIX.length).trim() : d
  return name || NAMELESS_PHONE
}

/** two names are the same phone's when they read the same without case, edge spaces or doubled spaces */
export function sameName(a: string, b: string): boolean {
  const norm = (s: string) => s.trim().replace(/\s+/g, ' ').toLocaleLowerCase()
  return norm(a) === norm(b)
}

function atMs(iso: string | null | undefined): number | null {
  if (!iso) return null
  const t = new Date(iso).getTime()
  return Number.isNaN(t) ? null : t
}

/** the account's key list, narrowed to its pairings, newest first */
export function pairedPhones(keys: ApiKey[] | null | undefined, now: number = Date.now()): PairedPhone[] {
  const out: PairedPhone[] = []
  for (const k of Array.isArray(keys) ? keys : []) {
    if (!k || k.is_active === false) continue
    if (!Array.isArray(k.scopes) || !k.scopes.includes(PAIR_SCOPE)) continue
    const exp = atMs(k.expires_at)
    out.push({
      id: String(k.id),
      name: pairingName(k.description),
      pairedOn: k.created_at,
      expiresOn: exp === null ? null : k.expires_at ?? null,
      expired: exp !== null && exp <= now,
      lastUsed: atMs(k.last_used_at) === null ? null : k.last_used_at ?? null,
    })
  }
  return out.sort((a, b) => (atMs(b.pairedOn) ?? 0) - (atMs(a.pairedOn) ?? 0))
}
