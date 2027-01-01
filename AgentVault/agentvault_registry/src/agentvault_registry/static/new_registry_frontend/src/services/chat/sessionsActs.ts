/**
 * V0692 92-SP3: what a button of the sessions writes, and where. Every button writes the line a person would write; the
 * program that keeps the sessions reads it in the room when the agent sits there, else in the direct message with it.
 */
import { chatApi } from '@/services/api/chat'
import type { Action, SessionRow } from '@/services/chat/sessionsView'

export interface Here {
  kind: string
  convId: string
  token: string
  /** the DID of the agent this direct message is with, else empty */
  dmAgent: string
}

/** "@Wren close", "@Wren stop now": only for the three that send a line. */
export function lineFor(action: Action, name: string): string {
  return `@${name} ${action === 'stop' ? 'stop now' : 'close'}`
}

/** Two of one's own agents with one name: a line in a room could not say which, the direct message with one can. */
export function nameIsAmbiguous(row: SessionRow, rows: SessionRow[]): boolean {
  const name = row.agentName.toLowerCase()
  return rows.some((r) => r.did !== row.did && r.agentName.toLowerCase() === name)
}

/** Whether the agent has a seat in this conversation. A read that fails says no: the direct message reaches it anyway. */
export async function agentSitsHere(did: string, here: Here): Promise<boolean> {
  const want = did.toLowerCase()
  if (here.kind === 'dm') return here.dmAgent.toLowerCase() === want
  try {
    if (here.kind === 'org') {
      const r = await chatApi.roomMembers(here.token, here.convId)
      return (r?.members || []).some((m: any) => m?.ptype === 'agent' && String(m.agent_did || '').toLowerCase() === want)
    }
    if (here.kind === 'room') {
      const r = await chatApi.roomInfo(here.token, here.convId)
      return (r?.members || []).some((m: any) => m?.state === 'active' && String(m.key || '').toLowerCase() === `agt:${want}`)
    }
  } catch { /* not readable for this viewer */ }
  return false
}

/** The direct message with the agent (opened when there is none yet). */
export async function dmWith(did: string, token: string): Promise<string> {
  const r = await chatApi.createConversation(token, 'dm', { ptype: 'agent', agent_did: did })
  return String(r?.conversation_id || '')
}
