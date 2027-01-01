import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0692 92-CN point 1: the theatre over an identity server that was or was not read. */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn() } }))
vi.mock('@/services/api/canaryIronhand', () => ({
  getCanaryIronhandStatus: vi.fn().mockRejectedValue(new Error('x')),
  getCanaryIronhandEvents: vi.fn().mockRejectedValue(new Error('x')),
}))
vi.mock('@/composables/useFrameManifest', () => ({ currentOwnCurrency: () => 'ECU' }))
vi.mock('@/views/GalacticMap.vue', () => ({ default: { name: 'GalacticMap', render: () => null } }))

import IronhandTheatre from './IronhandTheatre.vue'

const opts = { global: { stubs: { Icon: true, GalacticMap: true, UserAvatar: true, GlitchOverlay: true } } }
const agent = (name: string, there: boolean | null) => ({ did: `did:theprotocol:${name}`, name, spire_entry_exists: there, status: 'active' })

async function page(summary: Record<string, unknown>, enrolled: unknown[]) {
  h.get.mockImplementation(async (url: string) => {
    if (url === '/admin/ironhand/identities') return { data: { summary: { db_enrolled: enrolled.length, db_revoked: 0, ...summary }, enrolled, revoked: [], orphans: [] } }
    throw new Error('not this test')
  })
  const w = mount(IronhandTheatre, opts)
  await flushPromises()
  return w
}

describe('the IRONHAND theatre over a server that was or was not read', () => {
  beforeEach(() => { h.get.mockReset() })

  it('not read: the fabric is not nominal, the entries are a dash, no dot warns', async () => {
    const w = await page({ spire_read: false, agent_entries: null, total_spire_entries: null, orphan_entries: null, missing_entries: null }, [agent('a', null)])
    expect(w.findAll('.iht-pill')[0].text()).toContain('NOT CHECKED')
    expect(w.findAll('.iht-pill')[0].text()).not.toMatch(/NOMINAL|DEGRADED/)
    expect(w.findAll('.iht-cfg-row').find((r) => r.text().startsWith('SPIRE entries'))!.text()).toMatch(/SPIRE entries\s*—$/)
    const dot = w.find('.iht-iddot')
    expect([dot.classes().includes('iht-dot-unknown'), dot.classes().includes('iht-dot-warn'), dot.attributes('title')]).toEqual([true, false, 'SPIRE entry not checked'])
    w.unmount()
  })

  it('read: three different dots', async () => {
    const w = await page({ spire_read: true, agent_entries: 1, total_spire_entries: 2, orphan_entries: 0, missing_entries: 1 },
      [agent('a', true), agent('b', false), agent('c', null)])
    expect(w.findAll('.iht-iddot').map((d) => d.classes().find((c) => c.startsWith('iht-dot-')))).toEqual(['iht-dot-ok', 'iht-dot-warn', 'iht-dot-unknown'])
    expect(w.findAll('.iht-pill')[0].text()).toContain('NOMINAL')
    w.unmount()
  })
})
