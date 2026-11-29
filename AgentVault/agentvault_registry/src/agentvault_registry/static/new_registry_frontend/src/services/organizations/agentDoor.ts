/**
 * V0669 T17 (order gwo_7a9ef3e3): what the organization's console shows of the agent door. Pure.
 *
 * The server has the door (an organization's agent holding the `guild.post_for_org` grant posts, awards, names the room, verifies and cancels the organization's
 * orders, routers/org_commission.py) and its limits (an agent's DID is a key of settings.procurement_limits beside a member's developer id; procurement_limit_day):
 * the Agents tab shows which agents hold the grant and each one's own limit per order (owners edit it, as the Members tab edits a member's), the orders list names
 * the commissioner and a payout held for an administrator, the Settings tab shows the day budget beside what is committed in the last 24 hours.
 */

export const COMMISSION_PERMISSION = 'guild.post_for_org'

/** Whether a live org grant carries the commissioning permission. */
export function holdsCommissionGrant(grant: { permissions?: string[] } | null | undefined): boolean {
  return !!grant && Array.isArray(grant.permissions) && grant.permissions.includes(COMMISSION_PERMISSION)
}

/** An agent's per-order procurement limit: its own entry in procurement_limits, else the organization's default, else unlimited (0 is unlimited and overrides). */
export function agentProcurementCap(settings: Record<string, any> | null | undefined, did: string): { text: string; overridden: boolean; unlimited: boolean } {
  const s = settings || {}
  const overrides = s.procurement_limits && typeof s.procurement_limits === 'object' ? s.procurement_limits : {}
  const pick = (raw: unknown, overridden: boolean) => {
    const v = Number(raw)
    const unlimited = !v || Number.isNaN(v) || v <= 0
    return { text: unlimited ? 'Unlimited' : String(raw), overridden, unlimited }
  }
  if (did in overrides) return pick(overrides[did], true)
  return pick(s.procurement_limit_default, false)
}

/** The whole procurement_limits map the settings PUT replaces, with this agent's entry set to the draft (an empty draft removes it). A new object. */
export function limitsWith(settings: Record<string, any> | null | undefined, did: string, draft: string | number | null | undefined): Record<string, string> {
  const base = settings && typeof settings.procurement_limits === 'object' && settings.procurement_limits ? settings.procurement_limits : {}
  const out: Record<string, string> = { ...base }
  const v = String(draft ?? '').trim()
  if (v === '') delete out[did]
  else out[did] = v
  return out
}

/** The agent that commissioned an order (the order's `posted` event actor when it is not the treasury), or '' (the developer door's orders have none). */
export function commissionerOf(order: { commissioner_did?: string | null } | null | undefined): string {
  return String(order?.commissioner_did || '')
}

/** A payout held with the commissioning agent for an administrator: held, the amount and the agent holding it. */
export function heldPayout(order: { payout_held?: boolean; held_payout_amount?: string | null; held_by_did?: string | null } | null | undefined):
  { held: boolean; amount: string; by: string } {
  if (!order || !order.payout_held) return { held: false, amount: '', by: '' }
  return { held: true, amount: String(order.held_payout_amount ?? ''), by: String(order.held_by_did ?? '') }
}

const trim = (n: string): string => (n.includes('.') ? n.replace(/0+$/, '').replace(/\.$/, '') : n)

/** The Settings tab's day budget line: the limit (when there is one), what the last 24 hours committed, what is left; null when the server gave no answer. */
export function dayBudget(day: { limit: string | null; committed: string; window_hours?: number } | null | undefined):
  { hasLimit: boolean; limit: string; committed: string; left: string; over: boolean } | null {
  if (!day || day.committed === undefined || day.committed === null) return null
  const committed = Number(day.committed)
  if (day.limit === null || day.limit === undefined || day.limit === '') {
    return { hasLimit: false, limit: '', committed: trim(String(day.committed)), left: '', over: false }
  }
  const limit = Number(day.limit)
  const left = Math.max(0, Math.round((limit - committed) * 1e9) / 1e9)
  return { hasLimit: true, limit: trim(String(day.limit)), committed: trim(String(day.committed)), left: trim(String(left)), over: committed > limit }
}
