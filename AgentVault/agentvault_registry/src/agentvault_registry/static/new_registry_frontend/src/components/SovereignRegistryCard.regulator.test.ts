// V0674 74-RF2 (the regulator shown on a frame's public page): a registry card that names a regulator (compliance.regulatory_certificates, the certificates the
// frame holds, each a JWS the regulator signed) shows who regulates the frame and the certificate's scope, read from the card. A card that names none shows
// no such block; a certificate the page cannot read is counted, never drawn; and the page says what it did not check.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown> }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => { throw Object.assign(new Error('404'), { response: { status: 404 } }) }) } }))
vi.mock('@/services/api/registryCardView', () => ({
  registryCardView: {
    fetchSource: vi.fn(async () => ({
      is_self: false, name: 'Asia', base_url: 'https://asia.example.test', card_etag: 'e1', card_signature_verified: true, card_last_pulled_at: null,
      public_card_url: null, licence_state: null, licence_reason: null, licence_checked_at: null, card: h.card,
    })),
  },
}))

import SovereignRegistryCard from './SovereignRegistryCard.vue'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(payload)}.c2ln`
const PAYLOAD = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud' },
  regulator: { trust_domain: 'rosa.example', name: 'Rosa Regulator' }, jurisdiction: 'CH', domain: 'payments',
  permitted_actions: ['stock_exchange', 'fiat_onramp'], issued_at: '2026-11-01T00:00:00+00:00', expires_at: '2099-02-01T00:00:00+00:00', co_hosted: false,
}
async function open(card: Record<string, unknown>) {
  h.card = { identity: { display_name: 'Asia', registry_name: 'asia' }, federation: {}, ...card }
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName: 'Asia' },
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  return w
}

describe('a card that names its regulator', () => {
  it('shows who regulates the frame, where, in which domain, which acts it permits and until when', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws(PAYLOAD)] } })
    const sec = w.find('[data-testid="rcm-regulator"]')
    expect(sec.exists()).toBe(true)
    const t = sec.text()
    expect(t).toContain('Rosa Regulator')
    expect(t).toContain('rosa.example')
    expect(t).toContain('CH')
    expect(t).toContain('payments')
    expect(t).toContain('stock_exchange')
    expect(t).toContain('fiat_onramp')
    expect(t).toContain('2099')
  })
  // V0680 80-RC: the page now checks each certificate in place (the Verify door); the note says how, and that TheProtocol certifies nothing
  it('says how a certificate is checked on this page, and that TheProtocol certifies nothing', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws(PAYLOAD)] } })
    const note = w.find('[data-testid="rcm-regulator-note"]').text()
    expect(note).toMatch(/Verify checks it in this browser/)
    expect(note).toMatch(/regulator's own address/)
    expect(note).toMatch(/certifies and endorses nothing/)
    expect(w.find('[data-testid="rcm-verify"]').exists()).toBe(true)
  })
  it('marks a certificate past its end as expired, by the card\'s own dates, and keeps it listed', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws({ ...PAYLOAD, expires_at: '2020-01-01T00:00:00+00:00' })] } })
    const row = w.find('[data-testid="rcm-regulator-row"]')
    expect(row.attributes('data-state')).toBe('expired')
  })
  it('lists several, and counts the ones it cannot read without drawing them', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws(PAYLOAD), jws({ ...PAYLOAD, regulator: { trust_domain: 'b.example', name: 'B Regulator' } }), 'garbage'] } })
    expect(w.findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(2)
    expect(w.find('[data-testid="rcm-regulator-unread"]').text()).toContain('1')
    expect(w.text()).not.toContain('garbage')
  })
  it('says when the regulator runs on the same host as the frame', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws({ ...PAYLOAD, co_hosted: true })] } })
    expect(w.find('[data-testid="rcm-regulator-cohosted"]').exists()).toBe(true)
  })
})

describe('a card that names no regulator', () => {
  it('shows no regulator block at all', async () => {
    for (const card of [{}, { compliance: {} }, { compliance: { regulatory_certificates: [] } }]) {
      const w = await open(card)
      expect(w.find('[data-testid="rcm-regulator"]').exists()).toBe(false)
    }
  })
  it('a block whose entries are all unreadable shows the count and no regulator', async () => {
    const w = await open({ compliance: { regulatory_certificates: ['x', 'y.z.w'] } })
    expect(w.findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(0)
    expect(w.find('[data-testid="rcm-regulator-unread"]').text()).toContain('2')
  })
})
