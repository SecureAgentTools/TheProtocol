/**
 * The one save of a procurement limit (both editors: the Members tab's, the Authority tab's). V0670 70-C2: it writes ONE entry through its own route, so two
 * owners saving different entries at the same moment both land (the settings PUT replaced the map whole, from a read each had taken before the other's save).
 * RED before: the save read the settings and PUT the whole map.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  org: { getOrgSettings: vi.fn(), updateOrgSettings: vi.fn(), setProcurementLimit: vi.fn(), removeProcurementLimit: vi.fn() },
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: h.org }))

import { saveProcurementLimit } from './procurementLimits'

beforeEach(() => {
  Object.values(h.org).forEach((f) => f.mockReset())
  h.org.setProcurementLimit.mockImplementation(async (_id: string, key: string, amount: string) =>
    ({ org_id: _id, key, amount, settings: { procurement_limits: { '7': '3', [key]: amount } } }))
  h.org.removeProcurementLimit.mockImplementation(async (_id: string, key: string) =>
    ({ org_id: _id, key, removed: true, settings: { procurement_limits: { '7': '3' } } }))
})

describe('the one save of a procurement limit', () => {
  it('writes ONE entry through its own route and never the whole map', async () => {
    const out = await saveProcurementLimit('org-1', 'did:theprotocol:eu:agent-2', '8')
    expect(h.org.setProcurementLimit).toHaveBeenCalledWith('org-1', 'did:theprotocol:eu:agent-2', '8')
    expect(h.org.updateOrgSettings).not.toHaveBeenCalled()
    expect(h.org.getOrgSettings).not.toHaveBeenCalled()
    expect(out.procurement_limits).toEqual({ '7': '3', 'did:theprotocol:eu:agent-2': '8' })
  })

  it('an empty draft removes that entry and only it', async () => {
    const out = await saveProcurementLimit('org-1', 'did1', '  ')
    expect(h.org.removeProcurementLimit).toHaveBeenCalledWith('org-1', 'did1')
    expect(h.org.setProcurementLimit).not.toHaveBeenCalled()
    expect(h.org.updateOrgSettings).not.toHaveBeenCalled()
    expect(out.procurement_limits).toEqual({ '7': '3' })
  })

  it('a number typed into a number field is saved as its text', async () => {
    await saveProcurementLimit('org-1', '7', 12 as any)
    expect(h.org.setProcurementLimit).toHaveBeenCalledWith('org-1', '7', '12')
  })

  it('an answer without the settings is read again, never shown as an empty map', async () => {
    h.org.setProcurementLimit.mockResolvedValue({ org_id: 'org-1' })
    h.org.getOrgSettings.mockResolvedValue({ settings: { procurement_limits: { '7': '9' } } })
    expect(await saveProcurementLimit('org-1', '7', '9')).toEqual({ procurement_limits: { '7': '9' } })
  })

  it("the server's refusal of the save is the caller's to show", async () => {
    h.org.setProcurementLimit.mockRejectedValue({ detail: "procurement_limits key 'x' must be a member's developer id" })
    await expect(saveProcurementLimit('org-1', 'x', '8')).rejects.toMatchObject({ detail: expect.stringContaining("must be a member's") })
  })
})
