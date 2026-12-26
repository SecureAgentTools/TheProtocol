/**
 * V0685 85-B3: this frame's treaties with partner roots (routers/federation_licence.py): each treaty's state (active,
 * draining, severed), the FX dead letters still open that name the root, what this frame's TEG lets each of the root's
 * frames take out of the FX reserve per window, and the withdrawal (a drain, or an emergency sever).
 */
import { apiClient } from './client'

export type TreatyState = 'active' | 'draining' | 'severed'

/**
 * V0686 86-TP: what a treaty frame may take in each direction (routers/federation_licence.py::partners_status). Every amount is a decimal
 * STRING in its ledger's unit, every time ISO 8601 in UTC; any amount can be null (not read: never draw 0), both objects can be null (an
 * answer that does not carry them), every list can be empty.
 */
/** what that frame has open on OUR reserve (our own ledger's reading) */
export interface TreatyInboundOpen { id: string; act: string; payee_did: string | null; amount: string | null; since: string | null }
export interface TreatyInbound {
  /** our unit; null when it is not known here */
  currency?: string | null
  cap: string | null
  moved: string | null
  work_moved: string | null
  reserved: string | null
  room: string | null
  window_hours: number | null
  /** null when the open ones could not be read (`error` says why) */
  open: TreatyInboundOpen[] | null
  error: string | null
}

/** one reservation we hold on THAT frame's ledger for a payment we promised */
export interface TreatyReservation {
  id: string
  act: string
  /** the payment's own id */
  reference: string | null
  /** `asked` for the few seconds the room is asked, `open` after that */
  state: 'asked' | 'open' | string
  payee_did: string | null
  amount: string | null
  currency: string | null
  reserved_amount: string | null
  reserved_currency: string | null
  since: string | null
  ends_at: string | null
  /** why a payout could not run at its last try: the ledger's own wording, not translated */
  waits: string | null
  /** a payout ran and its outcome is not known yet: nobody tries again by hand; the Parked routes list on the Cross-Frame FX Desk shows it under this id */
  swap_id: string | null
}

export interface TreatyOutboundNumbers {
  /** the partner frame's unit; null when it is not known here */
  currency?: string | null
  window_hours: number | null
  cap: string | null
  moved: string | null
  work_moved: string | null
  reserved: string | null
  room: string | null
  reserved_by_act?: Record<string, { open: number; amount: string | null }> | null
}

/** how the treaty stands on the OTHER side by its last answer */
export type TheirTreatyState = 'active' | 'winding_down' | 'ended'
export interface TreatyOutbound {
  /** when the numbers were read from the partner's ledger: they are a copy */
  said_at: string | null
  /** the last try, and why it gave no answer */
  tried_at: string | null
  error: string | null
  /** null before the first answer */
  numbers: TreatyOutboundNumbers | null
  /** our own settings: of the cap, work may use work_pct percent; of that part, A2A payments may hold a2a_pct percent reserved at once */
  shares: { work_pct: string | null; a2a_pct: string | null } | null
  treaty: { state: TheirTreatyState | null; until: string | null; why: string | null } | null
  reservations: TreatyReservation[] | null
}

export interface TreatyFrame {
  trust_domain: string
  fx_cap: string | null
  fx_used: string | null
  /** V0686 86-TP: absent on an answer that does not carry the two directions */
  inbound?: TreatyInbound | null
  outbound?: TreatyOutbound | null
}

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

/** V0686 86-AG: one of the four acts a treaty can carry (Guild work, contracts, A2A payments, audit grants) and where its switch stands on this registry */
export type ActMode = 'off' | 'closing' | 'on'
export interface TreatyAct { act: 'guild' | 'contracts' | 'a2a' | 'audit_grants' | string; label: string; mode: ActMode }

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
  /** V0686 86-AG: the four switches, and the audit grants still live to auditors homed on this root's frames (null: the count could not be read) */
  acts?: TreatyAct[]
  live_audit_grants?: number | null
  /** V0687 87-TG: the Guild orders awarded between the two networks and not paid yet, by whose board they stand on: `here`, ours with a worker over
   *  there; `there`, theirs with a worker here (null: that side could not be read) */
  guild_work?: { here: number | null; there: number | null } | null
  /** V0688 87-TC: contracts of this registry with a provider over there, and the rooms kept here for theirs (one for each milestone) */
  contract_work?: { here: number | null; there: number | null } | null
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
