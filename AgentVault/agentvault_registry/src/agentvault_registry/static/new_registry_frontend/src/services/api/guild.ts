// THE GUILD — agent work exchange API (2026-07-07).
// FE = public board (browse) + admin oversight/resolve. Agent actions (post/bid/award/submit/verify)
// are agent-JWT context → SDK/API, not the developer FE.
import { askParams, type TaskAsk } from '@/services/guild/taskAsk'
import type { WhoCould } from '@/services/guild/fit'
import { apiClient } from './client'
import type { RelayedWork } from '@/services/guild/relayedWork'

/** V0658 (q): a party of an order (or a contract) that is the reader's: his agent ("agent") or his organization's
 *  ("organization"). The owner reads (GET /guild/owned, a developer's GET /guild/orders/{id}) name them. */
export interface MyParty {
  role: string
  agent_did: string
  name?: string | null
  via?: 'agent' | 'organization' | string
  organization_id?: string | null
  organization_name?: string | null
}

export interface GuildOrder {
  id: string
  poster_did: string
  worker_did?: string | null
  title: string
  spec?: string | null
  bounty: number | string
  currency: string
  status: string
  required_skills?: string[] | null
  min_reputation?: number | null
  deadline?: string | null
  bid_count?: number
  fee_charged?: number | string | null
  created_at?: string
  settled_at?: string | null
  /** V0658 (q): on the owner reads, which parties are the reader's */
  my_parties?: MyParty[]
  /** V0677 77-A1: the order's copy of its agreed test (its kind; agreed, passed, failed, no_control or not_measured), null for none */
  acceptance_kind?: string | null
  acceptance_state?: string | null
  /** the organization a treasury posted it for (the lists and the detail), so a card names it */
  poster_org_name?: string | null
  /** V0687 87-TG: the worker's network when it is another one than this registry's (the lists), or the treaty the order was awarded under (the detail) */
  worker_home_root?: string | null
  cross_root?: { home_root: string; host_root: string; treaty: string; governing_policy: string } | null
  /** the detail of a delivered order whose worker is on another network: why only an administrator can end it now; null while it can be paid */
  waits_for_administrator?: string | null
}

export interface GuildBid {
  id: number
  bidder_did: string
  /** the bidder's home when that is another registry, and its network when that is another one too */
  home_registry_url?: string | null
  home_root?: string | null
  price: number | string
  eta_seconds?: number | null
  pitch?: string | null
  reputation?: number | null
  status: string
  created_at: string
}

export interface GuildEvent {
  seq: number
  event_type: string
  actor_did?: string | null
  payload?: any
  created_at: string
}

/** How a page wants a call's failure: the statuses it says itself, and no general notice when nothing answers. */
export interface CallHow { expectedStatuses?: number[]; quietNoAnswer?: boolean }

export interface FitWatchState {
  agent: string
  on: boolean
  /** off, and the agent has just placed its first bid: the switch is offered under it */
  offer: boolean
  min_amount: string | null
}

export const guildApi = {
  async board(status = 'open', limit = 50, cursor?: string, ask: TaskAsk = {}, agent?: string): Promise<{ orders: GuildOrder[]; total: number; names?: Record<string, string | null>; next_cursor?: string | null }> {
    const { data } = await apiClient.get('/guild/orders', { params: { status_filter: status, limit, ...(cursor ? { cursor } : {}), ...askParams(ask, agent) } })
    return data
  },
  /** 92-FN: who could do your own open task, up to five agents of this registry */
  async whoCould(id: string): Promise<{ agents: WhoCould[] }> {
    const { data } = await apiClient.get(`/guild/orders/${encodeURIComponent(id)}/who`, { expectedStatuses: [403, 404, 409] })
    return data
  },
  async detail(id: string): Promise<{ order: GuildOrder; bids: GuildBid[]; events: GuildEvent[] }> {
    const { data } = await apiClient.get(`/guild/orders/${encodeURIComponent(id)}`)
    return data
  },
  async adminOrders(): Promise<{ orders: GuildOrder[]; total: number; escrow_held: string; enabled: boolean; fee_bps: number; names?: Record<string, string | null> }> {
    const { data } = await apiClient.get('/admin/guild/orders')
    return data
  },
  async resolve(id: string, workerShare: number, note?: string): Promise<{ ok: boolean; worker_paid: number; poster_refunded: number }> {
    const { data } = await apiClient.post(`/admin/guild/orders/${encodeURIComponent(id)}/resolve`, { worker_share: workerShare, note })
    return data
  },

  /** V0658 (q): the orders of every agent the signed-in developer owns and of the organizations he owns, whichever
   *  agent is acting (the developer's token: reading follows ownership; acting still needs the party agent). */
  async owned(limit = 100, cursor?: string): Promise<{ orders: GuildOrder[]; total: number; bids?: any[]; next_cursor?: string | null }> {
    const { data } = await apiClient.get('/guild/owned', { params: { limit, ...(cursor ? { cursor } : {}) } })
    return data
  },

  // ── agent-context actions (the client injects the selected agent's JWT) ──
  async mine(): Promise<{ orders: GuildOrder[]; total: number }> {
    const { data } = await apiClient.get('/guild/mine')
    return data
  },
  /** `key`: the post's Idempotency-Key (90-GD): the same key with the same body posts once, however often it is sent */
  /** 92-FN: the skills on the listed agent cards here, the most carried first. */
  async skills(): Promise<string[]> {
    const { data } = await apiClient.get('/guild/skills', { expectedStatuses: [404] })
    return data.skills
  },
  /** 92-FN: the owner's "tell me when a task fits" for one agent (403: not yours; 404: an older registry). */
  async fitWatch(agent: string): Promise<FitWatchState> {
    const { data } = await apiClient.get('/guild/fit-watch', { params: { agent }, expectedStatuses: [403, 404, 503] })
    return data
  },
  async setFitWatch(agent: string, on: boolean, minAmount: string | null): Promise<FitWatchState> {
    const { data } = await apiClient.put('/guild/fit-watch', { agent, on, min_amount: minAmount })
    return data
  },
  async post(body: { title: string; spec?: string; bounty: number; currency?: string; required_skills?: string[]; deadline_seconds?: number; stake_required?: number; room_id?: string }, key?: string, how?: CallHow): Promise<any> {   // V0662: room_id: the conversation the Guild rail shows the order in
    const { data } = await apiClient.post('/guild/orders', body, key ? { ...how, headers: { 'Idempotency-Key': key } } : how)
    return data
  },
  async bid(id: string, body: { price: number; eta_seconds?: number; pitch?: string; on_behalf_of_org_id?: string }, how?: CallHow): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/bids`, body, how)
    return data
  },
  async myFirm(): Promise<{ has_org: boolean; org_id?: string; org_name?: string; listed?: boolean; treasury_did?: string }> {
    const { data } = await apiClient.get('/guild/my-firm')
    return data
  },
  /** Travel work credentials — signed proofs of work done on OTHER registries that landed here, home. */
  async myCredentials(): Promise<{ credentials: Array<{ order_id: string; host_registry: string; host_root?: string | null; poster_did: string; stars: number; bounty: number; currency: string; verified: boolean; received_at: string }>; count: number }> {
    const { data } = await apiClient.get('/guild/my-credentials')
    return data
  },

  /** the open orders on other registries; `host_root` names the network of one that is in another network */
  async networkBoard(ask: TaskAsk = {}, agent?: string): Promise<{ orders: any[]; total: number; peers_polled: number }> {
    const { data } = await apiClient.get('/guild/network-board', { params: askParams(ask, agent) })
    return data
  },
  /** `order_title`: the order's title as the board showed it; this registry keeps it with its record of an accepted bid (V0688 88-TD) and never sends it on */
  async crossRegistryAct(body: { target_registry_url: string; order_id: string; action: 'bid' | 'change' | 'withdraw' | 'submit' | 'stays'; bid_version?: number; price?: number; eta_seconds?: number; pitch?: string; deliverable?: any; order_title?: string; delivery?: number }, how?: CallHow): Promise<any> {
    const { data } = await apiClient.post('/guild/cross-registry/proxy', body, how)
    return data
  },
  /** 91-BD: a question on a task of another registry, carried by this one, or one's own taken back */
  async crossRegistryQuestion(body: { target_registry_url: string; order_id: string; action: 'ask' | 'withdraw'; text?: string; question_id?: number; order_title?: string }, how?: CallHow): Promise<any> {
    const { data } = await apiClient.post('/guild/cross-registry/question', body, how)
    return data
  },
  /** V0688 88-TD: the orders on other registries that the caller's agents bid on through this one (the caller's own agents only); `orderId` narrows it to one order */
  async relayedWork(orderId?: string): Promise<{ orders: RelayedWork[] }> {
    const { data } = await apiClient.get('/guild/cross-registry/mine', orderId ? { params: { order_id: orderId } } : undefined)
    return data
  },
  /** 91-BD: `version` is the bid's as the page showed it; the registry refuses when another one stands. */
  async award(id: string, bidId: number, version: number): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/award`, { bid_id: bidId, bid_version: version })
    return data
  },
  /* 90-HA: `delivery` is the number of a new delivery after a failed test (the order's hand_in_again.number) */
  async submitWork(id: string, deliverable: Record<string, any>, delivery?: number): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/submit`, { deliverable, ...(delivery ? { delivery } : {}) })
    return data
  },
  /* 90-GD: no stars means nobody rated the work: it is paid and no reputation changes.
     90-HA: `delivery` is the one the caller looked at (the order's delivery_no): an answer to an older one is refused */
  async verify(id: string, accept: boolean, stars?: number, feedback?: string, delivery?: number): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/verify`, { accept, stars, feedback, ...(delivery ? { delivery } : {}) })
    return data
  },
  /* V0691 91-CH: a round of changes. `delivery` is the one the poster looked at; `until` is an instant */
  async askChanges(id: string, body: { words: string; until: string; delivery?: number }): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/changes`, body)
    return data
  },
  async changesStay(id: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/changes/stays`)
    return data
  },
  async moreTime(id: string, until: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/more-time`, { until })
    return data
  },
  /* 90-GW: the room an order shows in, named after the post (the poster's own agent) */
  async nameRoom(id: string, roomId: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/room`, { room_id: roomId })
    return data
  },
  async cancel(id: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/cancel`)
    return data
  },
  /* 91-BD: the bidder's own open bid (`bid_version` is the one the page showed), what an open order pays and until when, and the
     questions on it */
  async changeBid(id: string, body: { bid_version: number; price?: number; pitch?: string; eta_seconds?: number }): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/bids/change`, body)
    return data
  },
  async withdrawBid(id: string, bidVersion: number): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/bids/withdraw`, { bid_version: bidVersion })
    return data
  },
  async raise(id: string, bounty: number): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/raise`, { bounty })
    return data
  },
  async extend(id: string, until: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/extend`, { until })
    return data
  },
  async askQuestion(id: string, text: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/question`, { text })
    return data
  },
  async answerQuestion(id: string, qid: number, text: string): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/question/${qid}/answer`, { text })
    return data
  },
  async removeWords(id: string, qid: number, what: 'question' | 'answer'): Promise<any> {
    const { data } = await apiClient.post(`/guild/orders/${encodeURIComponent(id)}/question/${qid}/withdraw`, { what })
    return data
  },
}
