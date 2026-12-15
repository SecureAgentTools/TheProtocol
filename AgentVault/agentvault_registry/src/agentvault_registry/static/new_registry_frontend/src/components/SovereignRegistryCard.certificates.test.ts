// V0680 80-RC (order gwo_79b8ac4ff2b4ad9e987ce6c4): EU's card as the Commander read it on 2026-11-30 01:45Z (card 0.8, as published; the gates'
// modes come from EU's own /public/registry-config, read for its own card only, session-lead's ruling 02:04Z). Rosa's one certificate
// is shown once, with its id and the four acts it names (one id for all of them), and a Verify door that answers VALID, NOT VALID or
// CANNOT BE CHECKED HERE; the jurisdiction section wears the demonstration frame; every act's sentences come from the card; no "ipo" is shown.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown>, answer: null as unknown, calls: [] as string[], config: {} as Record<string, unknown> }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(async () => { throw Object.assign(new Error('404'), { response: { status: 404 } }) }) } }))
vi.mock('@/services/api/registryCardView', () => ({
  registryCardView: {
    fetchSource: vi.fn(async () => ({
      is_self: true, name: 'EU', base_url: 'https://eu.theprotocol.cloud', card_etag: 'e1', card_signature_verified: true, card_last_pulled_at: null,
      public_card_url: null, licence_state: null, licence_reason: null, licence_checked_at: null, card: h.card,
    })),
  },
}))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const actual = await importOriginal<any>()
  const { computed } = await import('vue')
  return { ...actual, useRegistryConfig: () => ({ ...actual.useRegistryConfig(), config: computed(() => h.config) }) }
})
vi.mock('@/services/registryCard/usePlate', async () => {
  const { ref } = await import('vue')
  return { useCardPlate: () => ({ plates: ref([]), frame: ref(null), pending: ref(false) }) }
})
vi.mock('@/services/registryCard/verify', () => ({
  directDeps: vi.fn(async () => ({ frames: [], fetchJson: vi.fn(), licenceChain: vi.fn() })),
  verifyCertificate: vi.fn(async (jws: string) => { h.calls.push(jws); return h.answer }),
}))

import SovereignRegistryCard from './SovereignRegistryCard.vue'
import { jwsHash } from '@/services/regulator/certificate'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
// EU's certificate from Rosa, as its card publishes it (signed before V0680, so it names exchange.ipo), with a far end so the test does not age
const ROSA_CERT = jws({
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'eu.theprotocol.cloud', name: 'EU' }, regulator: { trust_domain: 'rosa.theprotocol.cloud' },
  jurisdiction: 'EU', domain: 'financial', permitted_actions: ['exchange.listing', 'exchange.ipo', 'fiat.lane', 'registry.operation'],
  issued_at: '2026-11-29T09:19:18+00:00', expires_at: '2099-12-29T09:19:18+00:00', co_hosted: true, demonstration: true,
})
// EU's own configuration (live 2026-11-30: JURISDICTION_MODE=shadow, REGULATORY_CERTIFICATES_MODE=shadow), with the catalogue's alias
const EU_CONFIG = { jurisdiction_mode: 'shadow', regulatory_certificates_mode: 'shadow',
  regulation_catalogue: { actions: [{ action: 'exchange.listing', display_only: false }, { action: 'exchange.launch', display_only: false, aliases: ['exchange.ipo'] },
    { action: 'fiat.lane', display_only: false }, { action: 'registry.operation', display_only: true }], domains: [{ domain: 'financial', acting: true }] } }
const EU = {
  registry_card_version: '0.8', identity: { display_name: 'EU', registry_name: 'eu', environment: 'production' }, federation: {},
  posture: { environment: 'production' },
  compliance: {
    jurisdiction_profile: { name: 'eu-provider-no-fiat', features_denied: ['fiat'],
      regulated_actions: { 'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' } } },
    regulatory_certificates: [ROSA_CERT],
    regulators: [{ trust_domain: 'rosa.theprotocol.cloud', regulator: 'rosa', demonstration: true, console_url: 'https://rosa.theprotocol.cloud' }],
  },
}

async function open(card: Record<string, unknown> = EU, peerName: string | null = null) {
  h.card = card
  h.calls = []
  h.config = EU_CONFIG
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName },
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true, RegistryCardView: true, RegistryPlate: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
  return w
}

describe('a certificate, once, verifiable on the page (point 1)', () => {
  it('shows the certificate id the regulator\'s checker prints, and the four acts it names under that one id', async () => {
    const w = await open()
    const rows = w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="rcm-regulator-row"]')
    expect(rows).toHaveLength(1)
    const id = await jwsHash(ROSA_CERT)
    expect(rows[0].find('[data-testid="rcm-certificate-id"]').text()).toContain(id)
    expect(rows[0].attributes('data-certificate')).toBe(id)
    // each act in the one label map's words (80-MP, 77-RW), its id on hover: the certificate's exchange.ipo is the launch act
    const acts = rows[0].findAll('[data-testid="rcm-certificate-acts"] [data-act]')
    expect(acts.map((a) => a.attributes('data-act'))).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation'])
    expect(acts.map((a) => a.text())).toEqual(['AGORA listing', 'AGORA launch', 'the purchase lane', "the registry's own operation"])
    expect(rows[0].find('[data-testid="rcm-certificate-one-id"]').text()).toMatch(/one certificate id for all 4/)
  })
  // V0685 85-LA4: the certificate is drawn once (the test above); each act it covers carries one line that names it, not the certificate again
  it('each act it covers carries one line naming the same certificate id', async () => {
    const w = await open()
    const id = (await jwsHash(ROSA_CERT)).slice(0, 12)
    const refs = w.findAll('[data-testid="rcm-regholding-ref"]')
    expect(refs).toHaveLength(4)
    expect(refs.every((b) => b.text().includes(id) && /^Covered by certificate/.test(b.text()))).toBe(true)
    expect(w.findAll('[data-testid="rcm-regholding-certificate"]')).toHaveLength(0)
  })
  it.each([
    [{ answer: 'valid', verdict: 'in_force', hash: 'h', checks: [{ id: 'signature', ok: true }], origin: 'https://rosa.theprotocol.cloud' }, 'VALID', /In force/],
    [{ answer: 'not_valid', verdict: 'withdrawn', hash: 'h', checks: [{ id: 'withdrawn', ok: false }], origin: 'https://rosa.theprotocol.cloud' }, 'NOT VALID', /Withdrawn/],
    [{ answer: 'cannot_tell', verdict: 'regulator_unreadable', hash: 'h', checks: [], origin: 'https://rosa.theprotocol.cloud' }, 'CANNOT BE CHECKED HERE', /could not be read/],
  ])('the Verify door answers %#', async (answer, word, why) => {
    h.answer = answer
    const w = await open()
    await w.find('[data-testid="rcm-verify"]').trigger('click')
    await flushPromises()
    expect(h.calls).toEqual([ROSA_CERT])
    expect(w.find('[data-testid="rcm-verify-answer"]').text()).toBe(word)
    expect(w.find('[data-testid="rcm-verify-why"]').text()).toMatch(why)
    expect(w.find('[data-testid="rcm-verify-origin"]').text()).toContain('https://rosa.theprotocol.cloud')
  })
})

describe('the jurisdiction section, true per act (points 2 to 4)', () => {
  it('wears the demonstration frame when a demonstration authority certifies its acts', async () => {
    const sec = (await open()).find('[data-testid="rcm-jurisdiction"]')
    expect(sec.attributes('data-demo-frame')).toBe('1')
    // the section's own wrapper is the frame (not a frame of one act's box inside it), with its legend as its own child
    const frame = sec.find('[data-frame="jurisdiction"]')
    expect(frame.attributes('data-testid')).toBe('demo-authority-frame')
    const legend = frame.findAll('[data-testid="demo-authority-legend"]').find((l) => l.element.closest('[data-testid="demo-authority-frame"]') === frame.element)
    expect(legend?.text()).toBe('DEMONSTRATION AUTHORITY')
  })
  it('and not without one', async () => {
    const sec = (await open({ ...EU, compliance: { jurisdiction_profile: EU.compliance.jurisdiction_profile } })).find('[data-testid="rcm-jurisdiction"]')
    expect(sec.attributes('data-demo-frame')).toBe('0')
    expect(sec.find('[data-frame="jurisdiction"]').attributes('data-testid')).toBeUndefined()
  })
  it('EU\'s fiat lane: declared in enforce, Rosa\'s demonstration certificate names it, refused without cover, no cover from it, fiat denied but only logged', async () => {
    const l = (await open()).find('[data-testid="rcm-regline"][data-action="fiat.lane"]')
    const says = l.findAll('[data-say]').map((x) => x.attributes('data-say'))
    // the denial comes before the rail, so the line ends on what the rail does: refused (session-lead's review, 4069)
    expect(says).toEqual(['declared', 'certificate', 'denied', 'rail-enforce', 'cover-no-frame'])
    expect(l.find('[data-say="certificate"]').text()).toMatch(/demonstration authority/)
    expect(l.find('[data-say="denied"]').text()).toMatch(/the denial is only logged: it refuses nothing by itself/)
    expect(l.find('[data-say="rail-enforce"]').text()).toMatch(/refuses the act until an authorization covers it/)
    expect(l.text()).not.toMatch(/None held/)                    // a certificate names the authority
  })
  it('a peer\'s card: the reader\'s own configuration is not the peer\'s, so what the rail does is not told and nothing is guessed', async () => {
    const l = (await open(EU, 'EU')).find('[data-testid="rcm-regline"][data-action="fiat.lane"]')
    const says = l.findAll('[data-say]').map((x) => x.attributes('data-say'))
    expect(says).toEqual(['declared', 'certificate', 'denied', 'rail-unstated', 'cover-unstated'])
    expect(l.find('[data-say="denied"]').text()).toMatch(/does not state whether the denial is applied/)
  })
  it('the launch act is exchange.launch, read from a certificate that says exchange.ipo; no "ipo" is shown anywhere on the card', async () => {
    const w = await open()
    expect(w.find('[data-testid="rcm-regline"][data-action="exchange.launch"]').exists()).toBe(true)
    expect(w.find('[data-testid="rcm-regline"][data-action="exchange.ipo"]').exists()).toBe(false)
    expect(w.text()).not.toMatch(/\bipo\b/i)
  })
  it('the disclaimer keeps what protects, and says who verifies what', async () => {
    const note = (await open()).find('[data-testid="rc-jurisdiction-note"]').text()
    expect(note).toMatch(/TheProtocol approves, certifies and endorses nothing/)
    expect(note).toMatch(/A demonstration authority authorizes nothing/)
    expect(note).toMatch(/none of this is legal advice/)
    expect(note).toMatch(/its regulator signs it, and anyone can check that signature on this page/)
    expect(note).toMatch(/no one verifies them/)
    expect(note).not.toMatch(/verified by nobody/)
  })
})
