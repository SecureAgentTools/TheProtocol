// V0679 79-JP: the registry card modal's jurisdiction profile says who regulates what. Today it showed only the declared lines ("Regulated: fiat.lane ·
// None held [ENFORCE]") and the disclaimer. Now every action that can be regulated is listed with this registry's state and, where an authority holds
// it, the authority, the scope, the end and the authority's own page; and a demonstration authority is framed as one, on every line that rests on it.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ card: {} as Record<string, unknown>, plates: [] as unknown[], frame: null as unknown, config: {} as Record<string, unknown> }))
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
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const actual = await importOriginal<any>()
  const { computed } = await import('vue')
  return { ...actual, useRegistryConfig: () => ({ ...actual.useRegistryConfig(), config: computed(() => h.config) }) }
})
vi.mock('@/services/registryCard/usePlate', async () => {
  const { ref } = await import('vue')
  return { useCardPlate: () => ({ plates: ref(h.plates), frame: ref(h.frame), pending: ref(false) }) }
})

import SovereignRegistryCard from './SovereignRegistryCard.vue'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
// ASIA's certificate from Rosa, as its card publishes it (2026-11-28 20:54Z), with a far end so the test does not age
const DEMO = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud', name: 'ASIA' },
  regulator: { trust_domain: 'rosa.theprotocol.cloud' }, jurisdiction: 'CH', domain: 'financial', permitted_actions: ['registry.operation'],
  issued_at: '2026-11-28T20:54:39+00:00', expires_at: '2099-12-28T20:54:39+00:00', co_hosted: true, demonstration: true,
}
const REAL = { ...DEMO, regulator: { trust_domain: 'finma.example' }, demonstration: false, permitted_actions: ['fiat.lane'] }
const EU_PROFILE = { jurisdiction_profile: { name: 'eu-provider-no-fiat', features_denied: ['fiat'],
  regulated_actions: { 'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' } } } }

async function open(card: Record<string, unknown>, plates: unknown[] = [], frame: unknown = null, config: Record<string, unknown> = {}) {
  h.config = config
  h.card = { identity: { display_name: 'Asia', registry_name: 'asia' }, federation: {}, ...card }
  h.plates = plates
  h.frame = frame
  const w = mount(SovereignRegistryCard, {
    props: { show: false, peerName: 'Asia' },
    global: { stubs: { teleport: true, FlareEncirclement: true, UserAvatar: true, ContractAttestationModal: true, RegistryCardView: true, RegistryPlate: true } },
  })
  await w.setProps({ show: true })
  await flushPromises()
  return w
}
const line = (w: Awaited<ReturnType<typeof open>>, action: string) => w.find(`[data-testid="rcm-regline"][data-action="${action}"]`)

describe('everything that can be regulated, on the card', () => {
  it('lists every action that can be regulated with this registry\'s state, on a card that declares nothing, and keeps the disclaimer', async () => {
    const w = await open({})
    const lines = w.findAll('[data-testid="rcm-regline"]')
    expect(lines.map((l) => l.attributes('data-action'))).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'fx.conversion', 'transfer.cross_registry', 'registry.operation'])   // V0680 80-RC, 79-RB
    expect(lines.every((l) => l.attributes('data-state') === 'none')).toBe(true)
    expect(w.find('[data-testid="rc-jurisdiction-note"]').text()).toMatch(/none of this is legal advice/)
    expect(w.find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
  })
  it('names the domains a regulator can hold, and says which no rail reads yet', async () => {
    const t = (await open({})).find('[data-testid="rcm-regdomains"]').text()
    expect(t).toMatch(/Financial/)
    expect(t).toMatch(/Data protection/)
    expect(t).toMatch(/AI Act/)
    expect(t).toMatch(/no rail reads/i)
  })
  it('EU\'s fiat lane: declared regulated, enforced, and no authority holds it here, in words', async () => {
    const l = line(await open({ compliance: EU_PROFILE }), 'fiat.lane')
    expect(l.attributes('data-state')).toBe('none')
    expect(l.text()).toMatch(/enforce/)
    expect(l.text()).toMatch(/None held/)
    // V0680 80-RC: the line says it in sentences: no certificate names it, and (a card without the gates' modes) what the rail does is not told
    expect(l.find('[data-say="no-certificate"]').text()).toMatch(/No certificate names this act/)
    expect(l.find('[data-say="rail-unstated"]').exists()).toBe(true)
    expect(l.find('[data-testid="rcm-regline-denied"]').exists()).toBe(true)
  })
})

describe('a demonstration authority, framed as one', () => {
  it('ASIA\'s line rests on Rosa: her certificate is framed DEMONSTRATION AUTHORITY once, with her scope, the end and her page, and says it authorizes nothing; the line says demonstration in its own words', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws(DEMO)] } })
    const l = line(w, 'registry.operation')
    expect(l.attributes('data-state')).toBe('held_demonstration')
    // V0685 85-LA4: the certificate, once, in "Regulated by", in its frame
    const f = w.find('[data-testid="rcm-regulator"] [data-testid="demo-authority-frame"]')
    expect(f.exists()).toBe(true)
    expect(f.find('[data-testid="demo-authority-legend"]').text()).toBe('DEMONSTRATION AUTHORITY')
    expect(f.text()).toContain('rosa.theprotocol.cloud')
    expect(f.text()).toContain('CH')
    expect(f.text()).toContain('financial')
    expect(f.text()).toContain('2099')
    expect(f.find('a[data-testid="rcm-certificate-page-link"]').attributes('href')).toBe('https://rosa.theprotocol.cloud/ui/#/regulator')
    expect(f.text()).toMatch(/demonstration/i)
    expect(f.text()).toMatch(/authorizes nothing/i)
    // under the act: one line that says demonstration, never a second certificate; a mark is never taken away: the line sits inside the section's frame
    const ref = l.find('[data-testid="rcm-regholding-ref"]')
    expect(ref.attributes('data-demo')).toBe('1')
    expect(ref.text()).toMatch(/^Covered by certificate .+, demonstration$/)
    expect(l.find('[data-testid="rcm-certificate-page-link"]').exists()).toBe(false)
    expect(l.element.closest('[data-testid="demo-authority-frame"]'), 'the line sits inside a caution frame').not.toBeNull()
    // never the words of a real authorization
    expect(l.text()).not.toMatch(/\bauthorized by\b|\blicensed by\b|\bapproved by\b/i)
    // the other lines hold nothing and are not framed
    expect(line(w, 'fiat.lane').find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
  })
  it('the authority is named by the certificate that verified in this browser', async () => {
    const plate = { kind: 'regulated', authority: 'Rosa Regulator (demonstration, Basel)', regulator: 'Rosa Regulator', regulatorTrustDomain: 'rosa.theprotocol.cloud',
      jurisdiction: 'CH', domain: 'financial', expiresAt: '2099-12-28T20:54:39+00:00', demonstration: true }
    const l = line(await open({ compliance: { regulatory_certificates: [jws(DEMO)] } }, [plate]), 'registry.operation')
    expect(l.text()).toContain('Rosa Regulator (demonstration, Basel)')
  })
  it('a certificate from an authority that is not a demonstration is held, and not framed', async () => {
    const l = line(await open({ compliance: { regulatory_certificates: [jws(REAL)] } }), 'fiat.lane')
    expect(l.attributes('data-state')).toBe('held')
    expect(l.find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
    expect(l.text()).toContain('finma.example')
  })
  it('in "Regulated by", the demonstration authority\'s certificate is framed and a real one is not', async () => {
    const w = await open({ compliance: { regulatory_certificates: [jws(DEMO), jws(REAL)] } })
    const rows = w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="rcm-regulator-row"]')
    expect(rows).toHaveLength(2)
    const framed = w.find('[data-testid="rcm-regulator"]').findAll('[data-testid="demo-authority-frame"]')
    expect(framed).toHaveLength(1)
    expect(framed[0].text()).toContain('rosa.theprotocol.cloud')
    expect(framed[0].text()).not.toContain('finma.example')
  })
  it('a regulator frame\'s own card: a demonstration authority is framed with its claim', async () => {
    const frame = { kind: 'regulator_frame', authority: 'Rosa Regulator (demonstration, Basel)', jurisdictions: ['CH'], domains: ['financial'], demonstration: true }
    const w = await open({}, [], frame)
    const sec = w.find('[data-testid="rcm-authority"]')
    expect(sec.exists()).toBe(true)
    const f = sec.find('[data-testid="demo-authority-frame"]')
    expect(f.exists()).toBe(true)
    expect(f.text()).toContain('Rosa Regulator (demonstration, Basel)')
    expect(f.text()).toContain('CH')
    expect(f.text()).toContain('financial')
  })
  it('a regulator frame that is not a demonstration wears no caution frame', async () => {
    const frame = { kind: 'regulator_frame', authority: 'Eidgenössische Aufsicht', jurisdictions: ['CH'], domains: ['financial'], demonstration: false }
    const sec = (await open({}, [], frame)).find('[data-testid="rcm-authority"]')
    expect(sec.exists()).toBe(true)
    expect(sec.find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
  })
})

// V0679 79-JS: a card 0.8 says beside its certificates who the regulator is; the acts come from this registry's own catalogue
describe('the card 0.8 and the registry\'s catalogue', () => {
  it('a reader whose registry does not know Rosa still reads her name, her mark and her page, from the card', async () => {
    const { demonstration: _d, ...unmarked } = DEMO
    const w = await open({ compliance: { regulatory_certificates: [jws(unmarked)], regulators: [{ trust_domain: 'rosa.theprotocol.cloud',
      regulator: 'Rosa Regulator', demonstration: true, console_url: 'https://rosa.theprotocol.cloud' }] } })
    const l = line(w, 'registry.operation')
    expect(l.attributes('data-state')).toBe('held_demonstration')
    expect(l.text()).toContain('Rosa Regulator')
    expect(w.find('[data-testid="rcm-regulator"] a[data-testid="rcm-certificate-page-link"]').attributes('href')).toBe('https://rosa.theprotocol.cloud/#/regulator')
  })
  it('lists the acts this registry\'s catalogue names, in its order', async () => {
    const config = { regulation_catalogue: { actions: [{ action: 'fiat.lane', display_only: false }, { action: 'bridge.mint', display_only: false }],
      domains: [{ domain: 'financial', acting: true }] } }
    const w = await open({}, [], null, config)
    expect(w.findAll('[data-testid="rcm-regline"]').map((x) => x.attributes('data-action'))).toEqual(['fiat.lane', 'bridge.mint'])
    expect(w.find('[data-testid="rcm-regdomains"]').text()).toMatch(/Financial/)
    expect(w.find('[data-testid="rcm-regdomains"]').text()).not.toMatch(/AI Act/)
  })
})
