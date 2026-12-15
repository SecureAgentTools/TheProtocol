// V0685 85-LA4 follow-up (design 84-LP section 5.6): "the identity block and our view move above the fold". In the registry card window the identity
// section comes first, then this registry's view of the card (its licence verdict), and only then the regulation sections with their certificates;
// the rest of the card (operator, money, federation, ... the other fields, the raw box) follows them. Each part is drawn once.
// Red on f46a6c999 (the first LA4 tip): the certificates led, and the identity section and Our view fell below them (design C56).
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown>, licence: 'valid' as string | null }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => { throw Object.assign(new Error('404'), { response: { status: 404 } }) }) } }))
vi.mock('@/services/api/registryCardView', () => ({
  registryCardView: {
    fetchSource: vi.fn(async () => ({
      is_self: false, name: 'Asia', base_url: 'https://asia.example.test', card_etag: 'e1', card_signature_verified: true, card_last_pulled_at: null,
      public_card_url: null, licence_state: h.licence, licence_reason: null, licence_checked_at: null, card: h.card,
    })),
  },
}))
vi.mock('@/services/registryCard/usePlate', async () => {
  const { ref } = await import('vue')
  return { useCardPlate: () => ({ plates: ref([]), frame: ref(null), pending: ref(false) }) }
})

import SovereignRegistryCard from './SovereignRegistryCard.vue'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
const cert = (name: string) => jws({
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud', name: 'ASIA' }, regulator: { trust_domain: 'rosa.theprotocol.cloud', regulator: name },
  jurisdiction: 'CH', domain: 'financial', permitted_actions: ['registry.operation'],
  issued_at: '2026-11-28T20:54:39+00:00', expires_at: '2099-12-28T20:54:39+00:00', co_hosted: true, demonstration: true,
})
const CARD = {
  registry_card_version: '0.8', identity: { display_name: 'Asia', registry_name: 'asia' }, federation: { base_url: 'https://asia.example.test' },
  operator: { name: 'The Asia operator' }, compliance: { regulatory_certificates: [cert('Rosa'), cert('Nila')] },
}

async function open() {
  h.card = CARD
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName: 'Asia' },
    // the card view is the real one: this test is about where its parts sit
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true, RegistryPlate: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
  return w
}

/** the position of the first element with this test id, in document order, among all the elements that carry one */
function at(w: ReturnType<typeof mount>, id: string): number {
  const hit = w.findAll('[data-testid]').findIndex((e) => e.attributes('data-testid') === id)
  expect(hit, `${id} is on the page`).toBeGreaterThanOrEqual(0)
  return hit
}

describe('the registry card window: identity and our view above the certificates', () => {
  it('the identity section comes first, then Our view, then the first certificate', async () => {
    const w = await open()
    expect(at(w, 'rcv-section-identity')).toBeLessThan(at(w, 'rcm-our-view'))
    expect(at(w, 'rcm-our-view')).toBeLessThan(at(w, 'rcm-regulator'))
    expect(at(w, 'rcm-our-view')).toBeLessThan(at(w, 'rcm-regulator-row'))
    w.unmount()
  })

  it('without an Our view strip the identity section still comes before the first certificate', async () => {
    h.licence = null
    const w = await open()
    expect(w.find('[data-testid="rcm-our-view"]').exists(), 'no licence verdict, no strip').toBe(false)
    expect(at(w, 'rcv-section-identity')).toBeLessThan(at(w, 'rcm-regulator-row'))
    w.unmount()
    h.licence = 'valid'
  })

  it('each part is drawn once: the identity section and its signature row once, the rest of the card after the regulation sections', async () => {
    const w = await open()
    expect(w.findAll('[data-testid="rcv-section-identity"]')).toHaveLength(1)
    expect(w.findAll('[data-testid="rcv-signature"]')).toHaveLength(1)
    expect(w.findAll('[data-testid="rcv-raw"]'), 'one raw box for the whole card').toHaveLength(1)
    expect(at(w, 'rcm-jurisdiction')).toBeLessThan(at(w, 'rcv-section-operator'))
    expect(at(w, 'rcm-regulator-row')).toBeLessThan(at(w, 'rcv-section-operator'))
    // the two certificates are still two rows: moving the blocks did not merge or hide any
    expect(w.findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(2)
    w.unmount()
  })

  it('the identity block is the card\'s own identity: its name and its signature state', async () => {
    const w = await open()
    const block = w.find('[data-testid="rcm-identity"]')
    expect(block.exists(), 'the identity part carries its own test id, not the whole view\'s').toBe(true)
    expect(block.find('[data-testid="rcv-section-identity"]').text()).toContain('Asia')
    expect(block.find('[data-testid="rcv-signature"]').attributes('data-state')).toBe('verified')
    expect(block.find('[data-testid="rcv-section-operator"]').exists(), 'the operator section is not part of it').toBe(false)
    w.unmount()
  })
})
