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
  created_at: string
  expires_at: string
  revoked_at: string | null
  revoke_reason: string | null
  read_count: number
  last_read_at: string | null
  state: GrantState
  reads_available: { name: string; reads: string }[]
}

export interface AuditRead {
  read_name: string
  endpoint: string
  rows_returned: number
  reader_developer_id: number | null
  read_at: string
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
  async list(): Promise<{ about_me: AuditGrant[]; held: AuditGrant[] }> {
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
  async read(id: string, name: string): Promise<{ grant_id: string; read: string; served_at: string; data: unknown }> {
    return (await apiClient.get(`/audit/${encodeURIComponent(id)}/${encodeURIComponent(name)}`)).data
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
