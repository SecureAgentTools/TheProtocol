// V0677 77-KP: the plate on the card and the hover card, drawn only from what verified in this browser (DESIGN_2026-11-25_REGISTRY_CARD.md, The plate).
import { describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import RegistryPlate from './RegistryPlate.vue'
import RegistryHoverCard from '@/components/RegistryHoverCard.vue'
import { cachedPlates, rememberPlates, useCardPlate } from '@/services/registryCard/usePlate'
import type { PlateDeps } from '@/services/registryCard/plate'
import V from '@/services/regulator/regulator.vectors.json'
import type { LicenceChain } from '@/services/regulator/licenceChain'

const PLATE = { kind: 'regulated' as const, authority: 'Sample Authority', regulator: 'R', regulatorTrustDomain: 'r.example', jurisdiction: 'CH', domain: 'payments', expiresAt: '2099-02-01T00:00:00+00:00', demonstration: false }
const FRAME = { kind: 'regulator_frame' as const, authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'], demonstration: true }

describe('RegistryPlate', () => {
  it('says Regulated by, the authority and the scope; DEMONSTRATION when a demonstration; never "official"', () => {
    // V0680 80-MP: one line per regulator, so the second plate names another one (two certificates from one regulator: RegistryPlate.lines.test.ts)
    const w = mount(RegistryPlate, { props: { plates: [PLATE, { ...PLATE, regulatorTrustDomain: 'other.example', authority: 'Other Authority', demonstration: true }], frame: FRAME } })
    expect(w.findAll('[data-testid="rpl-regulated"]')).toHaveLength(2)
    expect(w.text()).toContain('Regulated by')
    expect(w.text()).toContain('Sample Authority')
    expect(w.text()).toContain('CH · payments')
    expect(w.findAll('[data-testid="rpl-demo"]')).toHaveLength(2)
    expect(w.find('[data-testid="rpl-regulator-frame"]').text()).toContain('Regulator frame')
    expect(w.text().toLowerCase()).not.toContain('official')
  })
  it('draws nothing when nothing verified', () => {
    expect(mount(RegistryPlate, { props: { plates: [], frame: null } }).find('[data-testid="registry-plate"]').exists()).toBe(false)
  })
})

describe('the plate cache the hover card reads', () => {
  const ISSUER = (V.facts as any).regulator.trust_domain as string
  const ORIGIN = 'https://regulator.example.test'
  const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  const licence = { trust_domain: ISSUER, name: 'R', key: V.jwk, certificate: `${b64u({ alg: 'EdDSA' })}.${b64u({ roles: { regulator: { authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'] } } })}.c2ln` }
  const chain = (ok: boolean): LicenceChain => ({ ok, reason: '', steps: [], genesis: null, licenceHash: null, signedKey: null })
  const deps = (ok: boolean) => async (): Promise<PlateDeps> => ({
    frames: [{ trust_domain: ISSUER, public_url: ORIGIN }],
    fetchJson: async (url: string) => url.endsWith('federation-licence.json') ? { status: 200, body: licence } : { status: 200, body: { list: V.empty_list } },
    licenceChain: async () => chain(ok),
    now: new Date('2026-12-01T12:00:00Z'),
  })

  it('a card whose certificate verifies leaves its plate for the hover card, under its trust domain and its name', async () => {
    const card = ref<any>({ identity: { trust_domain: 'Cached.Example', registry_name: 'cached' }, compliance: { regulatory_certificates: [V.certificate] } })
    const p = useCardPlate(card, deps(true))
    await vi.waitFor(() => expect(p.pending.value).toBe(false))
    expect(p.plates.value).toHaveLength(1)
    expect(cachedPlates('cached.example')?.plates).toHaveLength(1)
    expect(cachedPlates('cached')?.plates).toHaveLength(1)
  })
  it('a card whose regulator does not verify leaves no plate', async () => {
    const card = ref<any>({ identity: { trust_domain: 'nothing.example' }, compliance: { regulatory_certificates: [V.certificate] } })
    const p = useCardPlate(card, deps(false))
    await flushPromises()
    await vi.waitFor(() => expect(p.pending.value).toBe(false))
    expect(p.plates.value).toEqual([])
    expect(cachedPlates('nothing.example')?.plates ?? []).toEqual([])
  })
  it('a remembered plate expires', () => {
    rememberPlates('old.example', [PLATE], null, 0)
    expect(cachedPlates('old.example', 11 * 60 * 1000)).toBeNull()
  })
})

describe('the hover card says what is measured', () => {
  it('no health row, not a literal 100% health, 0 agents or ACTIVE', () => {
    const w = mount(RegistryHoverCard, { props: { registry: { name: 'nomeasure' } }, global: { stubs: { FlareEncirclement: true, UserAvatar: true } } })
    // V0685 85-LA3: a health nobody measured is no row at all (it read "Health unknown" beside a green status on every registry)
    expect(w.find('[data-testid="rhc-health"]').exists()).toBe(false)
    // V0681 80-HV: a count the registry does not publish reads "not published" (the status stays a measurement: unknown)
    expect(w.find('[data-testid="rhc-agents"]').text()).toBe('not published')
    expect(w.find('[data-testid="rhc-status"]').text()).toBe('UNKNOWN · not probed')
    expect(w.text()).not.toMatch(/undefined|NaN|100%/)
  })
  it('draws the plate only from a verification already made', async () => {
    const stubs = { global: { stubs: { FlareEncirclement: true, UserAvatar: true } } }
    expect(mount(RegistryHoverCard, { props: { registry: { name: 'unseen' } }, ...stubs }).find('[data-testid="registry-plate"]').exists()).toBe(false)
    rememberPlates('seen', [PLATE], null)
    const w = mount(RegistryHoverCard, { props: { registry: { name: 'seen' } }, ...stubs })
    await nextTick()
    expect(w.find('[data-testid="registry-plate"]').text()).toContain('Sample Authority')
  })
})
