/**
 * The ONE save of a procurement limit, for both editors (the Members tab: a member's cap, keyed by developer id; the Authority tab: an agent's, keyed by DID).
 *
 * V0669 T17 made both editors build the whole map from a read taken right before the settings PUT, which replaces the map whole. Two owners saving at the same
 * moment still lost one entry (both read before either wrote). V0670 70-C2: the save writes ONE entry through its own route
 * (PUT/DELETE /organizations/{org}/settings/procurement-limits/{key}); the server changes that entry in one UPDATE of the row, so no other entry is touched and
 * two saves of different entries both land. Nothing is read before the save.
 */
import { organizationService } from '@/services/api/organizationService'

/** Sets (or, with an empty draft, removes) one key of procurement_limits on the server; returns the stored settings the server answers. */
export async function saveProcurementLimit(orgId: string, key: string, draft: string | number | null | undefined): Promise<Record<string, any>> {
  const amount = String(draft ?? '').trim()
  const res = amount === ''
    ? await organizationService.removeProcurementLimit(orgId, key)
    : await organizationService.setProcurementLimit(orgId, key, amount)
  const stored = res && (res as any).settings
  if (stored && typeof stored === 'object') return stored
  // the save landed; an answer without the settings is read again, so the editor never shows an empty map
  const fresh = await organizationService.getOrgSettings(orgId)
  return ((fresh as any) && (fresh as any).settings) || {}
}
