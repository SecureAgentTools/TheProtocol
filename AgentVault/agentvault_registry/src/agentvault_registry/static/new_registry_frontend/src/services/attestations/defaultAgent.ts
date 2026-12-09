/**
 * V0681 80-F1: the attestations page's agent picker opens on the agent the person acts as. It opened on the first agent of the list
 * (on Gallery, the cooperative's treasury while the person acted as the wallet), so the page showed another agent's attestations.
 * The acting agent when it is in the list; else the list's first; else none.
 */
export function defaultAgentDid(list: Array<{ did?: string | null }>, actingDid: string | null | undefined): string {
  if (actingDid && list.some((a) => a.did === actingDid)) return actingDid
  return list[0]?.did || ''
}
