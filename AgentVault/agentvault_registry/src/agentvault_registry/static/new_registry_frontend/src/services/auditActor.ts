/**
 * V0670 70-C15: who an audit row's actor is. An admin row's actor_id is a developer id (a whole number) for a person, and the agent's DID
 * for a row an organization's agent door wrote (V0669, org_commission). Only a developer id may be looked up as a developer
 * (/admin/developers/{id}); a DID asked there answers 422.
 */
export function isDeveloperId(id: string | number | null | undefined): boolean {
  return id != null && /^\d+$/.test(String(id))
}

export function isAgentDid(id: string | null | undefined): boolean {
  return !!id && String(id).startsWith('did:')
}

/** The end of a DID: agents on one registry share its long prefix, so the tail is what tells two apart. */
export function didTail(did: string): string {
  const s = String(did || '')
  return s.length > 12 ? `…${s.slice(-8)}` : s
}
