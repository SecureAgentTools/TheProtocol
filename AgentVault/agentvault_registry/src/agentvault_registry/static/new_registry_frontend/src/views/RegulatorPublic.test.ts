import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'

const h = vi.hoisted(() => ({ licence: vi.fn(), binding: vi.fn(), list: vi.fn(), chain: vi.fn() }))
vi.mock('@/services/regulator/licenceAnchor', () => ({ loadLicenceChain: h.chain }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => ({ regulator_role_enabled: true }) }))
vi.mock('@/services/regulator/regulator', async () => {
  const actual = await vi.importActual<any>('@/services/regulator/regulator')
  return { ...actual, regulatorApi: { ...actual.regulatorApi, licence: h.licence, binding: h.binding, withdrawalList: h.list } }
})

import type { LicenceChain } from '@/services/regulator/licenceChain'
import RegulatorPublic from './RegulatorPublic.vue'
const CHAIN = (ok: boolean | null, reason = 'signed by genesis-test.theprotocol.cloud, active on its list'): LicenceChain => ({ ok, reason, steps: [{ id: 'root', ok }], genesis: ok ? { trustDomain: 'genesis-test.theprotocol.cloud', certificateHash: 'e'.repeat(64) } : null, licenceHash: null, signedKey: null })

/**
 * V0674 74-RF1: the public Regulator page (no sign-in): the regulator's claim, its withdrawal list, and "verify a certificate". It reads the registry's three public documents,
 * verifies the list with the published key before it shows a row, and says plainly when the registry is no regulator or a read failed (never an empty regulator).
 */
const b64u = (s: string): string => btoa(unescape(encodeURIComponent(s))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: Record<string, unknown>): string => [b64u(JSON.stringify({ alg: 'EdDSA' })), b64u(JSON.stringify(payload)), 'AAAA'].join('.')
const ROLE = { kind: 'public_authority', jurisdictions: ['CH'], domains: ['financial', 'data_protection'], authority: 'Eidgenössische Aufsicht',
  binding: { domain: 'aufsicht.example.ch', sha256: 'c'.repeat(64) } }
const LICENCE = { trust_domain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', state: 'licensed', hash: 'd'.repeat(64), expires_at: '2027-06-01T00:00:00+00:00',
  certificate: jws({ type: 'frame', roles: { regulator: ROLE } }), key: V.jwk }
const BINDING = { payload: { kind: 'tp.regulator.binding.v1', trust_domain: 'sandbox-r.theprotocol.cloud', licence_key: V.kid, valid_until: '2027-03-01T00:00:00Z' }, key: V.jwk }

/** the page ends its reads in WebCrypto calls, which finish after the microtask queue: wait for it to leave its loading state */
const settled = async (w: ReturnType<typeof mount>) => { await vi.waitFor(() => expect(w.find('[data-testid="rgp-loading"]').exists()).toBe(false)); await flushPromises() }
const mountIt = async () => { const w = mount(RegulatorPublic, { global: { stubs: { Icon: true } } }); await settled(w); return w }
/** V0681 80-LC3: the clock inside the vector certificate's dates, set BEFORE the page mounts. Vue skips a handler for an event stamped
 *  no later than the moment the handler was attached, and test-utils stamps a triggered event with Date.now() + 1: with the clock faked
 *  after the mount, every click was ignored once the real time passed the faked one (2026-12-01T12:00Z), and the verdict never came. */
const atCertificateTime = () => { vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-01T12:00:00Z')) }

afterEach(() => { vi.useRealTimers() })   // a failed test never leaves the next one on a faked clock

beforeEach(() => {
  h.licence.mockReset().mockResolvedValue(LICENCE)
  h.binding.mockReset().mockResolvedValue(BINDING)
  h.list.mockReset().mockResolvedValue(V.withdrawal_list)
  h.chain.mockReset().mockResolvedValue(CHAIN(true))
})

describe('the public Regulator page', () => {
  it('shows the claim, the withdrawal list the page verified, and the check, with no sign-in', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid="rgp-hero"] h1').text()).toBe('Eidgenössische Aufsicht')
    expect(w.find('[data-testid="rg-jurisdictions"]').text()).toBe('CH')
    expect(w.find('[data-testid="rg-domains"]').text()).toMatch(/financial/)
    expect(w.find('[data-testid="rg-domains"]').text()).toMatch(/data protection · display only/)
    expect(w.find('[data-testid="rg-binding"]').text()).toContain('aufsicht.example.ch')
    expect(w.find('[data-testid="rg-binding-key"]').attributes('data-ok')).toBe('true')
    expect(w.find('[data-testid="rgp-withdrawn"] [data-testid="rg-list-ok"]').exists()).toBe(true)
    expect(w.findAll('[data-testid="rg-list-rows"] li')).toHaveLength(1)
    expect(w.find('[data-testid="rg-list-ok"]').text()).toMatch(/^1 certificate withdrawn\./)             // one is "1 certificate", never "1 certificates"
    expect(w.find('[data-testid="rgp-verify"] [data-testid="rg-paste"]').exists()).toBe(true)
    expect(w.find('[data-testid="rgp-files"]').text()).toContain('/.well-known/regulatory-certificates.json')
  })

  it('checks a certificate against the key the licence published, and the list it just verified', async () => {
    const w = await mountIt()
    await w.find('[data-testid="rg-paste"]').setValue(V.certificate_other)
    await w.find('[data-testid="rg-run"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-verdict"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('withdrawn')           // the list named it: the page read and verified the list before this
  })

  it('a registry that is no regulator says so: no empty regulator, no check', async () => {
    h.licence.mockResolvedValue({ ...LICENCE, certificate: jws({ type: 'frame', roles: {} }) })
    const w = await mountIt()
    expect(w.find('[data-testid="rgp-none"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-check"]').exists()).toBe(false)
    h.licence.mockResolvedValue(null)
    const w2 = await mountIt()
    expect(w2.find('[data-testid="rgp-none"]').exists()).toBe(true)
  })

  it('a failed read says so and can be tried again, and is not "no regulator"', async () => {
    h.licence.mockRejectedValueOnce(new Error('503'))
    const w = await mountIt()
    expect(w.find('[data-testid="rgp-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="rgp-none"]').exists()).toBe(false)
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await settled(w)
    expect(h.licence).toHaveBeenCalledTimes(2)
    expect(w.find('[data-testid="rgp-failed"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
  })

  it('a missing binding or an unreadable list is said where it belongs and does not hide the claim', async () => {
    h.binding.mockRejectedValue(new Error('x'))
    h.list.mockResolvedValue(null)
    const w = await mountIt()
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-binding-missing"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-list-unavailable"]').exists()).toBe(true)
  })

  it('a list that does not verify is not believed: it is shown as unverified with no rows', async () => {
    const [hd, p, s] = V.withdrawal_list.split('.')
    const forged = JSON.parse(atob(p.replace(/-/g, '+').replace(/_/g, '/')))
    forged.withdrawn = []
    h.list.mockResolvedValue([hd, b64u(JSON.stringify(forged)), s].join('.'))
    const w = await mountIt()
    expect(w.find('[data-testid="rg-list-invalid"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-list-rows"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-list-ok"]').exists()).toBe(false)
  })

  it('verifies the regulator\'s licence to the genesis for the licence it just read, and says so on the claim', async () => {
    const w = await mountIt()
    await vi.waitFor(() => expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('passed'))
    expect(h.chain).toHaveBeenCalledTimes(1)
    expect(h.chain.mock.calls[0][0]).toMatchObject({ trust_domain: 'sandbox-r.theprotocol.cloud' })
    expect(w.find('[data-testid="rg-chain"]').text()).toContain('genesis-test.theprotocol.cloud')
  })

  it('a certificate is "in force" only with that licence verified: the same paste is in force, then not in force when the licence fails', async () => {
    const pasteGood = async (w: ReturnType<typeof mount>) => {
      await w.find('[data-testid="rg-paste"]').setValue(V.certificate)
      await w.find('[data-testid="rg-run"]').trigger('click')
      await vi.waitFor(() => { expect(w.find('[data-testid="rg-run"]').attributes('disabled')).toBeUndefined(); expect(w.find('[data-testid="rg-verdict"]').exists()).toBe(true) })
    }
    atCertificateTime()
    const ok = await mountIt()
    await vi.waitFor(() => expect(ok.find('[data-testid="rg-chain"]').exists()).toBe(true))
    await pasteGood(ok)
    await ok.find('[data-testid="rg-run"]').trigger('click')
    await vi.waitFor(() => expect(ok.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('in_force'))
    h.chain.mockResolvedValue(CHAIN(false, 'the genesis signature on the licence does not verify'))
    const bad = await mountIt()
    await vi.waitFor(() => expect(bad.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('failed'))
    await pasteGood(bad)
    expect(bad.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('licence_failed')
  })

  it('a licence that could not be checked says so on the claim and keeps a certificate from being "in force"', async () => {
    h.chain.mockResolvedValue(CHAIN(null, 'https://api.genesis-test.theprotocol.cloud could not be reached'))
    atCertificateTime()
    const w = await mountIt()
    await vi.waitFor(() => expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('unchecked'))
    expect(w.find('[data-testid="rg-chain"]').text()).toContain('could not be reached')
    await w.find('[data-testid="rg-paste"]').setValue(V.certificate)
    await w.find('[data-testid="rg-run"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-verdict"]').attributes('data-verdict')).toBe('genuine_unchecked'))
  })

  it('shows the page before the genesis answers: the claim, the list and the check are there while the licence is still being verified', async () => {
    let release: (c: LicenceChain) => void = () => {}
    h.chain.mockImplementation(() => new Promise<LicenceChain>((res) => { release = res }))
    const w = await mountIt()
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-paste"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('pending')
    release(CHAIN(true))
    await vi.waitFor(() => expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('passed'))
  })

  it('a check that fails to run at all is "not checked", never a pass and never a blank page', async () => {
    h.chain.mockRejectedValue(new Error('boom'))
    const w = await mountIt()
    await vi.waitFor(() => expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('unchecked'))
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
  })
})

// V0679 79-JP: a demonstration authority's own page is framed as one, always: the caution frame with DEMONSTRATION AUTHORITY on it holds its name and
// its claim, so the page cannot be read as a real regulator's. A real regulator's page wears no such frame.
describe('a demonstration authority\'s own page', () => {
  it('frames the authority and its claim DEMONSTRATION AUTHORITY, and says it authorizes nothing', async () => {
    h.licence.mockResolvedValue({ ...LICENCE, certificate: jws({ type: 'frame', roles: { regulator: { ...ROLE, demonstration: true } } }) })
    const w = await mountIt()
    const f = w.find('[data-testid="demo-authority-frame"]')
    expect(f.exists()).toBe(true)
    expect(f.find('[data-testid="demo-authority-legend"]').text()).toBe('DEMONSTRATION AUTHORITY')
    expect(f.find('[data-testid="rgp-hero"] h1').text()).toBe('Eidgenössische Aufsicht')
    expect(f.find('[data-testid="rg-claim"]').exists()).toBe(true)
    expect(f.find('[data-testid="demo-authority-note"]').text()).toMatch(/authorizes nothing/i)
  })
  it('a real regulator\'s page wears no caution frame', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
  })
})
