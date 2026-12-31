/**
 * V0691 91-PA: the two acts that connect two networks again after a long absence (routers/federation_peers.py,
 * services/partner_identity.py). `look` changes nothing; `use` puts the partner's current identity in place after a
 * person has entered the whole check code the other side gave. The page says every refusal in its own words, so
 * neither request raises the client's notices.
 */
import { apiClient } from '@/services/api/client'

export interface IdentityCopy {
  code: string
  ends_at: string
}

export interface Look {
  peer_id: number
  trust_domain: string
  held: IdentityCopy | null
  partner: IdentityCopy & { read_at: string }
  ours: { code: string }
  same: boolean
  never_seen: boolean
  note: string | null
}

export interface Used {
  peer_id: number
  trust_domain: string
  held: IdentityCopy
  as_compared: boolean
  renewal_set_up: boolean
  ours: { code: string }
}

/** A refusal or a failure, as the page reads it. */
export interface Answer {
  status: number
  /** the registry's short word for its own refusal ('' for any other failure) */
  reason: string
  /** the registry's sentence, shown where the page has no words of its own for the reason */
  sentence: string
  ourCode: string
}

const QUIET = { expectedStatuses: [403, 404, 409, 502, 503], quietRateLimit: true, quietNoAnswer: true }

export async function lookAtIdentity(peerId: number): Promise<Look> {
  const r = await apiClient.post(`/federation/peers/${peerId}/identity/look`, undefined, QUIET)
  return r.data
}

export async function putIdentity(peerId: number, checkCode: string): Promise<Used> {
  const r = await apiClient.post(`/federation/peers/${peerId}/identity/use`, { check_code: checkCode }, QUIET)
  return r.data
}

export function answerOf(error: any): Answer {
  const data = error?.response?.data || {}
  return {
    status: Number(error?.response?.status || 0),
    reason: typeof data.reason === 'string' ? data.reason : '',
    sentence: typeof data.detail === 'string' ? data.detail : '',
    ourCode: typeof data.our_code === 'string' ? data.our_code : '',
  }
}
