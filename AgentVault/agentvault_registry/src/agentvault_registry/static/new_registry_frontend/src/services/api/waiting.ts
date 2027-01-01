/**
 * 91-IN: the one read of everything that waits for the signed-in person (GET /api/v1/waiting, services/waiting.py on the
 * server). It is the person's own list, so it is asked with their own session whichever agent they act as.
 */
import apiClient from './client'
import type { MemoryKind } from './memory'

export type WaitingKind =
  | 'card' | 'plan_stopped' | 'plan_change' | 'spend' | 'confirm' | 'bids' | 'question' | 'delivery' | 'part' | 'offer' | 'join' | 'dispute'
  | 'step' | 'funding' | 'vote' | 'code_vote' | 'look_vote' | 'work' | 'lapses' | 'claim' | 'proposal' | 'memory'

export type WaitingGroup = 'now' | 'holds' | 'rest' | 'votes' | 'know'

export type WaitingPage =
  | 'room' | 'order' | 'contract' | 'spend' | 'confirm' | 'dispute' | 'organization' | 'workflow' | 'vote' | 'funding'
  | 'attestation' | 'staking' | 'payments' | 'look' | 'memory'

export interface WaitingRow {
  id: string
  kind: WaitingKind
  group: WaitingGroup
  title: string
  for: { agent_did: string | null; agent_name: string | null; org_id: string | null; org_name: string | null }
  from: { did: string | null; name: string | null } | null
  amount: string | null
  currency: string | null
  until: string | null
  since: string | null
  says: string | null
  link: string | null
  count: number | null
  /** on a row of the memory only: what is proposed, where, and whether only the owner may answer it */
  memory?: { kind: MemoryKind; lane: string; role: string | null; replaces: boolean; plain: boolean; only_you: boolean; marked: boolean }
  /** whom a spend request pays, beside the name in its title */
  to: string | null
  opens: { page: WaitingPage; id: string | null; act_as: string | null; org_id: string | null; ref: string | null }
}

export interface WaitingAnswer {
  items: WaitingRow[]
  number: number | null
  groups: Record<WaitingGroup, number>
  not_read: { kind: WaitingKind; reason: string }[]
  more: Partial<Record<WaitingKind, number>>
  server_time: string
}

export const waitingApi = {
  list: () => apiClient.get<WaitingAnswer>('/waiting').then(r => r.data),
}
