/**
 * V0671 71-A1: the audit grant's routes (routers/audit_grants.py). An audit grant gives an auditor (a developer of this registry) read access to
 * one account or one organization for at most 30 days; every read it serves is logged before it is served and shown to the audited party.
 * With AUDIT_GRANTS_MODE off every route answers 404: `available()` reads that as "not switched on here", never as an error.
 */
import { apiClient } from './client'

export type GrantState = 'live' | 'revoked' | 'expired'
export type ScopeKind = 'developer' | 'organization' | 'frame_money' | 'frame_compliance'
/** V0671 71-A2: the frame-wide scopes, issued by an administrator holding admin_platform with a two-factor code */
export const FRAME_SCOPES: readonly ScopeKind[] = ['frame_money', 'frame_compliance']

/** V0686 86-AG: what a grant to an auditor whose home belongs to ANOTHER network carries: the root of that network, this registry's own, the
 *  certificate of the treaty between them and the policy that governs the act (always this registry's: the host frame). */
export interface CrossRootStamp { home_root: string; host_root: string; treaty: string; governing_policy: string }

/** V0686 86-AG: a registry this one holds as a frame of a partner root, as the grant form needs it: `other_network` is that root, `open` whether
 *  this registry gives a NEW grant to an auditor homed there now (its audit switch is on and the treaty is active). */
export interface PartnerHome { name: string; other_network: string; open: boolean }

/** A registry name in the spellings the server answers to (peer_identity.name_forms): as written lowercased, its spaces as hyphens, and with no hyphens */
const nameForms = (name: string | null | undefined): string[] => {
  const n = String(name || '').trim().toLowerCase()
  if (!n) return []
  const hy = n.replace(/\s+/g, '-')
  return [n, hy, hy.replace(/-/g, '')]
}

/** The partner home a typed registry name stands for (trimmed, case ignored, in any of the spellings the server accepts), or null: the form says
 *  before the grant is given that it crosses networks. */
export function partnerHomeOf(name: string | null | undefined, homes: readonly PartnerHome[] | null | undefined): PartnerHome | null {
  const typed = nameForms(name)
  if (!typed.length) return null
  return (homes || []).find(h => nameForms(h.name).some(f => typed.includes(f))) || null
}

export interface AuditGrant {
  id: string
  scope_kind: ScopeKind
  scope_ref: string
  grantee_developer_id: number | null
  grantee_remote_registry?: string | null
  grantee_remote_identity?: string | null
  purpose: string
  reference: string | null
  granted_by_developer_id: number
  /** V0681 80-F2: the grantor's display name, else the name on its account; null where nobody is named (never an e-mail address) */
  granted_by_name?: string | null
  /** V0681 80-F2: the organization or account the grant covers, by name; null where nobody is named */
  scope_name?: string | null
  created_at: string
  expires_at: string
  revoked_at: string | null
  revoke_reason: string | null
  read_count: number
  last_read_at: string | null
  state: GrantState
  reads_available: { name: string; reads: string }[]
  /** V0683 83-GR: the list of reads the grant was opened with (1 before the ledger reads existed) */
  reads_version?: number
  /** V0686 86-AG: set only on a grant to an auditor of another network (the stamp, that network's root, and whether this registry has paused its reads) */
  cross_root?: CrossRootStamp | null
  other_network?: string | null
  paused?: boolean
  paused_why?: string | null
}

export interface AuditRead {
  read_name: string
  endpoint: string
  rows_returned: number
  reader_developer_id: number | null
  read_at: string
  /** V0683 83-GR: the question the read asked, as the server checked it (none for a read that takes none) */
  question?: Record<string, unknown> | null
  /** V0686 86-AG: the treaty the read ran under, set only on a read under a grant to an auditor of another network */
  cross_root?: CrossRootStamp | null
  other_network?: string | null
}

// V0683 83-GR: the reads that take a question (services/audit_ledger.QUESTIONS) and the keys each takes. The server checks every key and bound
// again; this only shapes the form and names what is missing or too wide before anything is sent.
export const LEDGER_READS: Readonly<Record<string, readonly string[]>> = {
  ledger_search: ['start', 'end', 'event_type', 'transaction_id', 'party', 'limit', 'offset', 'order'],
  ledger_trace: ['transaction_id'],
  ledger_findings: ['start', 'end'],
}
export const LEDGER_WINDOW_DAYS: Readonly<Record<string, number>> = { ledger_search: 31, ledger_findings: 7 }
export const LEDGER_LIMIT_MAX = 200

export interface LedgerForm {
  start?: string
  end?: string
  event_type?: string
  transaction_id?: string
  party?: string
  limit?: string | number
  order?: string
}

const _instant = (v: string): string | null => {
  const t = new Date(v)
  return Number.isNaN(t.getTime()) ? null : t.toISOString()
}

/** The question a ledger read asks: its own keys only, empty fields left out, a date and time as an instant. */
export function ledgerQuestion(read: string, form: LedgerForm): Record<string, string> {
  const keys = LEDGER_READS[read] || []
  const out: Record<string, string> = {}
  for (const k of keys) {
    const raw = (form as Record<string, unknown>)[k]
    const v = raw === undefined || raw === null ? '' : String(raw).trim()
    if (!v) continue
    out[k] = k === 'start' || k === 'end' ? (_instant(v) ?? v) : v
  }
  return out
}

/** What a ledger read's form lacks or exceeds: 'transaction' (the trace names one), 'window' (start after end, or wider than the read's bound),
 *  'limit' (1 to 200). An empty list is a form the server can be asked. */
export function questionProblems(read: string, form: LedgerForm, now: Date = new Date()): string[] {
  const out: string[] = []
  const q = ledgerQuestion(read, form)
  if (read === 'ledger_trace' && !q.transaction_id) out.push('transaction')
  const days = LEDGER_WINDOW_DAYS[read]
  if (days) {
    const end = q.end ? new Date(q.end) : now
    const start = q.start ? new Date(q.start) : new Date(end.getTime() - 86400000)
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || start >= end || end.getTime() - start.getTime() > days * 86400000) out.push('window')
  }
  if (q.limit !== undefined) {
    const n = Number(q.limit)
    if (!Number.isInteger(n) || n < 1 || n > LEDGER_LIMIT_MAX) out.push('limit')
  }
  return out
}

/** A logged question in one line: each key and its value, in the order the server wrote them. */
export function questionWords(q: Record<string, unknown> | null | undefined): string {
  if (!q) return ''
  return Object.entries(q).map(([k, v]) => `${k} ${Array.isArray(v) ? v.join(',') : String(v)}`).join(' · ')
}

export interface IssueBody {
  scope_kind: ScopeKind
  scope_ref?: string | null
  grantee_handle?: string | null
  grantee_developer_id?: number | null
  /** V0671 71-A3: an auditor on another registry: that registry's name and their id there */
  grantee_remote_registry?: string | null
  grantee_remote_identity?: string | null
  purpose: string
  reference?: string | null
  expires_in_days: number
  totp_code?: string | null
}

export const MAX_DAYS = 30

// V0674 74-RF2: an opening as the audited agent reads it: what the grantee asked, the suite, and the key to seal the opening to
export interface AgentOpening {
  id: string
  grant_id: string
  attestation_id: string
  agent_did: string
  state: string
  requested_at: string | null
  delivered_at: string | null
  alg: string
  seal_to: string
  info: string
}

export const auditGrantsApi = {
  async list(): Promise<{ about_me: AuditGrant[]; held: AuditGrant[]; partner_homes?: PartnerHome[] }> {
    return (await apiClient.get('/audit-grants')).data
  },
  async detail(id: string): Promise<AuditGrant & { reads: AuditRead[] }> {
    return (await apiClient.get(`/audit-grants/${encodeURIComponent(id)}`)).data
  },
  async issue(body: IssueBody): Promise<AuditGrant> {
    return (await apiClient.post('/audit-grants', body)).data
  },
  async revoke(id: string, reason?: string): Promise<AuditGrant> {
    return (await apiClient.post(`/audit-grants/${encodeURIComponent(id)}/revoke`, { reason: reason || null })).data
  },
  /** V0683 83-GR: a ledger read takes its question as query parameters (the server refuses a key the read does not take) */
  async read(id: string, name: string, params?: Record<string, string>): Promise<{ grant_id: string; read: string; served_at: string; data: unknown }> {
    const url = `/audit/${encodeURIComponent(id)}/${encodeURIComponent(name)}`
    return (await (params && Object.keys(params).length ? apiClient.get(url, { params }) : apiClient.get(url))).data
  },
  /** V0674 74-RF2: name the X25519 key (32 bytes, base64) the openings asked under this grant are sealed to (the grantee) */
  async setOpeningKey(grantId: string, key: string): Promise<{ grant_id: string; opening_key: string }> {
    return (await apiClient.put(`/audit-grants/${encodeURIComponent(grantId)}/opening-key`, { opening_key: key })).data
  },
  /** V0674 74-RF2: the openings auditors asked of the selected agent (the agent's own token: the route is agent-tier), with the key to seal each to. A 404 says the registry
   *  does not serve audit grants (`available: false`), which is not "none asked"; any other failure is thrown. */
  async openingsForAgent(): Promise<{ available: boolean; openings: AgentOpening[] }> {
    try {
      const r = (await apiClient.get('/agent/audit-openings')).data
      return { available: true, openings: Array.isArray(r?.openings) ? r.openings : [] }
    } catch (e: any) {
      if (e?.response?.status === 404) return { available: false, openings: [] }
      throw e
    }
  },
  /** V0674 74-RF2: ask the opening of one attestation's commitment (the grantee); asking one again returns the one the registry has */
  async askOpening(grantId: string, attestationId: string): Promise<AuditOpening> {
    return (await apiClient.post(`/audit-grants/${encodeURIComponent(grantId)}/openings`, { attestation_id: attestationId })).data
  },
  /** V0671 71-A2F: whether this registry serves audit grants, from what its registry-config states: false is asked nothing (the switch is off and
   *  every route of the rail answers 404, production's own posture); true, or an older registry that does not say, is asked as before. */
  async served(config: { audit_grants_enabled?: boolean } | null | undefined): Promise<boolean> {
    if (config?.audit_grants_enabled === false) return false
    return this.available()
  },
  /** Whether this registry serves audit grants: the list answers, or a 404 says the switch is off. Any other failure is thrown. */
  async available(): Promise<boolean> {
    try {
      await apiClient.get('/audit-grants')
      return true
    } catch (e: any) {
      if (e?.response?.status === 404) return false
      throw e
    }
  },
}

/** The issue form's own refusals, before a request is sent: the same bounds the server holds. */
export function issueProblems(b: Partial<IssueBody>): string[] {
  const out: string[] = []
  const frame = FRAME_SCOPES.includes(b.scope_kind as ScopeKind)
  if (b.scope_kind !== 'developer' && b.scope_kind !== 'organization' && !frame) out.push('scope')
  if (b.scope_kind === 'organization' && !String(b.scope_ref || '').trim()) out.push('organization')
  const remoteReg = String(b.grantee_remote_registry || '').trim(), remoteId = String(b.grantee_remote_identity || '').trim()
  if (remoteReg || remoteId) {
    if (!remoteReg || !remoteId) out.push('grantee')
  } else if (!String(b.grantee_handle || '').trim() && !b.grantee_developer_id) out.push('grantee')
  const purpose = String(b.purpose || '').trim()
  if (!purpose || purpose.length > 500) out.push('purpose')
  const d = Number(b.expires_in_days)
  if (!Number.isInteger(d) || d < 1 || d > MAX_DAYS) out.push('days')
  if (frame && !/^\d{6,8}$/.test(String(b.totp_code || '').trim())) out.push('code')
  return out
}

/** The grants in the order a person reads them: live first, then by when they end (soonest first), the rest newest first. */
export function grantsInOrder(rows: AuditGrant[]): AuditGrant[] {
  const live = rows.filter(g => g.state === 'live').sort((a, b) => a.expires_at.localeCompare(b.expires_at))
  const rest = rows.filter(g => g.state !== 'live').sort((a, b) => b.created_at.localeCompare(a.created_at))
  return [...live, ...rest]
}

// ── V0674 74-RF2: audit openings, the grantee's side (routers/audit_grants.py, services/audit_openings.py) ────────────────
export type OpeningState = 'requested' | 'delivered' | string
export interface AuditOpening {
  id: string
  grant_id: string
  attestation_id: string
  agent_did: string
  state: OpeningState
  requested_at: string | null
  delivered_at: string | null
}
