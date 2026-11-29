// V0677 77-W3 (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6, part W3): the one rule of who may release or reject a contract's milestone, for every
// shell that offers it (the desk's pane now; Pocket's part W5 next). The registry decides again (routers/contracts_v2.py: only the client releases or rejects;
// a reject turns the contract into a dispute and files it): this only never offers what the acting identity may not do (the design's never-do 2).
import type { ContractV2, MilestoneV2 } from '@/services/api/contractsV2'

export const MILESTONE_REJECT_MAX = 500          // RejectIn.reason, routers/contracts_v2.py
const LIVE = ['agreed', 'in_progress']

export type DoorWhy = 'not_client' | 'not_handed_in' | 'not_live' | 'replica' | 'order' | null

export function milestoneDoors(c: Pick<ContractV2, 'status' | 'client_did' | 'origin_surface' | 'replica'> | null, m: Pick<MilestoneV2, 'status'>,
  actingDid: string | null | undefined): { release: boolean; reject: boolean; why: DoorWhy } {
  const no = (why: DoorWhy) => ({ release: false, reject: false, why })
  if (!c) return no('not_live')
  if (c.replica) return no('replica')                         // a replica's decisions are its home registry's
  if (c.origin_surface === 'guild') return no('order')        // a contract a Guild order opened is accepted or rejected on its order
  if (!LIVE.includes(c.status)) return no('not_live')
  if (m.status !== 'submitted') return no('not_handed_in')
  if (!actingDid || actingDid !== c.client_did) return no('not_client')
  return { release: true, reject: true, why: null }
}

export function milestoneRejectReady(text: string | null | undefined): boolean {
  const t = (text || '').trim()
  return t.length > 0 && t.length <= MILESTONE_REJECT_MAX
}
