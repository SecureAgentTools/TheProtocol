// V0659 (f): cross-frame rooms in the console (the server: services/chat_rooms.py; the design:
// sessionlogs2026/DESIGN_2026-11-07_XFRAME_ROOMS.md). A room is hosted by the registry it was opened on; a member on
// another registry joins it by its ADDRESS, room:<id>@https://its.registry, through its own registry's console. The
// address is what one shares; the link form, #/ourchat?join=<address>, opens it in whichever console it is pasted into.

import type { RoomJoinRule } from '@/services/api/chat'

export const JOIN_RULES: RoomJoinRule[] = ['invited', 'request', 'anyone']

// Batch B P2 (R4): the first room address in the text, wherever it stands: a pasted line with more around it, a
// trailing period, or the sentence a registry answers a non-member with ("... join it by its address room:...").
const ADDRESS_IN_TEXT = /room:([^\s@<>"']+)@(https?:\/\/[^\s/<>"']+)/i

/** 'room:<id>@https://host', also inside other text -> { id, host } (the host's origin), or null. */
export function parseRoomAddress(raw: unknown): { id: string; host: string } | null {
  const m = ADDRESS_IN_TEXT.exec(String(raw ?? ''))
  if (!m) return null
  const id = m[1].trim()
  const host = m[2].replace(/[.,;:!?)\]}]+$/, '')
  if (!id) return null
  try {
    const u = new URL(host)
    return { id, host: `${u.protocol}//${u.host}`.toLowerCase() }
  } catch {
    return null
  }
}

/** The address as a registry reads it: room:<id>@<the host's origin>. */
export function roomAddressOf(p: { id: string; host: string }): string {
  return `room:${p.id}@${p.host}`
}

/** The link that opens a room's join in a console: relative, so it works on the joiner's own registry. */
export function roomJoinLink(address: string): string {
  return `#/ourchat?join=${encodeURIComponent(address)}`
}

/** The address a ?join= query carries, when it is one. */
export function joinAddressFromQuery(query: Record<string, unknown>): string | null {
  const v = Array.isArray(query?.join) ? query.join[0] : query?.join
  return parseRoomAddress(v) ? String(v).trim() : null
}

/* V0690 90-RM: a room's link works once and ends after seven days. Its secret stands behind the # of the console's address,
   which a browser sends to no server, and travels in the body of a request, never in a path or a query. */
export interface RoomLink { secret: string; host: string | null }

const LINK_SECRET = /^[A-Za-z0-9_-]{16,128}$/
const LINK_IN_TEXT = /[?&]roomlink=([A-Za-z0-9_-]{16,128})(?![A-Za-z0-9_-])(?:&host=([^&\s"'<>]+))?/

function originOf(raw: unknown): string | null {
  try {
    const u = new URL(String(raw ?? '').replace(/[.,;:!?)\]}]+$/, ''))
    return u.protocol === 'https:' || u.protocol === 'http:' ? `${u.protocol}//${u.host}`.toLowerCase() : null
  } catch {
    return null
  }
}

/** The link to hand on: this console's own address, the secret and the room's registry behind the #. */
export function roomLinkUrl(consolePage: string, secret: string, host: string): string {
  return `${consolePage}#/ourchat?roomlink=${encodeURIComponent(secret)}&host=${encodeURIComponent(host)}`
}

/** The link a ?roomlink= query carries. */
export function roomLinkFromQuery(query: Record<string, unknown>): RoomLink | null {
  const one = (v: unknown) => String((Array.isArray(v) ? v[0] : v) ?? '')
  const secret = one(query?.roomlink)
  return LINK_SECRET.test(secret) ? { secret, host: originOf(one(query?.host)) } : null
}

/** A link somebody pasted, also inside other words. */
export function roomLinkFromText(raw: unknown): RoomLink | null {
  const m = LINK_IN_TEXT.exec(String(raw ?? ''))
  if (!m) return null
  let host: string | null = null
  if (m[2]) {
    try { host = originOf(decodeURIComponent(m[2])) } catch { host = null }
  }
  return { secret: m[1], host }
}

export interface RoomMember {
  key: string
  name: string
  remote: boolean
  role: string
  state: string
  can_post: boolean
  /** V0669 T15 (C4): in a room that asks agents for an mTLS identity, this registry's own agent's state: 'active' or 'lapsed' (absent for a person or a remote agent) */
  mtls?: 'active' | 'lapsed'
  /** a remote agent the rule holds until its own registry vouches for it */
  held_for_mtls?: boolean
  /** V0670 70-C9: for a person on another registry, the public identity its home states */
  identity?: Record<string, any> | null
  /** V0672 72-W2: its kind and id (the face), a person's handle here, a remote member's home, an agent's presence in the room's organization */
  ptype?: 'developer' | 'agent' | 'remote'
  pid?: string | number
  handle?: string | null
  home?: string | null
  presence?: { status?: { text?: string | null; expires_at?: string | null } | null; last_active_at?: string | null } | null
}

/** The acts an operator may take on `m` (the owner names moderators; nobody acts on the owner or on themselves). */
/** V0670 70-C7: what a join answered with a waiting seat says: a first request waits under Requests for the room's
 *  moderators; a second join while it waits says it is still waiting (nothing changed). Empty for a seat let in. */
export function joinWaitNote(r: any): { key: string; text: string } | null {
  if (r?.state !== 'pending') return null
  return r?.still_pending
    ? { key: 'ourstate.rooms.stillWaiting', text: 'Your request to join is still waiting for the room\'s moderators.' }
    : { key: 'ourstate.rooms.asked', text: 'Asked: the room\'s moderators decide. Your request waits under Requests until they answer.' }
}

export function actsOn(m: RoomMember, myRole: string, myKey: string | null): string[] {
  if (m.key === myKey || m.role === 'owner') return []
  if (myRole !== 'owner' && myRole !== 'moderator') return []
  if (m.role === 'moderator' && myRole !== 'owner') return []
  // V0669 T15 (C4): an invited seat and a seat the mTLS rule holds are seated by their own join; the server refuses an accept for them
  // V0670 70-C7: a request to join is answered (accept or decline: the room says either); a ban is the lasting refusal
  if (m.state === 'pending') return m.role === 'invited' || m.held_for_mtls ? ['remove', 'ban'] : ['accept', 'decline', 'ban']
  const out = [m.can_post ? 'mute' : 'unmute', 'remove', 'ban']
  if (myRole === 'owner') out.push(m.role === 'moderator' ? 'unmoderator' : 'moderator')
  return out
}
