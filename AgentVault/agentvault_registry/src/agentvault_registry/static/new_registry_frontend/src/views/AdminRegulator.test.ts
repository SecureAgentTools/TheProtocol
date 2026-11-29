import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'

const h = vi.hoisted(() => ({ licence: vi.fn(), binding: vi.fn(), issued: vi.fn(), deliver: vi.fn(), withdraw: vi.fn(), status: vi.fn(), chain: vi.fn() }))
vi.mock('@/services/regulator/licenceAnchor', () => ({ loadLicenceChain: h.chain }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => ({ regulator_role_enabled: true }) }))
vi.mock('@/services/regulator/regulator', async () => {
  const actual = await vi.importActual<any>('@/services/regulator/regulator')
  return { ...actual, regulatorApi: { ...actual.regulatorApi, licence: h.licence, binding: h.binding, issued: h.issued, deliver: h.deliver, withdraw: h.withdraw, bindingStatus: h.status } }
})

import { RegulatorError, type IssuedCertificate } from '@/services/regulator/regulator'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import AdminRegulator from './AdminRegulator.vue'
const CHAIN = (ok: boolean | null, reason = 'signed by genesis-test.theprotocol.cloud, active on its list'): LicenceChain => ({ ok, reason, steps: [{ id: 'root', ok }], genesis: ok ? { trustDomain: 'genesis-test.theprotocol.cloud', certificateHash: 'e'.repeat(64) } : null, licenceHash: null, signedKey: null })

/**
 * V0674 74-RF1: the regulator frame's own page. The claim from its signed licence; the certificates it issued (deliver again, withdraw behind a confirmation); issuing through the two-person
 * approval (its own component, tested on its own, mounted here without a flow). A registry that is no regulator says so and draws nothing of one; a failed read says so and tries again.
 */
const b64u = (s: string): string => btoa(unescape(encodeURIComponent(s))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: Record<string, unknown>): string => [b64u(JSON.stringify({ alg: 'EdDSA' })), b64u(JSON.stringify(payload)), 'AAAA'].join('.')
const ROLE = { kind: 'public_authority', jurisdictions: ['CH'], domains: ['financial'], authority: 'Eidgenössische Aufsicht', binding: { domain: 'aufsicht.example.ch', sha256: 'c'.repeat(64) } }
const LICENCE = { trust_domain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', state: 'licensed', hash: 'd'.repeat(64), expires_at: '2027-06-01T00:00:00+00:00',
  certificate: jws({ type: 'frame', roles: { regulator: ROLE } }), key: V.jwk }
const row = (over: Partial<IssuedCertificate> = {}): IssuedCertificate => ({ hash: V.certificate_hash, subject_trust_domain: 'sandbox-alpha.theprotocol.cloud', subject_name: 'Sandbox Alpha',
  certificate: V.certificate, issued_at: '2026-11-20T09:00:00+00:00', expires_at: '2099-02-20T09:00:00+00:00', delivered_at: '2026-11-20T09:01:00+00:00', delivery_error: null,
  withdrawn_at: null, withdrawn_reason: null, ...over })

const stubs = { Icon: true, teleport: true, IssueCertificate: { template: '<div data-testid="issue-stub" />' }, 'router-link': { template: '<a><slot /></a>' } }
const settled = async (w: ReturnType<typeof mount>) => { await vi.waitFor(() => expect(w.find('[data-testid="rga-loading"]').exists()).toBe(false)); await flushPromises() }
const mountIt = async () => { const w = mount(AdminRegulator, { global: { stubs } }); await settled(w); return w }

beforeEach(() => {
  h.licence.mockReset().mockResolvedValue(LICENCE)
  h.binding.mockReset().mockResolvedValue({ payload: { licence_key: V.kid, valid_until: '2027-03-01T00:00:00Z' }, key: V.jwk })
  h.issued.mockReset().mockResolvedValue([row()])
  h.status.mockReset().mockResolvedValue({ stored: true, verifies: true })
  h.deliver.mockReset()
  h.chain.mockReset().mockResolvedValue(CHAIN(true))
  h.withdraw.mockReset()
})

describe('the regulator\'s admin page', () => {
  it('shows the claim, the issue flow and the certificates it issued', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid="rg-authority"]').text()).toBe('Eidgenössische Aufsicht')
    expect(w.find('[data-testid="rg-binding-verifies"]').attributes('data-ok')).toBe('true')
    expect(w.find('[data-testid="rga-issue"] [data-testid="issue-stub"]').exists()).toBe(true)
    expect(w.find('[data-testid="rga-count"]').text()).toBe('1')
    expect(w.findAll('li.rgi-row')).toHaveLength(1)
    expect(w.find('[data-testid="rga-public-link"]').exists()).toBe(true)
  })

  it('says on the claim whether the regulator\'s own licence verifies to the network\'s genesis, once the check has run, without holding the page up for it', async () => {
    let release: (c: LicenceChain) => void = () => {}
    h.chain.mockImplementation(() => new Promise<LicenceChain>((res) => { release = res }))
    const w = await mountIt()
    expect(w.find('[data-testid="rga-issued"]').exists()).toBe(true)                                   // the page is there while the genesis is still being asked
    expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('pending')
    release(CHAIN(false, 'the genesis signature on the licence does not verify'))
    await vi.waitFor(() => expect(w.find('[data-testid="rg-chain"]').attributes('data-state')).toBe('failed'))
    expect(w.find('[data-testid="rg-chain"]').text()).toContain('the genesis signature on the licence does not verify')
    expect(h.chain.mock.calls[0][0]).toMatchObject({ trust_domain: 'sandbox-r.theprotocol.cloud' })
  })

  it('a registry that is no regulator says so: the role off, no role in its licence, or no claim in it', async () => {
    h.issued.mockRejectedValue(new RegulatorError(404, 'not_found', 'Not Found'))
    const off = await mountIt()
    expect(off.find('[data-testid="rga-none"]').text()).toMatch(/switched off/)
    expect(off.find('[data-testid="rg-claim"]').exists()).toBe(false)
    h.issued.mockRejectedValue(new RegulatorError(409, 'no_role', 'no role'))
    const noRole = await mountIt()
    expect(noRole.find('[data-testid="rga-none"]').text()).toMatch(/carries no regulator role/)
    h.issued.mockResolvedValue([])
    h.licence.mockResolvedValue({ ...LICENCE, certificate: jws({ type: 'frame', roles: {} }) })
    const noClaim = await mountIt()
    expect(noClaim.find('[data-testid="rga-none"]').text()).toMatch(/no regulator claim/)
  })

  it('a failed read says so and can be tried again; it is not "no regulator"', async () => {
    h.issued.mockRejectedValueOnce(new RegulatorError(500, '', 'boom'))
    const w = await mountIt()
    expect(w.find('[data-testid="rga-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="rga-none"]').exists()).toBe(false)
    await w.find('[data-testid="read-failed-retry"]').trigger('click')
    await settled(w)
    expect(w.find('[data-testid="rg-claim"]').exists()).toBe(true)
  })

  it('a missing binding is said where it belongs and does not hide the page', async () => {
    h.binding.mockResolvedValue(null)
    h.status.mockResolvedValue({ stored: false })
    const w = await mountIt()
    expect(w.find('[data-testid="rg-binding-missing"]').exists()).toBe(true)
    expect(w.find('[data-testid="rga-issued"]').exists()).toBe(true)
  })

  it('delivering again reports what happened, and reads the list again', async () => {
    h.issued.mockResolvedValueOnce([row({ delivered_at: null, delivery_error: '502 unreachable' })]).mockResolvedValue([row()])
    h.deliver.mockResolvedValue(row())
    const w = await mountIt()
    await w.find('[data-testid="rg-deliver"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rga-banner"]').exists()).toBe(true))
    expect(h.deliver).toHaveBeenCalledWith(V.certificate_hash)
    expect(w.find('[data-testid="rga-banner"]').attributes('data-ok')).toBe('true')
    expect(w.find('[data-testid="rga-banner"]').text()).toMatch(/Delivered/)
    expect(h.issued).toHaveBeenCalledTimes(2)
  })

  it('a delivery that did not land says why', async () => {
    h.deliver.mockResolvedValue(row({ delivered_at: null, delivery_error: '502 unreachable: connection refused' }))
    const w = await mountIt()
    await w.find('[data-testid="rg-deliver"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rga-banner"]').exists()).toBe(true))
    expect(w.find('[data-testid="rga-banner"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rga-banner"]').text()).toContain('connection refused')
  })

  it('a reason longer than the registry takes (240 characters) is refused on the page, in its own words, before anything is sent', async () => {
    const w = await mountIt()
    await w.find('[data-testid="rg-withdraw"]').trigger('click')
    await w.find('textarea').setValue('x'.repeat(241))
    await w.find('.ca-btn:not(.ca-btn--ghost)').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rga-banner"]').exists()).toBe(true))
    expect(h.withdraw).not.toHaveBeenCalled()
    expect(w.find('[data-testid="rga-banner"]').attributes('data-ok')).toBe('false')
    expect(w.find('[data-testid="rga-banner"]').text()).toMatch(/240/)
  })

  it('withdrawing sends the stated reason only after the confirmation, and says the registry\'s own sentence when it refuses', async () => {
    h.withdraw.mockResolvedValue(row({ withdrawn_at: '2026-12-01T10:00:00+00:00' }))
    const w = await mountIt()
    await w.find('[data-testid="rg-withdraw"]').trigger('click')
    expect(h.withdraw).not.toHaveBeenCalled()
    await w.find('textarea').setValue('the frame was suspended by the authority')
    await w.find('.ca-btn:not(.ca-btn--ghost)').trigger('click')
    await vi.waitFor(() => expect(h.withdraw).toHaveBeenCalledWith(V.certificate_hash, 'the frame was suspended by the authority'))
    await vi.waitFor(() => expect(w.find('[data-testid="rga-banner"]').exists()).toBe(true))
    expect(w.find('[data-testid="rga-banner"]').attributes('data-ok')).toBe('true')
    h.withdraw.mockRejectedValue(new RegulatorError(409, 'already_withdrawn', 'this certificate was withdrawn already'))
    await w.find('[data-testid="rg-withdraw"]').trigger('click')
    await w.find('textarea').setValue('a second withdrawal of the same one')
    await w.find('.ca-btn:not(.ca-btn--ghost)').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rga-banner"]').text()).toContain('this certificate was withdrawn already'))
    expect(w.find('[data-testid="rga-banner"]').attributes('data-ok')).toBe('false')
  })
})

// V0679 79-JP: the officials of a demonstration authority see their own claim framed DEMONSTRATION AUTHORITY too: the frame is always on a
// demonstration authority, on every page that shows it. A real authority's admin page wears no such frame.
describe('a demonstration authority\'s admin page', () => {
  it('frames the claim DEMONSTRATION AUTHORITY and says it authorizes nothing', async () => {
    h.licence.mockResolvedValue({ ...LICENCE, certificate: jws({ type: 'frame', roles: { regulator: { ...ROLE, demonstration: true } } }) })
    const w = await mountIt()
    const f = w.find('[data-testid="demo-authority-frame"]')
    expect(f.exists()).toBe(true)
    expect(f.find('[data-testid="demo-authority-legend"]').text()).toBe('DEMONSTRATION AUTHORITY')
    expect(f.find('[data-testid="rg-authority"]').text()).toBe('Eidgenössische Aufsicht')
    expect(f.find('[data-testid="demo-authority-note"]').text()).toMatch(/authorizes nothing/i)
  })
  it('a real authority\'s admin page wears no caution frame', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid="demo-authority-frame"]').exists()).toBe(false)
  })
})
