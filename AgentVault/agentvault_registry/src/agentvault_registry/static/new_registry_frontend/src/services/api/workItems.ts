// V0677 77-W2a (design 6, part W2): the client of part W1's one read of work (routers/work_items.py): Guild orders and contracts in one list, each party named,
// cursor paging, the filters it applied echoed back. Reads only. A refusal or a read that failed is the registry's sentence; the desk shows it where it was
// asked (never an empty list in its place), so the global toast is told these statuses are an answer.
import { apiClient } from './client'
import type { TaskFit } from '@/services/guild/fit'

const REFUSALS = [400, 403, 404, 422, 503]

export interface WorkParty { did: string; name: string | null; firm: { id: string; name: string | null; source?: string | null } | null; home: { here: boolean; name: string | null; /** its network, when that is another one (V0687 87-TG) */ network?: string } }
export interface WorkItem {
  key: string; kind: 'order' | 'contract'; order_id: string | null; contract_id: string | null; replica: boolean; origin: string | null; title: string
  amount: string | null; currency: string | null; state: { status: string; phase: string }; deadline: string | null; created_at: string | null
  parties: { payer: WorkParty | null; provider: WorkParty | null }; my_role: 'payer' | 'provider' | 'both' | null; my_parties: Array<Record<string, any>>
  test: { kind: string; state: string } | null; relation: { answer: string; because: string } | null; dispute: { id: number | string; open: boolean } | null
  hold: Record<string, any>
  /** V0679 79-GP: an order's open bids (the Guild board's count); null for a contract */
  bid_count?: number | null
  /** 92-FN: an open task judged for the acting agent, when the read was asked with `fits` */
  fit?: TaskFit | null
}
export interface WorkItemsQuery {
  scope: 'mine' | 'board' | 'all'; role?: 'payer' | 'provider'; kind?: 'order' | 'contract'; state?: string[]; agent?: string; org?: string
  registry?: 'here' | 'elsewhere'; has_test?: boolean; in_dispute?: boolean; limit?: number; cursor?: string
  q?: string; skill?: string; min_amount?: string; max_amount?: string; no_bond?: boolean; sort?: 'amount' | 'due'   // 92-FN: the open tasks
  fits?: string
}
export interface WorkItemsPage {
  scope: string; items: WorkItem[]; next_cursor: string | null
  filters: { applied: Record<string, any>; not_applied: Array<{ name: string; why?: string; reason?: string }> }; served: Record<string, boolean>
}

/** The query as the read takes it: the phases comma-separated (axios would write state[]=...), nothing empty. */
export function workItemsParams(q: WorkItemsQuery): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {}
  for (const [k, v] of Object.entries(q)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) { if (v.length) out[k] = v.join(','); continue }
    out[k] = v as any
  }
  return out
}

export async function listWorkItems(q: WorkItemsQuery): Promise<WorkItemsPage> {
  const { data } = await apiClient.get('/work-items', { params: workItemsParams(q), expectedStatuses: REFUSALS })
  return data
}

/** One item by its order id, its contract id or a migrated contract's number (a contract an order opened names the order's row). */
export async function getWorkItem(ref: string): Promise<{ scope: string; item: WorkItem; served: Record<string, boolean> }> {
  const { data } = await apiClient.get(`/work-items/${encodeURIComponent(ref)}`, { expectedStatuses: REFUSALS })
  return data
}
