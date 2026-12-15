// V0685 85-LA4 (order gwo_09a6db5618fc164a2e9a7595; design 84-LP section 5.6, C56): a certificate is drawn ONCE in the registry card window, with its
// id, its scope, its end, its page and its Verify door; under each act it covers there is one line that names it ("Covered by certificate b8d1ab12cd34…"),
// never the certificate again. The same certificate text published twice is one certificate. A demonstration stays marked: the line says so in its own words
// and sits inside the section's caution frame. Red on d05c824a8 (main): the card drew the certificate's id, authority, scope, end and page under every act.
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

const REAL = jws({
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'eu.theprotocol.cloud', name: 'EU' }, regulator: { trust_domain: 'finma.example', regulator: 'FINMA (example)' },
  jurisdiction: 'CH', domain: 'financial', permitted_actions: ['fiat.lane', 'registry.operation'],
  issued_at: '2026-11-29T09:19:18+00:00', expires_at: '2099-12-29T09:19:18+00:00', co_hosted: false, demonstration: false,
})
const withCerts = (list: string[]) => ({ ...EU, compliance: { ...EU.compliance, regulatory_certificates: list } })
const PAGE = 'https://rosa.theprotocol.cloud/#/regulator'
const dts = (w: ReturnType<typeof mount>, label: string) => w.findAll('dt').filter((d) => d.text() === label)

describe('one certificate over four acts is drawn once, with four references', () => {
  it('one certificate row, four one-line references, no certificate box under any act', async () => {
    const w = await open()
    expect(w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(1)
    const refs = w.findAll('[data-testid="rcm-regholding-ref"]')
    expect(refs).toHaveLength(4)
    expect(refs.map((r) => r.element.closest('[data-testid="rcm-regline"]')?.getAttribute('data-action'))).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation'])
    expect(w.findAll('[data-holding] dl'), 'no act draws the certificate again').toHaveLength(0)
    expect(w.findAll('[data-testid="rcm-regholding-certificate"]')).toHaveLength(0)
  })

  it('the certificate\'s full id, its scope, its end and its page appear once, not once per act', async () => {
    const w = await open()
    const id = await jwsHash(ROSA_CERT)
    expect(w.text().split(id).length - 1, 'the full id').toBe(1)
    expect(dts(w, 'Scope')).toHaveLength(1)
    expect(dts(w, 'Valid')).toHaveLength(1)
    expect(dts(w, 'Until'), 'the per-act end row is gone').toHaveLength(0)
    expect(w.findAll(`a[href="${PAGE}"]`), 'its page').toHaveLength(1)
    expect(w.find('[data-testid="rcm-regulator"]').find(`a[href="${PAGE}"]`).exists()).toBe(true)
    // the unverified hint (no plate checked it here) is the certificate's too
    expect(w.findAll('[data-testid="rcm-certificate-unverified"]')).toHaveLength(1)
    expect(w.text().split('as the card states').length - 1).toBe(1)
  })

  it('a reference is one line: the first twelve characters of the id, and the word demonstration for a demonstration authority', async () => {
    const w = await open()
    const id = (await jwsHash(ROSA_CERT)).slice(0, 12)
    const refs = w.findAll('[data-testid="rcm-regholding-ref"]')
    expect(refs, 'a loop over no references proves nothing').toHaveLength(4)
    for (const r of refs) {
      expect(r.text()).toBe(`Covered by certificate ${id}…, demonstration`)
      expect(r.attributes('data-demo')).toBe('1')
      expect(r.attributes('data-certificate')).toBe(await jwsHash(ROSA_CERT))
      expect(r.element.children).toHaveLength(0)
    }
  })

  it('a certificate from an authority that is not a demonstration is covered without the word, and the section is not framed for it', async () => {
    const w = await open(withCerts([REAL]))
    const refs = w.findAll('[data-testid="rcm-regholding-ref"]')
    expect(refs).toHaveLength(2)
    const id = (await jwsHash(REAL)).slice(0, 12)
    expect(refs.map((r) => r.text())).toEqual([`Covered by certificate ${id}…`, `Covered by certificate ${id}…`])
    expect(refs.every((r) => r.attributes('data-demo') === '0')).toBe(true)
    expect(w.find('[data-testid="rcm-jurisdiction"]').attributes('data-demo-frame')).toBe('0')
  })
})

describe('a certificate is distinct by its text', () => {
  it('the same text published twice is one certificate: one row, still four references', async () => {
    const w = await open(withCerts([ROSA_CERT, ROSA_CERT]))
    expect(w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(1)
    expect(w.findAll('[data-testid="rcm-regholding-ref"]')).toHaveLength(4)
  })

  it('two different certificates are two rows; an act both name carries a reference to each', async () => {
    const w = await open(withCerts([ROSA_CERT, REAL]))
    expect(w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="rcm-regulator-row"]')).toHaveLength(2)
    const byAct = (a: string) => w.find(`[data-testid="rcm-regline"][data-action="${a}"]`).findAll('[data-testid="rcm-regholding-ref"]')
    expect(byAct('exchange.listing')).toHaveLength(1)
    expect(byAct('fiat.lane')).toHaveLength(2)
    expect(byAct('registry.operation')).toHaveLength(2)
    expect(w.findAll('[data-testid="rcm-regholding-ref"]')).toHaveLength(6)
  })
})

describe('a mark is never taken away', () => {
  it('every act that rests on a demonstration authority sits inside a caution frame', async () => {
    const w = await open(withCerts([ROSA_CERT, REAL]))
    const demo = w.findAll('[data-testid="rcm-regline"]').filter((l) => l.find('[data-testid="rcm-regholding-ref"][data-demo="1"]').exists())
    expect(demo.length).toBeGreaterThan(0)
    for (const l of demo) expect(l.element.closest('[data-testid="demo-authority-frame"]'), l.attributes('data-action')).not.toBeNull()
  })
})
