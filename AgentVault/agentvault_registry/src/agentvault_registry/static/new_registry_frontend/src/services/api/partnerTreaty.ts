/**
 * V0685 85-B3: this frame's treaties with partner roots (routers/federation_licence.py): each treaty's state (active,
 * draining, severed), the FX dead letters still open that name the root, what this frame's TEG lets each of the root's
 * frames take out of the FX reserve per window, and the withdrawal (a drain, or an emergency sever).
 */
import { apiClient } from './client'

export type TreatyState = 'active' | 'draining' | 'severed'

export interface TreatyFrame { trust_domain: string; fx_cap: string | null; fx_used: string | null }

export interface OpenDeadLetter {
  id: number
  route_id: string | null
  amount: string
  currency: string | null
  phase: string | null
  status: string | null
  swap_stage: string | null
  created_at: string | null
}

export interface Treaty {
  trust_domain: string
  treaty: TreatyState | null
  genesis_hash: string | null
  opted_in_at: string | null
  drain_started_at: string | null
  drain_reason: string | null
  drain_note: string | null
  drain_sunset_seconds: number | null
  sunset_at: string | null
  severed_at: string | null
  sever_reason: string | null
  withdrawn_at: string | null
  sever_report: { spire_left?: string[]; deactivated?: number[]; trust_domains?: string[] } | null
  open_dead_letters: OpenDeadLetter[] | null
  open_dead_letter_count: number | null
  frames: TreatyFrame[]
}

export interface PartnersStatus {
  roots: Array<{ trust_domain: string; state: string | null; terms_hash: string | null; opted_in: string | null }>
  root_unreadable: string | null
  opt_ins: Treaty[]
  fx_window_hours: number | null
  fx_peers_error: string | null
  settle_seconds: number | null
  partner_rows: Array<{ id: number; name: string; trust_domain: string; status: string; licence_state: string | null }>
}

export interface WithdrawAnswer extends Partial<Treaty> {
  trust_domain: string
  teg_stop?: { asked: boolean; ok?: boolean; error?: string }
}

export const partnerTreatyApi = {
  async status(): Promise<PartnersStatus> {
    const r = (await apiClient.get('/admin/federation/partners')).data
    return { ...r, opt_ins: Array.isArray(r?.opt_ins) ? r.opt_ins : [] }
  },
  /** a withdrawal starts the treaty's drain; `emergency` severs it at once */
  async withdraw(trustDomain: string, reason: string, emergency: boolean): Promise<WithdrawAnswer> {
    return (await apiClient.post('/admin/federation/partners/withdraw',
      { trust_domain: trustDomain, reason, emergency })).data
  },
}
