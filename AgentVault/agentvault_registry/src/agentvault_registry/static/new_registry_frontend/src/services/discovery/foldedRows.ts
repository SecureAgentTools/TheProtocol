/**
 * V0684 83-PF: the rows Discover folds in after the registry's own page, and which of them a filter lets through.
 *
 * Discover shows one list from three sources: the registry's own page (its agents and the agents it mirrors from other
 * registries), the cross-currency rescue (other registries' agents the page's cap would bury) and the federated index
 * (agents on registries this one does not mirror). The registry answers every filter for its own page. A folded row is
 * appended after that page, so while a filter narrows the list, a folded row shows only when it meets that filter:
 *  - the origin filter is answered from the row's registry (a folded row is never this registry's own);
 *  - "bonded only" is answered from the row's bond;
 *  - any other filter (a search, pricing, a tag, verified, live, answerable, the quantum, machine and compute filters)
 *    cannot be answered from a folded row: an index row carries none of those facts, and a rescue row that meets one is
 *    on the registry's filtered page already. The row stays out.
 * Which parameters narrow is read from the request itself, so a filter added to the request later keeps the folded rows
 * out until a rule here answers it. With no filter on, the list is as before.
 */

/** Request parameters that order, page or widen the list: none of them narrows which agents are listed. */
const NOT_NARROWING = new Set(['sort', 'limit', 'offset', 'include_unbonded'])

/** Whether a request parameter is set the way the request sends it (an empty text, list or false is not sent). */
function isSet(v: unknown): boolean {
  if (v == null || v === false) return false
  if (typeof v === 'string') return v.trim() !== ''
  if (typeof v === 'number') return v !== 0 && !Number.isNaN(v)
  if (Array.isArray(v)) return v.length > 0
  if (typeof v === 'object') return Object.values(v as Record<string, unknown>).some(isSet)
  return !!v
}

/** The request parameters that narrow the list, in the request's own order. */
export function narrowingFilters(params: Record<string, unknown>): string[] {
  return Object.keys(params || {}).filter((k) => !NOT_NARROWING.has(k) && isSet(params[k]))
}

/** The registry a row comes from, lower-case; '' for a row of this registry or one that names none. */
function originOf(row: any): string {
  if (row?.is_local === true) return ''
  const name = row && 'originRegistry' in row ? row.originRegistry : row?.origin_registry_name
  return String(name || '').trim().toLowerCase()
}

export interface FoldScope {
  /** The registry choice is "other registries" with no registry picked: every folded row is another registry's. */
  everyOtherRegistry?: boolean
}

/** Whether a folded row meets every filter the request narrows by (no filter: it does). */
export function foldedRowMeets(row: any, params: Record<string, unknown>, scope: FoldScope = {}): boolean {
  for (const key of narrowingFilters(params)) {
    if (key === 'origins') {
      const origin = originOf(row)
      if (!origin) return false
      if (scope.everyOtherRegistry) continue
      const picked = (Array.isArray(params.origins) ? params.origins : []).map((o) => String(o).trim().toLowerCase())
      if (!picked.includes(origin)) return false
      continue
    }
    if (key === 'bonded_only') {
      if (row?.is_bonded !== true) return false
      continue
    }
    return false
  }
  return true
}

/** The key a row is the same agent by, across the three sources. */
function rowKey(a: any): string {
  return String(a?.agent_did || a?.did || a?.id || '').toLowerCase()
}

export interface FoldInput {
  /** The registry's own page. */
  page: any[]
  /** The cross-currency rescue, as the registry listed it. */
  foreign: any[]
  /** The federated index's entries. */
  index: any[]
  /** Whether agents without a bond are asked for (the index rows follow the registry's bond gate). */
  includeUnbonded: boolean
  /** The request the page was asked with. */
  params: Record<string, unknown>
  scope?: FoldScope
  /** An index entry in the shape of a page row. */
  toRow: (entry: any) => any
}

export interface Folded {
  /** Rescue rows to append: not on the page, meeting the filters. */
  foreign: any[]
  /** Index rows to append: held nowhere here, past the bond gate, meeting the filters. */
  index: any[]
  /** Index rows the bond gate holds back that meet the filters otherwise (what "show them" would add). */
  withheld: number
}

export function foldRows(src: FoldInput): Folded {
  const meets = (row: any) => foldedRowMeets(row, src.params, src.scope)
  const onPage = new Set(src.page.map(rowKey))
  const foreign = src.foreign.filter((a) => !onPage.has(rowKey(a)) && meets(a))
  // a row this registry holds (on the page or in the rescue) is never folded in from the index
  const here = new Set([...onPage, ...src.foreign.map(rowKey)])
  const notHere = src.index.filter((e) => e?.did && !here.has(String(e.did).toLowerCase()))
  const index = notHere.filter((e) => src.includeUnbonded || !!e?.bond?.isBonded).map(src.toRow).filter(meets)
  const withheld = src.includeUnbonded ? 0 : notHere.filter((e) => !e?.bond?.isBonded).map(src.toRow).filter(meets).length
  return { foreign, index, withheld }
}
