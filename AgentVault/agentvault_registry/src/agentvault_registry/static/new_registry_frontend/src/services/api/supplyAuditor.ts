/**
 * services/api/supplyAuditor.ts — Supply auditor observability (§pass28 Phase 4).
 *
 *   GET /admin/supply-auditor/status   — per-registry cycles + breaches + live audit
 *   GET /admin/supply-auditor/events   — SupplyInvariantBreach event feed
 *
 * Auth: admin_platform.
 */
import { apiClient } from './client'

export interface SupplyRegistryRow {
  // null: not read; `healthy` is null unless both the breach count and the delta were read
  registry_id: string
  cycles_24h: number | null
  breaches_24h: number | null
  errors_24h: number | null
  last_delta: number | null
  net_supply: number | null
  total_circulating: number | null
  healthy: boolean | null
}

export interface SupplyAuditLive {
  status?: string             // "OK" | "BREACH"
  delta?: string | number
  net_supply?: string | number
  total_circulating?: string | number
  tokens_issued?: string | number
  tokens_destroyed?: string | number
  tokens_fees_collected?: string | number
  audited_at_iso?: string
}

export interface SupplyLocalCycle {
  // the figures are null until this process has audited once
  status: string | null
  delta: string | null
  net_supply: string | null
  total_circulating: string | null
  tokens_issued: string | null
  tokens_destroyed: string | null
  tokens_fees: string | null
  last_audit_iso: string | null
  consecutive_failures: number
}

export interface SupplyStatusResponse {
  // null: that part could not be read, and `unread` names the place
  summary: {
    cycles_24h: number | null
    breaches_24h: number | null
    errors_24h: number | null
    registries_reporting: number | null
    live_status: string | null
    live_delta: string | number | null
    live_net_supply: string | number | null
    live_total_circulating: string | number | null
  }
  errors_by_reason: Record<string, number> | null
  per_registry: SupplyRegistryRow[] | null
  live_audit: SupplyAuditLive | null
  local_last_cycle: SupplyLocalCycle
  snapshot_iso: string
  unread?: string[]
}

export interface SupplyBreachEvent {
  event_id: string | null
  timestamp: string | null
  delta: string | null
  net_supply: string | null
  total_circulating: string | null
  tokens_issued: string | null
  tokens_destroyed: string | null
  tokens_fees: string | null
  tolerance: string | null
  auto_lockdown: boolean | null
  audit_type: string | null
  detected_at: string | null
}

export interface SupplyEventsResponse {
  events: SupplyBreachEvent[] | null   // null: the store did not answer
  total_returned: number | null
  unread?: string[]
  filters_applied: { limit: number }
}

export async function getSupplyAuditorStatus(): Promise<SupplyStatusResponse> {
  const r = await apiClient.get<SupplyStatusResponse>('/admin/supply-auditor/status')
  return r.data
}

export async function getSupplyAuditorEvents(limit = 50): Promise<SupplyEventsResponse> {
  const r = await apiClient.get<SupplyEventsResponse>(`/admin/supply-auditor/events?limit=${limit}`)
  return r.data
}
