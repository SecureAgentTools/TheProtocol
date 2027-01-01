// §FEPARITY-4 — the per-agent economic enforcement rail (enforcement_admin.py).
// Existed backend-complete since Phase-6 with ZERO FE callers (the audit's #2
// gap): slash, offense ladder, reward pauses, policy editor and the pending
// queue (one admin decides each held action) were MCP/curl-only. apiClient baseURL is /api/v1.
import type { StepMade } from '@/services/slashStepsMade'
import { apiClient } from './client'
import type { SlashStep } from '@/services/slashOrder'

const BASE = '/admin/enforcement'

/** GET /admin/enforcement/policy/section/slash_waterfall: the order this registry runs, the factory order, the policy
 *  version, and whether the order is this registry's own ('policy') or the factory's ('default'). */
export interface SlashOrderSection {
  section: string
  value: SlashStep[] | null
  default: SlashStep[]
  version: number
  source: 'policy' | 'default'
}

export interface SlashPreview {
  agent_did?: string
  staked_balance?: number
  slash_amount?: number
  resulting_stake?: number
  [k: string]: unknown
}
export interface EnforcementStatus {
  agent_did?: string
  status?: string
  enforcement_status?: string
  offense_count?: number
  rewards_paused_until?: string | null
  [k: string]: unknown
}
export interface PendingAction {
  id: number | string
  action?: string
  action_type?: string
  agent_did?: string
  requested_by?: string
  reason?: string
  created_at?: string
  /** V0683 83-FF: the steps a decision on it already made (null: they could not be read) */
  steps_made?: StepMade[] | null
  [k: string]: unknown
}

export interface PolicyFieldExplain {
  path: string
  value: unknown
  default: unknown
  /** 'policy' = this frame set it · 'default' = the shipped default */
  source: 'policy' | 'default'
  bounds: { min: number | null; max: number | null } | null
  in_bounds: boolean | null
  via_deprecated_key?: string
}

export interface ResolvedPolicy {
  policy_version: number
  /** 'factory_default' = never amended (NOT "unknown") · 'amended' */
  policy_source: 'factory_default' | 'amended'
  policy_hash: string
  modified_by?: string | null
  modified_at?: string | null
  policy_json: Record<string, unknown>
  governed: Record<string, PolicyFieldExplain>
  governed_paths: string[]
}

// V0682 82-FH: the funds hold (enforcement_admin.py, services/funds_hold.py). Each act answers 428 with a step-up
// challenge (services/membership parseStepUp) until a person confirms it; the caller sends the same act again with the
// approved challenge_id or a current totp_code, and the same act_id, so a resend never acts twice.
export interface FundsHoldAct {
  act: string
  act_id: string
  actor: number | null
  presence: string
  detail: Record<string, unknown>
  at: string | null
}
export interface FundsHold {
  hold_id: string
  agent_did: string
  purse_did: string
  held_on_purse: boolean
  /** null: the whole account */
  amount: string | null
  whole_account: boolean
  source: string
  /** the mode the hold was placed in: 'shadow' (trial: recorded and counted, it stops nothing) · 'enforce' (it stops
   *  what it holds until it is ended, whatever the registry's switch says later) */
  mode: string
  reason: string
  claim_ref: string | null
  also_suspended: boolean
  placed_at: string | null
  expires_at: string | null
  renewed_at: string | null
  released_at: string | null
  release_reason: string | null
  active: boolean
  buy_orders_cancelled: unknown[]
  acts?: FundsHoldAct[]
  /** V0683 83-FF: when the TEG confirmed the hold's end */
  teg_released_at?: string | null
  /** V0683 83-FF: the hold is in force here and the TEG no longer has it (found at teg_gone_at); a person ends it */
  teg_gone?: boolean
  teg_gone_at?: string | null
}
export interface FundsHoldList { mode: string; presence: string; holds: FundsHold[] }
export interface AgentFundsHolds extends FundsHoldList {
  agent_did: string
  purse_did: string
  held_on_purse: boolean
  held: boolean
}
export interface FundsHoldContextAgent {
  did: string
  status: string | null
  balance: { liquid: string; staked: string } | null
  transfers_from_held: { id: string; amount: string; at: string; from: string }[]
  sent_total: string
  held: boolean
}
export interface FundsHoldContext {
  agent_did: string
  purse_did: string
  days: number
  since: string
  owner_agents: FundsHoldContextAgent[]
  owner_agents_total: number
  owner_agents_listed: number
  spawned: { did: string; anchored: boolean; covered_by_this_hold: boolean; held: boolean }[]
  transfers_read: boolean
  source: string
  note: string
}
export interface FundsHoldProof { totp_code?: string; challenge_id?: string; act_id?: string }
export interface FundsHoldPlace extends FundsHoldProof {
  source: 'admin' | 'claim'
  /** a claim's hold: the claimed amount; an admin's hold covers the whole account */
  amount?: string
  reason: string
  claim_ref?: string
  also_suspend?: boolean
}

/** An act id for one act a person starts: the console sends it again with the proof, so the act happens once. */
export function newFundsHoldActId(): string {
  const c = (globalThis as { crypto?: Crypto }).crypto
  const r = c && typeof c.randomUUID === 'function'
    ? c.randomUUID().replace(/-/g, '')
    : Array.from({ length: 24 }, () => Math.floor(Math.random() * 16).toString(16)).join('')
  return `fhui_${r.slice(0, 24)}`
}

const holdPath = (did: string, holdId?: string, act?: string) =>
  `${BASE}/agents/${encodeURIComponent(did)}/funds-hold` + (holdId ? `/${encodeURIComponent(holdId)}` : '') + (act ? `/${act}` : '')

export const enforcementAdmin = {
  async slashPreview(did: string, amount: number): Promise<SlashPreview> {
    return (await apiClient.get(`${BASE}/agents/${encodeURIComponent(did)}/slash-preview`, { params: { amount } })).data
  },
  async slashStake(did: string, amount: number, reason: string, idempotencyKey: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/slash-stake`, { amount, reason },
      { headers: { 'Idempotency-Key': idempotencyKey } })).data
  },
  async agentStatus(did: string): Promise<EnforcementStatus> {
    return (await apiClient.get(`${BASE}/agents/${encodeURIComponent(did)}/status`)).data
  },
  async recordOffense(did: string, p: { offense_type: string; severity: number; reference?: string; disputed_amount?: number }, key: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/record-offense`, p, { headers: { 'Idempotency-Key': key } })).data
  },
  async pauseRewards(did: string, duration_days: number, reason: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/pause-rewards`, { duration_days, reason })).data
  },
  async resumeRewards(did: string, reason: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/resume-rewards`, { reason })).data
  },
  async suspend(did: string, reason: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/suspend`, { reason })).data
  },
  async reinstate(did: string, reason: string) {
    return (await apiClient.post(`${BASE}/agents/${encodeURIComponent(did)}/reinstate`, { reason })).data
  },
  async getPolicy(): Promise<Record<string, unknown>> {
    return (await apiClient.get(`${BASE}/policy`)).data
  },
  async getPolicyDefaults(): Promise<Record<string, unknown>> {
    return (await apiClient.get(`${BASE}/policy/defaults`)).data
  },
  // §FRAMEPOLICY — the policy this frame is ACTUALLY running (the stored row
  // merged onto the shipped defaults), with per-field provenance. getPolicy()
  // returns the stored ROW, which is not the same thing: a row written before a
  // section existed is missing that section and every consumer silently falls
  // back to the default.
  async getResolvedPolicy(): Promise<ResolvedPolicy> {
    return (await apiClient.get(`${BASE}/policy/resolved`)).data
  },
  async updatePolicy(policy_json: Record<string, unknown>, reason: string) {
    return (await apiClient.put(`${BASE}/policy`, { policy_json, reason })).data
  },
  // V0658 (k): the slash order every slash on this registry drains (the policy's slash_waterfall section), read and
  // replaced on its own: validated, versioned and audited like any policy change, SlashWaterfallChanged on the ledger.
  async getSlashOrder(): Promise<SlashOrderSection> {
    return (await apiClient.get(`${BASE}/policy/section/slash_waterfall`)).data
  },
  async updateSlashOrder(order: SlashStep[], reason: string): Promise<{ version?: number; slash_waterfall_changed?: boolean }> {
    return (await apiClient.put(`${BASE}/policy/section/slash_waterfall`, { value: order, reason })).data
  },
  /** One page of the queue, newest first (V0682 82-SM: the route answers `items` and the whole queue's `total`). */
  async listPending(params: { page?: number; per_page?: number } = {}): Promise<unknown> {
    return (await apiClient.get(`${BASE}/pending`, { params })).data
  },
  async approvePending(id: number | string) {
    return (await apiClient.post(`${BASE}/pending/${id}/approve`, {})).data
  },
  async rejectPending(id: number | string, reason: string) {
    return (await apiClient.post(`${BASE}/pending/${id}/reject`, { reason })).data
  },
  // V0682 82-FH: the funds hold
  async listFundsHolds(includeEnded = false): Promise<FundsHoldList> {
    return (await apiClient.get(`${BASE}/funds-holds`, { params: { include_ended: includeEnded } })).data
  },
  async agentFundsHolds(did: string): Promise<AgentFundsHolds> {
    return (await apiClient.get(holdPath(did))).data
  },
  async fundsHoldContext(did: string, days = 14): Promise<FundsHoldContext> {
    return (await apiClient.get(`${holdPath(did)}/context`, { params: { days } })).data
  },
  async placeFundsHold(did: string, body: FundsHoldPlace): Promise<{ hold: FundsHold; suspension?: { done: boolean; why?: string } }> {
    return (await apiClient.post(holdPath(did), body)).data
  },
  async renewFundsHold(did: string, holdId: string, proof: FundsHoldProof): Promise<{ hold: FundsHold }> {
    return (await apiClient.post(holdPath(did, holdId, 'renew'), proof)).data
  },
  async releaseFundsHold(did: string, holdId: string, reason: 'released' | 'resolved',
                         proof: FundsHoldProof): Promise<{ hold: FundsHold; teg_released: boolean }> {
    return (await apiClient.post(holdPath(did, holdId, 'release'), { reason, ...proof })).data
  },
  // V0683 83-FE: an escalation lets ONE slash that waits for approval take money (slash-<action id> or
  // settlement-approve-<settlement id>, as its refusal names it)
  async escalateFundsHold(did: string, holdId: string, maxAmount: string, slashRef: string,
                          proof: FundsHoldProof): Promise<{ hold: FundsHold; escalation: { escalation_id: string; max_amount: string; slash_ref: string; slash: string } }> {
    return (await apiClient.post(holdPath(did, holdId, 'escalate'), { max_amount: maxAmount, slash_ref: slashRef, ...proof })).data
  },
}
