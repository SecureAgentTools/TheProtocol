// V0663 — agent workflows API. A workflow is a parent record over Guild orders; every route is agent tier (the header's acting
// agent), like the Guild. Server rules: services/workflows.py + services/workflow_rules.py.
import { apiClient } from './client'

export interface WorkflowRuleset {
  bonded_only?: boolean
  min_reputation?: number
  min_proven_orders?: number
  max_price?: number
  org_ids?: string[]
  independent_of?: string[]
}

export interface WorkflowStepView {
  key: string
  position: number
  role: string
  spec?: string | null
  acceptance?: string | null
  budget: string
  /** 90-GP: set where the step's order was awarded below its budget: the price it went for */
  awarded_amount?: string | null
  deadline_seconds?: number | null
  ruleset: WorkflowRuleset
  input_from?: string | null
  order_id?: string | null
  order_status?: string | null
  output_hash?: string | null
  receipt?: string | null
  needs_attention: boolean
  // V0677 77-WF1 to WF3: an organization's run's step (services/workflows.py _org_view)
  attempt?: number
  skipped?: { at: string | null; by: string | null } | null
  no_pass?: { resolution: string | null; why: string } | null
  parked?: { sentence: string; at: string | null; kept_order_id?: string; deposit?: string } | null
  depends_on?: string[]
  waits_on?: string[]
  acts?: Array<'post_again' | 'skip'>
  test?: { agreement: Record<string, any>; agreed: boolean | null; state: string | null; note: string | null } | null
}

export interface ChainLink { step: string; output_hash: string; prev: string; receipt: string }

/** V0664: the template a workflow was made from (POST /workflow-templates/{tid}/instantiate), null when made by hand. */
export interface WorkflowTemplateRef { id: string; version: number | null; content_hash: string | null; title: string | null }

export interface WorkflowView {
  id: string
  owner_did: string
  title: string
  status: 'draft' | 'running' | 'done' | 'cancelled' | string
  ruleset: WorkflowRuleset
  ruleset_hash: string
  total_budget: string
  currency: string
  escrow_note: string
  steps: WorkflowStepView[]
  chain: ChainLink[]
  chain_ok: boolean
  chain_problem?: string | null
  posted_order_id?: string | null
  template?: WorkflowTemplateRef | null
  // V0677 77-WF1/WF2: an organization's run
  organization?: { id: string; commissioner_did: string | null; started_at: string | null; room_id: string | null; card_message_id?: string | null } | null
  posted_order_ids?: string[]
  parked_steps?: { step: string; sentence: string }[]
}

/** V0677 77-WF4: one of an organization's runs, as GET /workflows?organization_id= lists it. */
export interface OrgRunItem {
  id: string; title: string; status: string; total_budget: string; currency: string; created_at: string | null; started_at: string | null
  commissioner_did: string | null; room_id: string | null
  steps: { steps: number; posted: number; done: number; skipped: number; parked: number }
}

export interface WorkflowListItem { id: string; title: string; status: string; total_budget: string; currency: string; created_at: string; template?: WorkflowTemplateRef | null }

export interface StepCandidates { step: string; rules: WorkflowRuleset; scope: string; passing: string[]; refused: number; considered: number }

export interface WorkflowBody {
  title: string
  total_budget: number
  currency?: string
  ruleset?: WorkflowRuleset
  steps: Array<{
    key: string
    role: string
    spec?: string
    acceptance?: string
    budget: number
    deadline_seconds?: number
    ruleset?: WorkflowRuleset
    input_from?: string
  }>
}

export const workflowsApi = {
  async create(body: WorkflowBody): Promise<WorkflowView> {
    const { data } = await apiClient.post('/workflows', body)
    return data
  },
  async mine(limit = 50): Promise<{ workflows: WorkflowListItem[] }> {
    const { data } = await apiClient.get('/workflows', { params: { limit } })
    return data
  },
  /** V0677 77-WF4: an organization's runs, for its agents that may commission for it; the answer names the organization it listed. */
  async orgRuns(orgId: string, limit = 50): Promise<{ workflows: OrgRunItem[]; organization_id?: string | null }> {
    const { data } = await apiClient.get('/workflows', { params: { organization_id: orgId, limit } })
    return data
  },
  async postAgain(id: string, stepKey: string): Promise<WorkflowView> {
    const { data } = await apiClient.post(`/workflows/${encodeURIComponent(id)}/steps/${encodeURIComponent(stepKey)}/post-again`)
    return data
  },
  async skip(id: string, stepKey: string): Promise<WorkflowView> {
    const { data } = await apiClient.post(`/workflows/${encodeURIComponent(id)}/steps/${encodeURIComponent(stepKey)}/skip`)
    return data
  },
  async get(id: string): Promise<WorkflowView> {
    const { data } = await apiClient.get(`/workflows/${encodeURIComponent(id)}`)
    return data
  },
  async candidates(id: string, stepKey: string): Promise<StepCandidates> {
    const { data } = await apiClient.get(`/workflows/${encodeURIComponent(id)}/steps/${encodeURIComponent(stepKey)}/candidates`)
    return data
  },
  async advance(id: string): Promise<WorkflowView> {
    const { data } = await apiClient.post(`/workflows/${encodeURIComponent(id)}/advance`)
    return data
  },
  async cancel(id: string): Promise<WorkflowView> {
    const { data } = await apiClient.post(`/workflows/${encodeURIComponent(id)}/cancel`)
    return data
  },
}
