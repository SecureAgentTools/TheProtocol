// V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the fast lane's client on the registry's routes (routers/content_changes.py): an organization's own content (a migration kit,
// a proxy spec, a policy value, a console text, its branding) changed after its line's ballot and our checker. A line's change answers 404 while CODE_DISTRIBUTIONS_ENABLED is off;
// V0691 91-OL2: a look change (branding, console_text) may name its organization instead of a line, and is then decided by the organization's owners and admins on any registry.
// A refusal is the registry's {code, detail[, reasons]}: the page shows the sentence where it was asked, so the global toast is told these statuses are an answer.
import { apiClient } from './client'

const REFUSALS = [400, 402, 403, 404, 409, 422, 429]
export type ContentRecord = Record<string, any>
export const CONTENT_KINDS = ['kit', 'proxy_spec', 'policy_value', 'console_text', 'branding', 'compliance_pack'] as const
export type ContentKind = (typeof CONTENT_KINDS)[number]

export interface ContentProposal { code_distribution?: string; organization_id?: string; kind: ContentKind; target: string; title: string; problem: string; content: Record<string, unknown>; room_id?: string }
export interface ContentFilters { code_distribution?: string; state?: string; kind?: string; organization_id?: string; limit?: number }

const q = encodeURIComponent

/** The content changes of the reader's organizations (members), newest first. */
export async function listContentChanges(filters: ContentFilters = {}): Promise<ContentRecord[]> {
  const { data } = await apiClient.get('/content-changes', { params: { limit: 200, ...filters }, expectedStatuses: [404] })
  return Array.isArray(data?.content_changes) ? data.content_changes : []
}
export async function getContentChange(id: string): Promise<ContentRecord> {
  const { data } = await apiClient.get(`/content-changes/${q(id)}`, { expectedStatuses: [404] })
  return data
}
/** A member's agent proposes: our checker runs first, so a refusal here wrote nothing. */
export async function proposeContentChange(body: ContentProposal): Promise<ContentRecord> {
  const { data } = await apiClient.post('/content-changes', body, { expectedStatuses: REFUSALS })
  return data
}
/** A decider's vote, through the selected agent (gov.vote): one per developer, never changed. */
export async function voteContentChange(id: string, vote: boolean): Promise<ContentRecord> {
  const { data } = await apiClient.post(`/content-changes/${q(id)}/vote`, { vote }, { expectedStatuses: REFUSALS })
  return data
}
export async function withdrawContentChange(id: string, reason: string): Promise<ContentRecord> {
  const { data } = await apiClient.post(`/content-changes/${q(id)}/withdraw`, { reason }, { expectedStatuses: REFUSALS })
  return data
}
/** One step back, by the line's deciders or a platform admin; refused when the content changed since. 91-OL3: the registry names the parts of a look it
 *  takes back (none named: every part not yet taken back). */
export async function undoContentChange(id: string, reason: string, parts?: string[]): Promise<ContentRecord> {
  const { data } = await apiClient.post(`/content-changes/${q(id)}/undo`, parts ? { reason, parts } : { reason }, { expectedStatuses: REFUSALS })
  return data
}
/** V0691 91-OL: the picture a look change's members vote on, as the registry keeps it (GET /content-changes/{id}/logo), for an <img> by an object URL. */
export async function contentChangeLogo(id: string): Promise<Blob> {
  const { data } = await apiClient.get(`/content-changes/${q(id)}/logo`, { responseType: 'blob', expectedStatuses: REFUSALS })
  return data
}
/** V0691 91-OL (decision 6): the registry's take-back that refused a proposal, {at, reason, part} (91-OL3: the part it took back), else null */
export function takenBackOf(e: any): { at: string; reason: string; part: string } | null {
  const t = e?.response?.data?.taken_back
  return t && typeof t === 'object' && typeof t.at === 'string' && typeof t.reason === 'string'
    ? { at: t.at, reason: t.reason, part: typeof t.part === 'string' ? t.part : '' } : null
}
/** The Contributions inbox's content queue (platform admins, admin_platform). */
export async function adminListContentChanges(filters: ContentFilters = {}): Promise<ContentRecord[]> {
  const { data } = await apiClient.get('/admin/content-changes', { params: { limit: 200, ...filters }, expectedStatuses: [403, 404] })
  return Array.isArray(data?.content_changes) ? data.content_changes : []
}
/** The checker's reasons of a refusal (our checker answers 422 checker_refused with them), else none. */
export function checkerReasons(e: any): string[] {
  const r = e?.response?.data?.reasons
  return Array.isArray(r) ? r.filter((x: unknown) => typeof x === 'string') : []
}
