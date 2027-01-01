/**
 * V0692 92-M4: the memory of the signed-in person's agents, as its page reads and changes it (routers/memory_page.py reads,
 * routers/memory.py acts). Every call is the person's own, signed in: the registry refuses an account key and an agent.
 * With the memory off every call answers 409 `memory_off`.
 */
import apiClient from './client'

export type MemoryKind = 'rule' | 'decision' | 'state' | 'lesson'
export type YesKind = 'rule' | 'decision' | 'version'
export const KINDS: MemoryKind[] = ['rule', 'decision', 'state', 'lesson']

/** A person or agent of an entry: the owner is "you" on the page, an agent comes with its DID and name. */
export interface Who { did: string | null; owner: boolean; name: string | null }

/** A line of a room beside a mark or as a proposal's reason, shown only where the owner may read it. */
export interface Line { by: string; room: string | null; at: string; words: string; cut: boolean; own: boolean }

export interface Rest { id: string; title: string | null; marked: boolean; stands: boolean }

export type EntryStatus = 'in force' | 'waits' | 'closed' | 'replaced' | 'erased'

export interface MemoryEntry {
  id: string
  lane: string
  kind: MemoryKind
  title: string | null
  text: string | null
  by: string
  source: string | null
  version: number
  status: EntryStatus
  finished: boolean
  marked: boolean
  marks: [string, number, number][]
  replaces: string | null
  updated_at: string | null
  role: string | null
  author: Who | null
  confirmed: Who | null
  confirmed_at: string | null
  written_at: string | null
  expires_at: string | null
  check_first: boolean
  rests: Rest[]
  line: Line | null
}

export interface Waiting extends MemoryEntry {
  plain: boolean
  reason: Line | null
  /** why the named agent may not answer, as a code; null where it may, or where nobody is named */
  only_you: string | null
  named: string | null
  until: string | null
  old: MemoryEntry | null
}

export interface MayUse { did: string; name: string; own: boolean; read: boolean; add: boolean; change: boolean; until: string | null }

export interface LaneSummary {
  id: string
  name: string
  agent: string | null
  role: string | null
  rules: { kinds?: MemoryKind[]; check_after_days?: number }
  counts: Record<MemoryKind, number>
  waiting: number
  changed_at: string | null
  changed_by: Who | null
  may_use: MayUse[]
}

export interface Named {
  agent: string
  name: string
  lanes: { id: string; name: string }[]
  kinds: YesKind[]
  until: string | null
  said_yes: number
}

export interface Overview {
  lanes: LaneSummary[]
  waiting: number
  agents: { did: string; name: string; active: boolean }[]
  named: Named | null
  limits: { lanes: { used: number; most: number }; entries: { used: number; most: number } }
}

export interface LaneView {
  lane: { id: string; name: string; agent: string | null; agent_name: string | null; role: string | null; rules: LaneSummary['rules'] }
  entries: MemoryEntry[]
  looked: { by: string; at: string } | null
}

export interface Version {
  version: number
  title: string | null
  text: string | null
  author: Who | null
  confirmed: Who | null
  confirmed_at: string | null
  written_at: string | null
  taken_back: boolean
  marked: boolean
  line: Line | null
}

export interface EntryView { entry: MemoryEntry & { reason: Line | null }; versions: Version[] }

export interface Unopened extends MemoryEntry { opened_at: string | null; since: string }

export interface Look { by: string; at: string; lane: string | null; lane_id: string | null; names_only: boolean }

export interface TakeBackTry {
  restored: number
  closed: number
  kinds: Record<MemoryKind, number>
  over_the_ceiling?: string
  entries: (MemoryEntry & { effect: 'restored' | 'closed' })[]
}

export interface TakeBackBy { since: string; author?: string; confirmed_by?: string }

const BASE = '/memory'
const PAGE = '/memory/page'
const enc = encodeURIComponent
const get = <T>(url: string) => apiClient.get<T>(url).then(r => r.data)

export const memoryApi = {
  overview: () => get<Overview>(PAGE),
  lane: (id: string) => get<LaneView>(`${PAGE}/lanes/${enc(id)}`),
  entry: (id: string) => get<EntryView>(`${PAGE}/entries/${enc(id)}`),
  waiting: () => get<{ waiting: Waiting[] }>(`${PAGE}/waiting`),
  proposal: (id: string) => get<Waiting>(`${PAGE}/waiting/${enc(id)}`),
  confirmed: () => get<{ entries: MemoryEntry[] }>(`${PAGE}/confirmed`),
  unopened: () => get<{ entries: Unopened[] }>(`${PAGE}/unopened`),
  looks: () => get<{ looks: Look[] }>(`${PAGE}/looks`),
  tryTakeBack: (by: TakeBackBy) => apiClient.post<TakeBackTry>(`${PAGE}/take-back/try`, by).then(r => r.data),

  // the acts (routers/memory.py)
  makeLane: (name: string) => apiClient.post(`${BASE}/lanes`, { name }).then(r => r.data),
  deleteLane: (id: string) => apiClient.delete(`${BASE}/lanes/${enc(id)}`).then(r => r.data),
  write: (body: { kind: MemoryKind; text: string; lane: string }) => apiClient.post(`${BASE}/entries`, body).then(r => r.data),
  answer: (id: string, body: { seen_version: number; answer: 'yes' | 'no'; rule_version?: number }) =>
    apiClient.post(`${BASE}/entries/${enc(id)}/confirm`, body).then(r => r.data),
  unmark: (id: string) => apiClient.post(`${BASE}/entries/${enc(id)}/unmark`).then(r => r.data),
  erase: (id: string) => apiClient.delete(`${BASE}/entries/${enc(id)}`).then(r => r.data),
  takeBackOne: (id: string, seen_version: number) => apiClient.post(`${BASE}/entries/${enc(id)}/take-back`, { seen_version }).then(r => r.data),
  takeBack: (by: TakeBackBy) => apiClient.post<{ restored: string[]; closed: string[]; over_the_ceiling?: string }>(`${BASE}/take-back`, by).then(r => r.data),
  giveRight: (lane: string, did: string, right: { read: boolean; add: boolean; change: boolean; until: string | null }) =>
    apiClient.put(`${BASE}/lanes/${enc(lane)}/rights/${enc(did)}`, right).then(r => r.data),
  takeRight: (lane: string, did: string) => apiClient.delete(`${BASE}/lanes/${enc(lane)}/rights/${enc(did)}`).then(r => r.data),
  nameAgent: (body: { agent: string; lanes: string[]; kinds: YesKind[]; until: string }) => apiClient.put(`${BASE}/named`, body).then(r => r.data),
  stopNaming: () => apiClient.delete(`${BASE}/named`).then(r => r.data),
}
