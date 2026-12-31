/**
 * 90-HS: the sends of this registry whose end nobody knows for more than an hour (GET /teg/open-transfers). The registry's job keeps
 * asking its ledger about each. Where the other network will never credit one, an administrator has its units given back
 * (POST /teg/open-transfers/{id}/return): the other network's ledger is asked, and only its "never" moves anything.
 */
import { apiClient } from './client'

export interface OpenTransferRow {
  transfer_id: string
  payer_did: string
  receiver_did: string | null
  amount: string | null
  target_registry_id: string | null
  /** 90-HL: 'local' is a payment inside this network; absent on a registry from before it */
  rail?: '2pc' | 'local' | 'fx' | 'deposit'
  sent_at: string | null
  asked_at: string | null
  said: string | null
}

export interface OpenTransferList {
  count: number
  rows: OpenTransferRow[]
}

/** `returned`: the units are with the sender again. `arrived`: the other side had credited it, and it is written as arrived. */
export type ReturnOutcome = 'returned' | 'arrived'

/** Why the registry did not do it, as its refusal opens; `refused` for any other (a missing right, a limit). */
export type ReturnRefusal = 'not_open' | 'no_word' | 'not_known' | 'refused'

export function returnRefusalOf(e: unknown): ReturnRefusal {
  const answer = (e as { response?: { data?: { detail?: unknown } } })?.response
  if (!answer) return 'not_known'     // no answer at all: it may have been done
  const detail = typeof answer.data?.detail === 'string' ? answer.data.detail : ''
  const code = detail.split(':', 1)[0]
  return code === 'not_open' || code === 'no_word' || code === 'not_known' ? code : 'refused'
}

export const openTransfersAdminService = {
  /** A failed read throws: an empty list is never drawn for one. */
  async list(): Promise<OpenTransferList> {
    const resp = await apiClient.get('/teg/open-transfers')
    const data = resp.data as OpenTransferList
    if (!data || !Array.isArray(data.rows)) throw new Error('open-transfers: an answer without rows')
    return data
  },

  async giveBack(transferId: string, reason: string): Promise<ReturnOutcome> {
    const resp = await apiClient.post(`/teg/open-transfers/${encodeURIComponent(transferId)}/return`, { reason })
    const outcome = (resp.data as { outcome?: unknown } | undefined)?.outcome
    if (outcome !== 'returned' && outcome !== 'arrived') throw new Error('open-transfers: an answer without an outcome')
    return outcome
  },
}
