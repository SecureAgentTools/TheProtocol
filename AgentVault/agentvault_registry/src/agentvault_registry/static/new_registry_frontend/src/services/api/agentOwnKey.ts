import type { AxiosRequestConfig } from 'axios'
import { apiClient } from './client'

/** V0688: the key an agent made itself, as its registry knows it (routers/agent_mtls, own_key_for_the_owner): the public half and
 * what it was used for. `public_key` is the key's compressed point in base64, as `tp-proxy keygen` prints it. With `held_at` the
 * agent handed the key over: it signs the agent in, and no other key gets a certificate for this agent. Without it, the key is the
 * one of the agent's latest certificate and nothing more. */
export interface AgentOwnKey {
  alg: string
  key_id: string
  public_key: string
  held_at: string | null
  signed_in_at: string | null
  last_signed_in_at: string | null
  first_certificate_at: string | null
  last_certificate_at: string | null
  certificate_until: string | null
}

/** What an agent signs in with, beside its client ID: the key, and since when its client secret is switched off (null while it works). */
export interface AgentSignIn {
  own_key: AgentOwnKey | null
  client_secret_off_at: string | null
}

/** The registry answers 404 to anyone but the agent's owner, and one from before V0688 to everybody: there is nothing to show then
 * (null). */
export async function readOwnKey(did: string): Promise<AgentSignIn | null> {
  try {
    const { data } = await apiClient.get(`/agents/${encodeURIComponent(did)}/own-key`, { expectedStatuses: [404] })
    return data
  } catch (e: any) {
    if (e?.response?.status === 404) return null
    throw e
  }
}

/** The owner's two acts (routers/agent_key): the client secret is switched off, or the agent's own key is released. */
export type OwnKeyAct = 'secret-off' | 'release'
const ADDRESS: Record<OwnKeyAct, string> = { 'secret-off': 'client-secret/off', release: 'own-key/release' }

/** What the owner confirms an act with: the account's password, and for an account with a second factor a code or the id of the
 * confirmation approved on the phone. */
export interface OwnerConfirms {
  password: string
  totp_code?: string
  challenge_id?: string
}

/** Both answer the new state. The caller puts every refusal into words itself, and a 401 here asks for the second factor: it is no
 * sign that the session ended, so the client must neither refresh it nor send the request again (as at a credential reset). */
export async function ownKeyAct(did: string, act: OwnKeyAct, body: OwnerConfirms): Promise<AgentSignIn> {
  const how: AxiosRequestConfig & { _skipLogoutOn401?: boolean } = {
    _skipLogoutOn401: true, expectedStatuses: [400, 401, 403, 404, 409, 422, 429],
  }
  const { data } = await apiClient.post<AgentSignIn>(`/agents/${encodeURIComponent(did)}/${ADDRESS[act]}`, body, how)
  return data
}
