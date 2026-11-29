/**
 * V0672 72-W2 (order gwo_a420167ad4815d2fdf12bdd0): what a room's member row in the side panel draws, beside the face (OurStateIdentity, the one mount
 * every view uses): where a member is homed when that is another registry, where its Profile opens, what its Message opens, what its Mention writes, and
 * its status. One place for the panel and its tests.
 *
 * A room's members come from GET /chat/rooms/{id} (chat_rooms.room_info): each with its kind (`developer`, `agent`, `remote`) and id, a person's handle
 * here, a remote member's home, and, for an agent of this registry assigned to the room's organization, its presence (the organization's room reads the
 * same). A member homed elsewhere shows the status its home publishes; no home publishes one today, so none is shown (never invented).
 */
import type { TargetSpec } from '@/services/api/chat'
import { consoleLink, entryByRegistryUrl, type FrameManifest } from '@/services/frameManifest'
import { liveLine } from '@/services/chat/presenceRing'
import { remoteAgentDid } from '@/services/chat/remoteFaces'
import { safeExternalUrl } from '@/utils/safeUrl'

export type MemberKind = 'developer' | 'agent' | 'remote'

export interface RoomMember {
  key: string
  name?: string | null
  role?: string
  state?: string
  remote?: boolean
  ptype?: MemberKind
  pid?: string | number
  handle?: string | null
  home?: string | null
  identity?: Record<string, any> | null
  presence?: { status?: { text?: string | null; expires_at?: string | null } | null; last_active_at?: string | null } | null
}

/** What the side panel's Message opens: the direct thread with this member (`did` is the window's address of it: an agent's DID, else its key). */
export interface DmTarget { did: string; name?: string | null; spec?: TargetSpec }

/** The member's kind, from the server's word, else from its key (`dev:`, `agt:`, an address with a home). */
export function memberKind(m: RoomMember): MemberKind {
  if (m.ptype === 'developer' || m.ptype === 'agent' || m.ptype === 'remote') return m.ptype
  const k = String(m.key || '')
  if (k.startsWith('dev:')) return 'developer'
  if (k.startsWith('agt:')) return 'agent'
  return 'remote'
}

/** The id the face resolves by: a developer's number, an agent's DID, a remote member's address. */
export function memberPid(m: RoomMember): string | number {
  if (m.pid !== undefined && m.pid !== null && m.pid !== '') return m.pid
  const k = String(m.key || '')
  if (k.startsWith('dev:')) return Number(k.slice(4))
  if (k.startsWith('agt:')) return k.slice(4)
  return k
}

/** The part of a remote address before its home (a handle or a DID). */
export function addressId(key: string): string {
  const at = String(key || '').lastIndexOf('@')
  return at > 0 ? key.slice(0, at) : String(key || '')
}

function homeBase(m: RoomMember): string {
  if (m.home) return String(m.home)
  const k = String(m.key || '')
  const at = k.lastIndexOf('@')
  return at > 0 ? k.slice(at + 1) : ''
}

/** An http(s) address's origin; '' for anything else (a javascript: or data: address, a relative path, text that is no address). V0672 72-W2F: a member's
 *  home is an address another registry wrote, so only a web address may become a link. */
function webOrigin(url: string): string {
  try {
    const u = new URL(url)
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.origin : ''
  } catch { return '' }
}

/** A member homed on another registry: that registry's name (the frame manifest's, else its host), its host, and its console's origin. Null for a member
 *  homed here, or a remote address with no readable home. */
export function memberHome(m: RoomMember, manifest: FrameManifest | null | undefined): { name: string; host: string; console: string } | null {
  if (memberKind(m) !== 'remote') return null
  const base = homeBase(m)
  const home = webOrigin(base)
  if (!home) return null                                  // V0672 72-W2F: a home that is no web address is no home, and no link
  const host = new URL(base).host
  const entry = manifest ? entryByRegistryUrl(manifest, base) : null
  const listed = entry ? consoleLink(entry, '') : ''
  const consoleBase = (listed && webOrigin(listed) ? listed : '') || `${home}/`   // the manifest's console only when it is one
  return { name: entry?.display_name || entry?.name || host, host, console: consoleBase.replace(/\/+$/, '') }
}

/** Where the member's Profile opens: here, the agent's profile or the person's; elsewhere, the agent's card page or the person's profile on its home's
 *  console (`external`: a link to another registry). Null for a person with no handle (nothing addresses their profile). */
export function memberProfile(m: RoomMember, manifest: FrameManifest | null | undefined): { href: string; external: boolean } | null {
  const kind = memberKind(m)
  if (kind === 'agent') return { href: `#/agent-profile/${encodeURIComponent(String(memberPid(m)))}`, external: false }
  if (kind === 'developer') return m.handle ? { href: `#/ourchat?profile=${encodeURIComponent(m.handle)}`, external: false } : null
  const home = memberHome(m, manifest)
  if (!home) return null
  const id = addressId(m.key)
  const did = remoteAgentDid(m.key)
  const href = did ? `${home.console}/#/agent-profile/${encodeURIComponent(did)}` : `${home.console}/#/ourchat?profile=${encodeURIComponent(id)}`
  return safeExternalUrl(href) ? { href, external: true } : null   // V0672 72-W2F: never a link safeExternalUrl refuses (no dead button)
}

/** What the member's Message opens: the direct thread (a member homed elsewhere: the cross-registry thread, by its address). */
export function memberDm(m: RoomMember): DmTarget {
  const kind = memberKind(m)
  const name = m.name ?? null
  if (kind === 'agent') {
    const did = String(memberPid(m))
    return { did, name, spec: { ptype: 'agent', agent_did: did } }
  }
  if (kind === 'developer') return { did: m.key, name, spec: { ptype: 'developer', developer_id: Number(memberPid(m)) } }
  return { did: m.key, name, spec: { ptype: remoteAgentDid(m.key) ? 'agent' : 'developer', remote_key: m.key } }
}

/** What a mention of the member writes after "@", by the server's rule (services/chat_mentions.py): a person's handle; an agent's card name where no
 *  other member carries the same name, its DID otherwise (the DID always resolves); a person homed elsewhere by the handle in its address. */
export function memberMention(m: RoomMember, all: RoomMember[]): string {
  const kind = memberKind(m)
  if (kind === 'developer') return m.handle || String(m.name || m.key)
  const did = kind === 'agent' ? String(memberPid(m)) : remoteAgentDid(m.key)
  if (!did) return addressId(m.key)
  const name = String(m.name || '').trim()
  if (!name || name === m.key) return did
  const same = all.filter((o) => String(o.name || '').trim().toLowerCase() === name.toLowerCase())
  return same.length > 1 ? did : name
}

/** The member's status: for an agent the room's organization presence reads, its live line, else away; null for every other member (nothing is invented). */
export function memberStatus(m: RoomMember, now: number = Date.now()): { live: boolean; text: string } | null {
  if (!m.presence) return null
  const live = liveLine({ status: m.presence.status || null }, now)
  return { live, text: live ? String(m.presence.status?.text || '').trim() : '' }
}
