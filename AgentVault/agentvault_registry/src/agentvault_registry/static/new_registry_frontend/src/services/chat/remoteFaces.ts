/**
 * V0670 70-C9: the face of a principal on ANOTHER registry (a line, a seat), decided in one place.
 *
 * An AGENT on another registry is drawn from the card the federation mirrors here, found by the DID in its remote address and drawn by the one rule every view
 * uses for an agent's face (participants.resolveIdentity, services/agentAvatar.ts): with no mirror the by-DID read answers nothing and the initial stays.
 * A PERSON has no card: their HOME registry states their public identity (the flare they wear) with their line or their seat; it reaches the console as `identity`
 * (a seat) or `sender_identity` (a line) and is drawn as the flare ring on the initial, handed to UserAvatar in the same shape resolveDeveloper builds. No image
 * address is ever taken from it: the only way the console draws an image from another host is the card-icon rule (V0662 item 14), and a person has no card, so no
 * path for a viewer's browser to call a third party is added. Nothing resolvable: the initial (the third state).
 */
export type RemoteFace =
  | { kind: 'agent'; did: string }
  | { kind: 'person'; user: Record<string, any> }
  | { kind: 'initial' }

/** The DID in a remote address (`did:...@https://their.registry`), or null for a person's address. */
export function remoteAgentDid(address: unknown): string | null {
  if (typeof address !== 'string') return null
  const at = address.lastIndexOf('@')
  const id = (at > 0 ? address.slice(0, at) : address).trim()
  return /^did:[a-z0-9]+:\S+$/i.test(id) ? id : null
}

const STATED = ['flare_tier', 'flare_granted_at', 'flare_display_name', 'flare_tagline', 'flare_accent_color', 'selected_encirclement_flare',
  'flare_encirclement_variant', 'flare_encirclement_overlay', 'selected_corner_flare', 'flare_corner_variant'] as const

/** The user object UserAvatar takes for a person from the identity their home stated; null when none states a tier (a person with no flare is drawn by their initial). */
export function statedUser(identity: unknown): Record<string, any> | null {
  if (!identity || typeof identity !== 'object') return null
  const src = identity as Record<string, unknown>
  if (typeof src.flare_tier !== 'string' || !src.flare_tier.trim()) return null
  const user: Record<string, any> = {}
  for (const k of STATED) {
    const v = src[k]
    user[k] = typeof v === 'string' && v.trim() ? v : null
  }
  return user
}

/** How a remote principal is drawn: an agent by its mirrored card, a person by what their home stated, else the initial. */
export function remoteFace(address: unknown, stated: unknown): RemoteFace {
  const did = remoteAgentDid(address)
  if (did) return { kind: 'agent', did }
  const user = statedUser(stated)
  return user ? { kind: 'person', user } : { kind: 'initial' }
}
