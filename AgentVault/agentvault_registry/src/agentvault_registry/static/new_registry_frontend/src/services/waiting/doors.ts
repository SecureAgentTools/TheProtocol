/**
 * 91-IN: where a row of the waiting list leads (DESIGN_91IN section 3): to the page that has the button for it, on the
 * phone or on the desk. `console` says that the page is one of the full console's, so the phone says so before the tap.
 * Pure: the one component that opens rows does the switching and the routing.
 */
import type { RouteLocationRaw } from 'vue-router'
import type { WaitingRow } from '@/services/api/waiting'

export interface WaitingDoor { to: RouteLocationRaw; console: boolean }

const seg = (v: string | null | undefined) => encodeURIComponent(String(v || ''))

export function doorOf(row: WaitingRow, inPocket: boolean): WaitingDoor {
  const id = row.opens.id || ''
  const org = row.opens.org_id || row.for.org_id || ''
  const desk = (to: RouteLocationRaw): WaitingDoor => ({ to, console: inPocket })
  const here = (to: RouteLocationRaw): WaitingDoor => ({ to, console: false })
  switch (row.opens.page) {
    case 'room': {
      const query: Record<string, string> = row.opens.ref ? { approval: row.opens.ref } : {}
      return here(inPocket ? { path: `/pocket/ourchat/${seg(id)}`, query } : { name: 'desk-ourchat-thread', params: { id }, query })
    }
    case 'order':
      // an organization's own order is decided on the organization's page, never with an agent of one's own
      if (org) return desk({ path: '/organization', query: { org, tab: 'treasury', order: id } })
      return here(inPocket ? { path: '/pocket/payments', query: { order: id } } : { path: `/guild/orders/${seg(id)}` })
    case 'contract':
      return desk({ path: `/guild/contracts/${seg(id)}` })
    case 'spend':
      // one request, decided in a sheet over the list (also where the organization's owner is asked)
      return here({ path: inPocket ? '/pocket/needs-you' : '/needs-you', query: { spend: id } })
    case 'confirm':
      // the page where this device's key signs
      return here({ path: '/pocket/approvals' })
    case 'dispute':
      return here(inPocket ? { path: '/pocket/needs-you', query: { dispute: id } } : { path: '/disputes', query: { id } })
    case 'organization':
      return desk({ path: '/organization', query: { org: id, tab: 'agents' } })
    case 'workflow':
      return desk({ path: row.for.org_id ? `/organization/runs/${seg(id)}` : '/workflows' })
    case 'vote':
      // a members' ballot on a code change is cast on the Code changes page
      if (row.kind === 'code_vote') return desk({ path: '/code-changes' })
      return here(inPocket ? { path: '/pocket/needs-you', query: { sheet: 'senate' } } : { path: '/senate' })
    case 'funding':
      return desk({ name: 'admin-developers' })
    case 'attestation':
      return desk({ path: '/attestations' })
    case 'look':
      // 91-OL2: an organization's look is voted on in its page's part Look (the change's own card has the buttons)
      return desk({ path: '/organization', query: { org, tab: 'look' } })
    case 'staking':
      return here(inPocket ? { path: '/pocket/home', query: { sheet: 'stake' } } : { path: '/locks' })
    case 'memory':
      // V0692 92-M4: one proposal, old and new side by side
      return desk({ name: 'memory-proposal', params: { id } })
    case 'payments':
      // 91-PD: the payments of the agent that pays, open on My agents ("Pay" and "Do not pay" stand on the row itself too)
      return desk({ path: '/my-agents', query: { payments: row.opens.act_as || '1' } })
  }
}

/** A ballot is cast by an agent, whichever: the list names none, so the person must be acting as one of theirs. */
export function needsSomeAgent(row: WaitingRow): boolean {
  return row.opens.page === 'vote' && row.kind === 'vote'
}
