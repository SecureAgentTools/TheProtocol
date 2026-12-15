/**
 * V0685 85-LB2: the landing page's ledger events counter, derived live from the serving frame's emission policy.
 *
 * The rule: the sum of the event store's per-type counts (`event_counts` in /api/v1/public/eventstore-stats) over the
 * event types whose emission-policy row (/api/v1/agents/locations/emission-policies) emits from the registry or from
 * the TEG. A stored type whose row emits from neither is left out, and so is a stored type with no row. The store's
 * `total_events` is not read: it is a separate figure and need not equal the per-type sum. Each frame's own policy
 * decides, so the same page counts what the frame serving it emits. Null while either answer is missing or is not
 * what the route answers, or the policy names no type that emits: the page shows a dash, never a remembered number.
 */

/** One row of the emission policy, as the route answers it. */
export interface EmissionPolicyRow {
  event_type: string
  emit_from_registry?: boolean
  emit_from_teg?: boolean
}

/** The event types the policy emits from the registry or the TEG. Takes the route's answer ({ policies: [...] }) or
 *  its list; null when it is neither, and null when no row emits (an empty policy is no reading, so the page shows the
 *  dash rather than a count of 0). */
export function emittingTypes(policies: unknown): Set<string> | null {
  const rows: unknown = Array.isArray(policies)
    ? policies
    : (policies && typeof policies === 'object' ? (policies as { policies?: unknown }).policies : null)
  if (!Array.isArray(rows)) return null
  const out = new Set<string>()
  for (const r of rows) {
    if (!r || typeof r !== 'object') continue
    const row = r as Partial<EmissionPolicyRow>
    if (typeof row.event_type !== 'string' || !row.event_type) continue
    if (row.emit_from_registry === true || row.emit_from_teg === true) out.add(row.event_type)
  }
  return out.size > 0 ? out : null
}

/** The ledger events counter: the store's per-type counts summed over the types the policy emits (the rule above). */
export function countLedgerEvents(stats: unknown, policies: unknown): number | null {
  const counts: unknown = stats && typeof stats === 'object' ? (stats as { event_counts?: unknown }).event_counts : null
  if (!counts || typeof counts !== 'object' || Array.isArray(counts)) return null
  const emitting = emittingTypes(policies)
  if (!emitting) return null
  let sum = 0
  for (const [type, n] of Object.entries(counts as Record<string, unknown>)) {
    if (!emitting.has(type)) continue
    if (typeof n !== 'number' || !Number.isFinite(n) || n < 0) continue
    sum += n
  }
  return sum
}
