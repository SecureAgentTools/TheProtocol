import { describe, it, expect, beforeEach, vi } from 'vitest'
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn() } }))
import { apiClient } from '@/services/api/client'
import { discoveryService } from './discovery'
import fx from '@/components/physical/__fixtures__/physicalProfile.json'

/**
 * V0683 83-PB: discover() and the physical profile and compute workload extensions. With no such filter the request
 * carries no physical_* or compute_* key; the filters go out as the registry's own parameters and nothing else in the
 * bag; the items' and the page's facets come back, and read null where the frame sent none.
 */
const answer = (data: unknown) => (apiClient.get as any).mockResolvedValueOnce({ data })
const sent = (): Record<string, unknown> => (apiClient.get as any).mock.calls.at(-1)[1].params

beforeEach(() => (apiClient.get as any).mockReset())

describe('the physical and compute filters on the discover request', () => {
  it('none asked: no physical_* or compute_* key', async () => {
    answer({ items: [], total: 0 })
    await discoveryService.discover({ q: 'x', physical: {}, compute: {} })
    expect(Object.keys(sent()).sort()).toEqual(['limit', 'offset', 'q', 'sort'])
  })

  it('asked: each filter is its own parameter; anything else in the bag is not sent', async () => {
    answer({ items: [], total: 0 })
    await discoveryService.discover({
      physical: { physical_kinematic_class: 'forklift', physical_min_payload_kg: '600', physical_safe_park: 'true', compute_role: 'x', other: 'y' },
      compute: { compute_hardware_class: 'analog', physical_site: 'z' },
    })
    expect(sent()).toMatchObject({ physical_kinematic_class: 'forklift', physical_min_payload_kg: '600', physical_safe_park: 'true',
      compute_hardware_class: 'analog' })
    for (const k of ['compute_role', 'physical_site', 'other', 'physical', 'compute']) expect(k in sent(), k).toBe(false)
  })
})

describe('the physical and compute facets in the answer', () => {
  it('an item carries its facets; a page carries facets.physical and facets.compute', async () => {
    answer({ items: [
      { id: 'c1', agent_did: fx.did, name: 'Forklift', is_local: true, physical: fx.discoverItemFacets },
      { id: 'c2', agent_did: fx.computeDid, name: 'Analog Lab', is_local: true, compute: fx.computeItemFacets },
    ], total: 2, facets: { total: 2, physical: fx.discoverFacets, compute: fx.computeDiscoverFacets } })
    const r = await discoveryService.discover({})
    expect(r.results[0].physical).toMatchObject({ kinematic_class: 'forklift', site_id: 'hall-3', jurisdiction: 'DE' })
    expect(r.results[0].compute).toBeNull()
    expect(r.results[1].compute).toMatchObject({ hardware_classes: ['analog'] })
    expect(r.results[1].physical).toBeNull()
    expect(r.facets.physical?.kinematic_classes.map((k) => k.name)).toEqual(['forklift', 'amr'])
    expect(r.facets.compute?.hardware_classes.map((k) => k.name)).toEqual(['analog'])
  })

  it('a frame that does not serve the extensions sends no such fields: all read null', async () => {
    answer({ items: [{ id: 'c1', agent_did: 'did:theprotocol:a', name: 'A', is_local: true }], total: 1, facets: { total: 1 } })
    const r = await discoveryService.discover({})
    expect(r.results[0].physical).toBeNull()
    expect(r.results[0].compute).toBeNull()
    expect(r.facets.physical).toBeNull()
    expect(r.facets.compute).toBeNull()
  })
})
