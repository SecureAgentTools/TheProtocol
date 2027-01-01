// 92-FN: the board's rows from the order list (GET /guild/orders). The work-items read lists open tasks only; the orders of everybody that
// are running or done, and the open ones of a registry whose work-items read is switched off, come from here as the same rows.
import { guildApi } from '@/services/api/guild'
import type { WorkItem, WorkItemsPage, WorkParty } from '@/services/api/workItems'
import type { TaskAsk } from '@/services/guild/taskAsk'
import type { TaskFit } from '@/services/guild/fit'

/** The states the board can be asked for, by the desk's phase word; each is one status of an order, so one read and one cursor. */
export const BOARD_STATUS: Record<string, string> = {
  open: 'open', agreed: 'awarded', delivered: 'submitted', settled: 'settled', disputed: 'disputed', ended: 'cancelled',
}

export function orderAsItem(o: any, names: Record<string, string | null>): WorkItem {
  const phase = Object.keys(BOARD_STATUS).find((k) => BOARD_STATUS[k] === o.status) || 'unknown'
  const party = (did: string, firm: WorkParty['firm'], network?: string | null): WorkParty =>
    ({ did, name: names[did] || null, firm, home: network ? { here: false, name: null, network } : { here: true, name: null } })
  return {
    key: `order:${o.id}`, kind: 'order', order_id: o.id, contract_id: null, replica: false, origin: 'guild', title: o.title,
    amount: o.bounty == null ? null : String(o.bounty), currency: o.currency ?? null, state: { status: o.status, phase },
    deadline: o.deadline ?? null, created_at: o.created_at ?? null,
    parties: {
      payer: o.poster_did ? party(o.poster_did, o.poster_org_name ? { id: o.poster_org_id, name: o.poster_org_name } : null) : null,
      provider: o.worker_did ? party(o.worker_did, null, o.worker_home_root) : null,
    },
    my_role: null, my_parties: [], test: o.has_test ? { kind: '', state: '✓' } : null, relation: null,
    dispute: phase === 'disputed' ? { id: o.id, open: true } : null, hold: { state: 'none' },
    bid_count: typeof o.bid_count === 'number' ? o.bid_count : null,
    ...(o.fit ? { fit: o.fit as TaskFit } : {}),
    // the order's own party fields, which the pane and the owner reading use
    ...({ poster_did: o.poster_did, worker_did: o.worker_did } as Record<string, unknown>),
  }
}

export async function readBoardOrders(status: string, ask: TaskAsk, limit: number, cursor?: string, agent?: string): Promise<WorkItemsPage> {
  const read = await guildApi.board(status, limit, cursor, ask, agent)
  return {
    scope: 'board', items: (read.orders || []).map((o) => orderAsItem(o, read.names || {})), next_cursor: read.next_cursor ?? null,
    filters: { applied: {}, not_applied: [] }, served: { orders: true, tests: true },
  }
}
