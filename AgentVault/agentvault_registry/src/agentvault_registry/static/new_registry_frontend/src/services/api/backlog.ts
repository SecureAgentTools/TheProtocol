// V0677 77-B3 (sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4): the backlog's client on part B1's rail (routers/backlog.py). The reads are public for the
// protocol's backlog, an organization's for its members; the tab's read needs a linked code host account. A refusal is the registry's {code, detail}: the page shows the
// sentence where it was asked, so the global toast is told these statuses are an answer, not an error. Nothing here moves a unit: scheduling is part B2's.
import { apiClient } from './client'

const REFUSALS = [403, 404, 409, 422]

export interface BacklogLinks { order_id: string | null; code_change_id: string | null; released_in: string | null; shipped_at: string | null }
export interface BacklogItem {
  id: string; scope: 'protocol' | 'organization'; organization: { id: string; name: string | null } | null
  line: { id: string; slug?: string; title?: string; release_name?: string } | null
  title: string; problem: string; proof: string; proof_test: Record<string, any> | null; paths: string[]; kind: string; size: string
  suggested_bounty: number | null; security_sensitive: boolean; state: string; drop_reason: string | null; proposer: string | null; links: BacklogLinks
  accepted_at?: string | null; dropped_at?: string | null; created_at?: string | null; updated_at?: string | null
  hands: number; my_hand: boolean; you_decide: boolean
  /** V0679 79-LO: the item's order where it holds one (services/backlog/orderLine.ts); absent on a registry before it. */
  order?: import('@/services/backlog/orderLine').BacklogOrder | null
}
export interface BacklogAuthority { governing_here: boolean; name: string; console: string | null; sentence: string | null }
export interface BacklogPage {
  items: BacklogItem[]; total: number; counts: Record<'state' | 'kind' | 'size' | 'scope', Record<string, number>>; filters: Record<string, any>
  limit: number; offset: number; authority: BacklogAuthority; protocol_treasury: Record<string, any> | null
  organizations?: Array<{ id: string; name: string | null; role: string; decides: boolean }>; link?: { state: string | null; username: string | null }; can_act?: boolean
}
export interface BacklogFilters { scope?: string; organization_id?: string; kind?: string; size?: string; state?: string; path?: string; limit?: number; offset?: number }
export interface ProposeBody {
  scope: 'protocol' | 'organization'; organization_id?: string; code_distribution?: string; title: string; problem: string; proof: string
  proof_test?: Record<string, any>; paths?: string[]; kind: string; size: string; suggested_bounty?: number; security_sensitive?: boolean
}

const params = (f: BacklogFilters) => Object.fromEntries(Object.entries(f).filter(([, v]) => v !== undefined && v !== null && v !== ''))
const seg = (id: string) => encodeURIComponent(id)

/** The tab: the protocol's backlog and every organization the person belongs to. No link: 403 with the sentence; a paused link reads. */
export async function myBacklog(f: BacklogFilters = {}): Promise<BacklogPage> {
  const { data } = await apiClient.get('/developers/me/backlog', { params: params(f), expectedStatuses: REFUSALS })
  return data
}
/** The public read: the protocol's backlog, or (organization_id) one organization's, its members alone. */
export async function listBacklog(f: BacklogFilters = {}): Promise<BacklogPage> {
  const { data } = await apiClient.get('/backlog', { params: params(f), expectedStatuses: REFUSALS })
  return data
}
export async function getItem(id: string): Promise<BacklogItem> {
  const { data } = await apiClient.get(`/backlog/${seg(id)}`, { expectedStatuses: REFUSALS })
  return data
}
export async function proposeItem(body: ProposeBody): Promise<BacklogItem> {
  const { data } = await apiClient.post('/backlog', body, { expectedStatuses: REFUSALS })
  return data
}
export async function raiseHand(id: string): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/hands`, {}, { expectedStatuses: REFUSALS })
  return data
}
export async function acceptItem(id: string): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/accept`, {}, { expectedStatuses: REFUSALS })
  return data
}
export async function dropItem(id: string, reason: string): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/drop`, { reason }, { expectedStatuses: REFUSALS })
  return data
}
export async function markSensitive(id: string): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/security-sensitive`, {}, { expectedStatuses: REFUSALS })
  return data
}
/** V0679 79-LO: a decider schedules the item (again, after its order lapsed or was cancelled): part B2's schedule, the order posted through the
 *  organization's door. A refund still owed answers 409 refund_owed with the registry's sentence. */
export async function scheduleItem(id: string, body: Record<string, any> = {}): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/schedule`, body, { expectedStatuses: REFUSALS })
  return data
}
export async function recordShipped(id: string, release: string): Promise<BacklogItem> {
  const { data } = await apiClient.post(`/backlog/${seg(id)}/shipped`, { release }, { expectedStatuses: REFUSALS })
  return data
}

/** The registry's refusal: its code and its sentence (else the transport's words). */
export function refusalOf(e: any): { status: number | null; code: string | null; sentence: string } {
  const d = e?.response?.data
  const sentence = (typeof d?.detail === 'string' && d.detail) || (typeof d?.error?.detail === 'string' && d.error.detail) || e?.message || ''
  return { status: typeof e?.response?.status === 'number' ? e.response.status : null, code: typeof d?.code === 'string' ? d.code : null, sentence }
}
