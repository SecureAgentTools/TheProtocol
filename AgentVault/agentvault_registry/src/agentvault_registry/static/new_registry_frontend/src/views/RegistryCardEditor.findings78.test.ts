/**
 * V0678 78-KC: the registry card page's three findings from V0677's proofs (77-KC's work).
 * 1. The legacy licence reads under its own label, apart from the network licence (V0482's roll check reads the label).
 * 2. No ARIA attribute on an element whose role forbids it (axe's aria-prohibited-attr, 87 nodes on the admin page: the
 *    field rows' origin marker, an empty span with an aria-label and no role).
 * 3. The signing key shows in one section of the page (lifecycle 133 admin_registry_card_every_section counts one).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import axe from 'axe-core'
import RegistryCardView from '@/components/registry/RegistryCardView.vue'
import card06 from '@/services/registryCard/__fixtures__/card_v06.json'

const KID = 'spiffe://eu.example/registry/EU#7'

vi.mock('@/services/api/registryCardAdmin', () => ({
  FLARE_ENCIRCLEMENT_VARIANTS: [], FLARE_ENCIRCLEMENT_OVERLAYS: [], FLARE_CORNER_VARIANTS: [],
  registryCardAdminApi: {
    get: async () => ({
      identity: { display_name: 'EU', registry_name: 'eu', tier: 'frame', spiffe_id: 'spiffe://eu.example/registry/EU', trust_domain: 'eu.example', public_url: 'https://eu.example', founded_at: '2026-09-07' },
      description: 'A frame.', tags: [],
      operator: { bio: '', company: '', url: '', developer_id: 1, display_name: 'op' },
      visual: { orb_color: '#00d2d2', orb_glow_color: '#00ffff', orb_pulse_speed_hz: 1.4, orb_size_px: 16, halo_enabled: true, halo_thickness: 1.4, theme: 'neural', icon_url: null },
      economic: { supply_invariant_status: 'OK', supply_invariant_delta: 0 },
      fees: { intra_registry: { base_rate_percent: 0.5 }, cross_registry: { base_rate_percent: 0.5, fee_recipient: 'receiver' }, hosting: { enabled: false, rate_percent_of_agent_service_fee: 0 } },
      signature: { alg: 'EdDSA', kid: 'spiffe://eu.example/registry/EU#7', jwks_url: '/.well-known/registry-jwks.json', signed_canonical: ['registry_card_version', 'identity.spiffe_id'], signed_at: '2026-11-27T20:00:00Z', expires_at: '2026-11-27T21:00:00Z', value: 'sig' },
      policy: {}, federation: { license_status: 'active' }, links: {}, commitments: {}, lifecycle: { card_etag: 'abc' },
    }),
  },
}))

import RegistryCardEditor from './RegistryCardEditor.vue'

let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); w = null; vi.unstubAllGlobals() })
beforeEach(() => { vi.spyOn(console, 'error').mockImplementation(() => {}); vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) })) })

describe('the registry card page (78-KC)', () => {
  it('names the legacy licence apart from the network licence', () => {
    const card = { ...card06, federation: { ...(card06 as any).federation, license_status: 'active' } }
    w = mount(RegistryCardView, { props: { card } })
    const row = w.find('[data-testid="rcv-field"][data-path="federation.license_status"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('Legacy licence')
  })

  it('puts no ARIA attribute on an element whose role forbids it (axe: aria-prohibited-attr)', async () => {
    w = mount(RegistryCardView, { props: { card: card06 }, attachTo: document.body })
    const res = await axe.run(w.element as Element, { runOnly: { type: 'rule', values: ['aria-prohibited-attr'] } })
    expect(res.violations.flatMap(v => v.nodes.map(n => n.target.join(' ')))).toEqual([])
    const markers = w.findAll('.rcv-origin')
    expect(markers.length).toBeGreaterThan(0)
    expect(markers.every(m => m.attributes('role') === 'img' && !!m.attributes('aria-label'))).toBe(true)   // the origin still has a name
  })

  it('shows the signing key in one section of the editor, and still offers to rotate it', async () => {
    w = mount(RegistryCardEditor, { global: { stubs: { Icon: true, FlareEncirclement: true } } })
    for (let i = 0; i < 4; i++) await flushPromises()
    const withKid = w.findAll('.rc-section').filter(s => s.text().includes(KID))
    expect(withKid.length).toBe(1)
    expect(w.find('.rc-btn-rotate').exists()).toBe(true)
  })
})
