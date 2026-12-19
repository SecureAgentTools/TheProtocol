// V0686 86-FX, Administration > Files: every file uploaded to this registry, with its uploader, its place and the storage it
// takes. Two reads, GET /admin/files (the list) and GET /admin/files/summary (routers/admin_files.py, admin flag
// admin_platform; services/admin_files.py reads each store). Read-only: nothing here changes or deletes a file, and no
// chat file's content is read. The page: views/AdminFiles.vue.
import { apiClient } from './client'

export type FileKind = 'chat' | 'org_logo' | 'room_logo' | 'bundle' | 'card_image'
/** stored: here and live; removed: its uploader or a moderator removed it (the row stays, the bytes go); kept_on_host:
 *  a room hosted here that keeps its files on its host; relayed: a copy, of a member's file relayed from their home or of
 *  a file fetched from the room's host */
export type FileState = 'stored' | 'removed' | 'kept_on_host' | 'relayed'
export type FileSort = 'created' | 'size' | 'name' | 'kind'
export type SortOrder = 'asc' | 'desc'

export const FILE_KINDS: FileKind[] = ['chat', 'org_logo', 'room_logo', 'bundle', 'card_image']
export const FILE_STATES: FileState[] = ['stored', 'removed', 'kept_on_host', 'relayed']
export const FILE_SORTS: FileSort[] = ['created', 'size', 'name', 'kind']
export const PAGE_SIZES = [25, 50, 100, 200] as const

export interface DeveloperRef { id: number; name: string | null; email: string | null }
export interface AgentRef { did: string; name: string | null; developer: DeveloperRef | null }
export interface Uploader {
  /** dev:<id>, agt:<did>, host:<host>, <address>@<registry>; null when the store recorded none */
  key: string | null
  kind: 'developer' | 'agent' | 'remote' | 'host' | 'unknown'
  developer: DeveloperRef | null
  agent: AgentRef | null
  remote: { address: string; registry: string | null } | null
  host: string | null
}
export interface FilePlace {
  conversation: { id: string; title: string | null; kind: string | null; host: string | null } | null
  /** listed: its public page shows it (active, and listed in public) */
  organization: { id: string; name: string | null; slug: string | null; listed?: boolean } | null
  /** the agent a bundle carries */
  agent: { did: string; name: string | null } | null
  card: boolean
}
export interface FileFetches { served: number; refused: number; gone: number; last_at: string | null }
export interface FileRow {
  uid: string
  kind: FileKind
  id: string
  name: string | null
  type: string | null
  size: number
  sha256: string | null
  created: string | null
  state: FileState
  removed_at: string | null
  /** a bundle's kind (snapshot, template, migration) or the card image's (icon, avatar, regulator) */
  subtype: string | null
  /** disk: a file in the store's folder; database: the bytes sit in the row */
  storage: 'disk' | 'database'
  /** whether the file a disk row names is there; null for the database stores */
  on_disk: boolean | null
  /** the bytes the database row holds (logos and card images) */
  stored_bytes: number | null
  uploader: Uploader
  place: FilePlace
  /** an address that shows the file: the public logo and card image addresses only */
  preview_url: string | null
  /** room: only the people of its room; public; or a bundle's visibility */
  content_readable_by: string | null
  cache_on_disk?: boolean | null
  visibility?: string | null
  fetches?: FileFetches
}
export interface FileList {
  items: FileRow[]
  total: number
  total_bytes: number
  limit: number
  offset: number
  next_offset: number | null
  sort: FileSort
  order: SortOrder
  /** the filters the registry applied, as it read them */
  filters: Record<string, unknown>
}
export interface FileQuery {
  kind?: FileKind[]
  state?: FileState[]
  uploader?: string | null
  place?: string | null
  type?: string | null
  size_min?: number | null
  size_max?: number | null
  since?: string | null
  until?: string | null
  q?: string | null
  sort?: FileSort
  order?: SortOrder
  limit?: number
  offset?: number
}

export interface CountBytes { files: number; bytes: number }
export interface DiskStore {
  folder_exists: boolean
  scan_complete: boolean
  rows: number
  row_bytes: number
  disk_files: number
  disk_bytes: number
  orphan_files: { count: number; bytes: number; named: string[] }
  missing_files: { count: number; bytes: number; named: Array<{ id: string; path: string }> }
  rows_outside_folder: number
  /** the walk stopped at its cap: the folder holds more files than one read counts */
  scan_capped?: boolean
  /** folders and files the registry may not read: what is there is not counted, and no file is called missing */
  unreadable_folders?: number
  unreadable_files?: number
  quarantined?: CountBytes
}
export interface UploaderUse { uploader: Uploader; files: number; bytes: number }
export interface TreeGroup {
  kind: FileKind
  uploader: Uploader
  place: { key: string; kind: 'conversation' | 'organization' | 'card' | 'none'; label: string | null; conversation_kind?: string | null;
           listed?: boolean; organization?: { id: string; name: string | null; listed?: boolean } }
  files: number
  bytes: number
  last: string | null
}
export interface BundleQuota { max_bundle_count: number; max_bundle_total_bytes: number; max_individual_bundle_bytes: number;
                               bundle_create_rate_per_day: number; is_default?: boolean }
export interface FilesSummary {
  /** files and bytes: every row of the kind, as the list counts them; held: the rows not removed (a removed file's bytes are gone) */
  kinds: Record<FileKind, CountBytes & { held: CountBytes; states: Partial<Record<FileState, CountBytes>> }>
  totals: CountBytes & { held: CountBytes; removed: CountBytes }
  stores: { chat: DiskStore; bundle: DiskStore; database: Partial<Record<'org_logo' | 'room_logo' | 'card_image', { rows: number; row_bytes: number; stored_bytes: number }>> }
  top_uploaders: { by_bytes: UploaderUse[]; by_count: UploaderUse[]; unrecorded: CountBytes }
  per_day: Array<{ day: string; files: number; bytes: number; kinds: Partial<Record<FileKind, CountBytes>> }>
  chat_quota: { files_per_day: number; bytes_per_day: number; max_file_bytes: number; uploaders_total: number;
                uploaders: Array<UploaderUse & { files_pct: number | null; bytes_pct: number | null }> }
  bundle_quota: { defaults: BundleQuota; developers_total: number;
                  developers: Array<{ key: string; uploader: Uploader; bundles: number; bytes: number; largest: number; created_24h: number;
                                      quota: BundleQuota; count_pct: number | null; bytes_pct: number | null }> }
  /** the tree comes when it is asked for (the page asks; the MCP tool only when told to) */
  tree_included: boolean
  tree?: TreeGroup[]
  tree_total?: number
  tree_truncated?: boolean
  read_at: string
}

/** the query string the route reads: a list goes comma-separated (the route also takes the name repeated), an empty value is left out */
export function fileParams(q: FileQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  if (q.kind?.length) out.kind = q.kind.join(',')
  if (q.state?.length) out.state = q.state.join(',')
  for (const k of ['uploader', 'place', 'type', 'since', 'until', 'q'] as const) {
    const v = q[k]
    if (typeof v === 'string' && v.trim()) out[k] = v.trim()
  }
  for (const k of ['size_min', 'size_max'] as const) {
    const v = q[k]
    if (typeof v === 'number' && Number.isFinite(v) && v >= 0) out[k] = Math.floor(v)
  }
  if (q.sort) out.sort = q.sort
  if (q.order) out.order = q.order
  if (q.limit) out.limit = q.limit
  if (q.offset) out.offset = q.offset
  return out
}

export const adminFilesApi = {
  async list(q: FileQuery = {}): Promise<FileList> {
    const r = await apiClient.get('/admin/files', { params: fileParams(q) })
    return r.data
  },
  async summary(): Promise<FilesSummary> {
    const r = await apiClient.get('/admin/files/summary')
    return r.data
  },
}
