// V0686 86-FX: what Administration > Files draws from the two reads (services/api/adminFiles.ts), kept out of the view so
// each rule is tested alone: the byte counts, who an uploader is, where a file lives, the tree (kind, then uploader, then
// room or organization) and the console pages each name links to.
import type { RouteLocationRaw } from 'vue-router'
import type { FileKind, FilePlace, FileRow, FileSort, FileState, TreeGroup, Uploader } from './api/adminFiles'

/** a byte count in the reader's locale, in the binary units the quotas are set in (100 MB a day is 104,857,600 bytes) */
export function fileBytes(n: number | null | undefined, locale: string): string {
  const b = Number(n)
  if (!Number.isFinite(b) || b < 0) return ''
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = b
  let u = 0
  while (v >= 1024 && u < units.length - 1) { v /= 1024; u++ }
  const digits = u === 0 ? 0 : v < 10 ? 1 : 0
  return `${v.toLocaleString(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits })} ${units[u]}`
}

/** the dataviz palette's dark steps, slots 1 to 5 in order (validated as a set against the console's surface) */
export const KIND_COLOR: Record<FileKind, string> = {
  chat: '#338ced', org_logo: '#e76624', room_logo: '#00a888', bundle: '#d28e05', card_image: '#e24d8b',
}
export const KIND_ICON: Record<FileKind, string> = {
  chat: 'mdi:paperclip', org_logo: 'mdi:office-building', room_logo: 'mdi:chat', bundle: 'mdi:package', card_image: 'mdi:card-account-details',
}
export const KIND_FALLBACK: Record<FileKind, string> = {
  chat: 'Chat files', org_logo: 'Organization logos', room_logo: 'Room logos', bundle: 'Agent bundles', card_image: 'Registry card images',
}
/** stored: an upload kept here; removed: its row kept, its bytes gone; kept_on_host: a file of a room hosted here whose files stay
 *  here (the room's copies elsewhere never fetch them); relayed: a file another registry sent here (a member's file relayed into a
 *  room hosted here, or a copy fetched from a room's host) */
export const STATE_FALLBACK: Record<FileState, string> = {
  stored: 'stored', removed: 'removed', kept_on_host: 'stays on this host', relayed: 'from another registry',
}
export const STATE_TONE: Record<FileState, 'ok' | 'off' | 'info' | 'peer'> = {
  stored: 'ok', removed: 'off', kept_on_host: 'info', relayed: 'peer',
}

export const SORT_FALLBACK: Record<FileSort, string> = { created: 'time uploaded', size: 'size', name: 'name', kind: 'kind' }
/** a conversation's kind (conversations.kind) */
export const CONV_KIND_FALLBACK: Record<string, string> = {
  dm: 'a direct chat', agent_service: "an agent's service thread", org: "an organization's room", system: 'a system thread',
  group: 'a group chat', support: 'a support ticket', room: 'a room',
}
/** a bundle's kind and the card image's */
export const SUBTYPE_FALLBACK: Record<string, string> = {
  snapshot: 'snapshot', template: 'template', migration: 'migration', icon: 'icon', avatar: 'avatar', regulator: 'regulator binding document',
}
/** who can open a file's content (the row's content_readable_by: a chat file is its room's; a logo or a card image is public; a
 *  bundle is its visibility) */
export const READERS_FALLBACK: Record<string, string> = {
  room: 'only the people of its room', public: 'everyone: it is public', private: 'its developer only', org: 'its organization',
}

/** the uploader's name as a person reads it; `who` gives the words for the cases without a name */
export function uploaderName(u: Uploader | null | undefined, who: { unknown: string; developer: (id: number) => string }): string {
  if (!u) return who.unknown
  if (u.kind === 'developer' && u.developer) return u.developer.name || u.developer.email || who.developer(u.developer.id)
  if (u.kind === 'agent' && u.agent) return u.agent.name || u.agent.did
  if (u.kind === 'remote' && u.remote) return `${u.remote.address} @ ${hostOf(u.remote.registry)}`
  if (u.kind === 'host' && u.host) return hostOf(u.host)
  return u.key || who.unknown
}

/** a registry address without its scheme */
export function hostOf(url: string | null | undefined): string {
  return String(url || '').replace(/^https?:\/\//, '').replace(/\/+$/, '')
}

/** the room's or organization's name, or null when the file lives in neither */
export function placeName(p: FilePlace | null | undefined): string | null {
  if (!p) return null
  if (p.conversation) return p.conversation.title || null
  if (p.organization) return p.organization.name || p.organization.slug || null
  return null
}

/** the filter the list takes for a file's place (the route's `place`) */
export function placeKey(r: Pick<FileRow, 'kind' | 'place'>): string {
  if (r.kind === 'card_image') return 'card'
  if (r.place.conversation) return `conv:${r.place.conversation.id}`
  if (r.place.organization) return `org:${r.place.organization.id}`
  return 'none'
}

/** the uploader a filter key names, found among uploaders this page read (the files, the tree, the top lists); null when
 *  none of them is that uploader. An agent's key is matched without its case, as the registry matches it. */
export function uploaderFor(key: string, seen: Array<Uploader | null | undefined>): Uploader | null {
  const want = (key || '').toLowerCase()
  if (!want) return null
  return seen.find((u) => !!u?.key && u.key.toLowerCase() === want) || null
}

/** a date field's day (YYYY-MM-DD) as the instant it starts where the reader is: the list shows each file's local time, so
 *  "from the 14th" starts at the reader's midnight, not at UTC's. Null for anything that is not such a day. */
export function localDayStart(ymd: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || '')
  if (!m) return null
  const y = Number(m[1]), mo = Number(m[2]) - 1
  const d = new Date(y, mo, Number(m[3]))
  // a day that does not exist rolls into another month, and a year under 100 is read as 19xx: neither is the day asked for
  if (d.getFullYear() !== y || d.getMonth() !== mo) return null
  return d.toISOString()
}

/** the console's own page for each name in the detail pane (an organization's: its public listing, for one listed there) */
export const links = {
  developer: (id: number): RouteLocationRaw => ({ name: 'admin-developers', query: { id: String(id) } }),
  agent: (did: string): RouteLocationRaw => ({ name: 'agent-details', params: { agentId: did } }),
  room: (id: string): RouteLocationRaw => ({ name: 'desk-ourchat-thread', params: { id } }),
  organization: (slug: string): RouteLocationRaw => ({ name: 'public-firms', query: { org: slug } }),
}

export interface TreePlaceNode { key: string; kind: TreeGroup['place']['kind']; label: string | null; conversationKind: string | null; files: number; bytes: number }
export interface TreeUploaderNode { key: string; uploader: Uploader; files: number; bytes: number; places: TreePlaceNode[] }
export interface TreeKindNode { kind: FileKind; files: number; bytes: number; uploaders: TreeUploaderNode[] }

/** the summary's groups as a tree: kind, then uploader, then room or organization; every level sorted by bytes, then files,
 *  then its key, so the same groups always draw the same tree. An uploader the store did not record is the key "none". */
export function buildTree(groups: TreeGroup[], kinds: FileKind[], totals?: Partial<Record<FileKind, { files: number; bytes: number }>>): TreeKindNode[] {
  const byKind = new Map<FileKind, TreeKindNode>(kinds.map((k) => [k, { kind: k, files: 0, bytes: 0, uploaders: [] }]))
  const ups = new Map<string, TreeUploaderNode>()
  for (const g of groups) {
    const kn = byKind.get(g.kind)
    if (!kn) continue
    kn.files += g.files
    kn.bytes += g.bytes
    const ukey = g.uploader?.key || 'none'
    let un = ups.get(`${g.kind}|${ukey}`)
    if (!un) {
      un = { key: ukey, uploader: g.uploader, files: 0, bytes: 0, places: [] }
      ups.set(`${g.kind}|${ukey}`, un)
      kn.uploaders.push(un)
    }
    un.files += g.files
    un.bytes += g.bytes
    un.places.push({ key: g.place.key, kind: g.place.kind, label: g.place.label, conversationKind: g.place.conversation_kind ?? null,
                     files: g.files, bytes: g.bytes })
  }
  const order = <T extends { bytes: number; files: number; key?: string }>(a: T, b: T) =>
    b.bytes - a.bytes || b.files - a.files || String(a.key ?? '').localeCompare(String(b.key ?? ''))
  for (const kn of byKind.values()) {
    kn.uploaders.sort(order)
    for (const un of kn.uploaders) un.places.sort(order)
    const all = totals?.[kn.kind]          // the summary's totals: a capped tree's groups add up to less than the kind holds
    if (all) { kn.files = all.files; kn.bytes = all.bytes }
  }
  return kinds.map((k) => byKind.get(k) as TreeKindNode)
}

/** a share as a bar's width: 0 to 100, a null share (no limit) draws nothing */
export function barWidth(pct: number | null | undefined): number {
  const p = Number(pct)
  if (!Number.isFinite(p) || p <= 0) return 0
  return Math.min(100, p)
}

/** a share's tone: over 80 % of a limit warns, at or over it is the limit */
export function shareTone(pct: number | null | undefined): 'ok' | 'warn' | 'bad' {
  const p = Number(pct) || 0
  return p >= 100 ? 'bad' : p >= 80 ? 'warn' : 'ok'
}
