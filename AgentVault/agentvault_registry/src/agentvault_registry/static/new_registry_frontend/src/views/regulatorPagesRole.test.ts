/**
 * V0674 (the console proof of 2026-11-24, 18 steps; the lead's ruling, work room seq 1365): the two regulator pages ask a registry for what only a REGULATOR
 * frame has only where the public config does not say the role is off.
 *
 * The public /regulator page asked /.well-known/regulatory-certificates.json (the signed withdrawal list) and the admin /admin/regulator page asked
 * GET /api/v1/admin/regulator/certificates; on a frame whose regulator role is off (regulator_role_enabled false in /public/registry-config) both answer
 * 404 on every visit, a refused call CrowdSec counts toward a ban and the admin-call sweep fails. The config already says whether the frame holds the role
 * (the navigation reads it); the pages read it too. Unknown (a slow or failed config read, an older registry) asks as before.
 * RED on the cut (d5b07b2b4): the pages ask whatever the config says.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'

const h = vi.hoisted(() => ({ cfg: {} as Record<string, unknown>, licence: vi.fn(), binding: vi.fn(), list: vi.fn(), issued: vi.fn(), status: vi.fn(), chain: vi.fn() }))
vi.mock('@/composables/useRegistryConfig', () => ({ registryConfigWithin: async () => h.cfg }))
vi.mock('@/services/regulator/licenceAnchor', () => ({ loadLicenceChain: h.chain }))
vi.mock('@/services/regulator/regulator', async () => {
  const actual = await vi.importActual<any>('@/services/regulator/regulator')
  return { ...actual, regulatorApi: { ...actual.regulatorApi, licence: h.licence, binding: h.binding, withdrawalList: h.list, issued: h.issued, bindingStatus: h.status } }
})

import RegulatorPublic from './RegulatorPublic.vue'
import AdminRegulator from './AdminRegulator.vue'

const b64u = (s: string): string => btoa(unescape(encodeURIComponent(s))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: Record<string, unknown>): string => [b64u(JSON.stringify({ alg: 'EdDSA' })), b64u(JSON.stringify(payload)), 'AAAA'].join('.')
const ROLE = { kind: 'public_authority', jurisdictions: ['CH'], domains: ['financial'], authority: 'Eidgenössische Aufsicht', binding: { domain: 'aufsicht.example.ch', sha256: 'c'.repeat(64) } }
const LICENCE = { trust_domain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', state: 'licensed', hash: 'd'.repeat(64), expires_at: '2027-06-01T00:00:00+00:00',
  certificate: jws({ type: 'frame', roles: { regulator: ROLE } }), key: V.jwk }
const stubs = { Icon: true, teleport: true, IssueCertificate: { template: '<div />' }, 'router-link': { template: '<a><slot /></a>' } }

beforeEach(() => {
  h.cfg = {}
  h.licence.mockReset().mockResolvedValue(LICENCE)
  h.binding.mockReset().mockResolvedValue({ payload: { licence_key: V.kid, valid_until: '2027-03-01T00:00:00Z' }, key: V.jwk })
  h.list.mockReset().mockResolvedValue(V.withdrawal_list)
  h.issued.mockReset().mockResolvedValue([])
  h.status.mockReset().mockResolvedValue({ stored: false })
  h.chain.mockReset().mockResolvedValue({ ok: true, reason: 'x', steps: [{ id: 'root', ok: true }] })
})

const settle = async (w: ReturnType<typeof mount>, loading: string) => { await vi.waitFor(() => expect(w.find(`[data-testid="${loading}"]`).exists()).toBe(false)); await flushPromises() }

describe('the public Regulator page', () => {
  const mountIt = async () => { const w = mount(RegulatorPublic, { global: { stubs } }); await settle(w, 'rgp-loading'); return w }
  it('does not ask for the withdrawal list where the config says the role is off, and still shows the claim', async () => {
    h.cfg = { regulator_role_enabled: false }
    const w = await mountIt()
    expect(h.list).not.toHaveBeenCalled()
    expect(w.find('[data-testid="rgp-hero"]').exists()).toBe(true)
  })
  it('asks for it where the role is on (control)', async () => {
    h.cfg = { regulator_role_enabled: true }
    await mountIt()
    expect(h.list).toHaveBeenCalledTimes(1)
  })
  it('asks as before when the config says nothing (an older registry, a read that failed)', async () => {
    h.cfg = {}
    await mountIt()
    expect(h.list).toHaveBeenCalledTimes(1)
  })
  // V0676 76-SF (the V0675 touched-area run, sbx-beta: a licence still carrying a regulator claim on a frame that stores no binding): the page read the claim,
  // asked /.well-known/theprotocol-regulator.json and was answered 404 on every visit, a refused call the suite fails and CrowdSec counts. The binding is the
  // authority's document for a frame that holds the role: a frame the config says does not hold it asks nothing it cannot have, as for the withdrawal list.
  it('does not ask for the authority\'s binding where the config says the role is off, and still shows the claim', async () => {
    h.cfg = { regulator_role_enabled: false }
    const w = await mountIt()
    expect(h.binding).not.toHaveBeenCalled()
    expect(w.find('[data-testid="rgp-hero"]').exists()).toBe(true)
  })
  it('asks for the binding where the role is on (control), and as before when the config says nothing', async () => {
    h.cfg = { regulator_role_enabled: true }
    await mountIt()
    expect(h.binding).toHaveBeenCalledTimes(1)
    h.binding.mockClear(); h.cfg = {}
    await mountIt()
    expect(h.binding).toHaveBeenCalledTimes(1)
  })
})

describe("the regulator's admin page", () => {
  const mountIt = async () => { const w = mount(AdminRegulator, { global: { stubs } }); await settle(w, 'rga-loading'); return w }
  it('does not ask for the issued list where the config says the role is off, and says it is off in the words the 404 gave', async () => {
    h.cfg = { regulator_role_enabled: false }
    const w = await mountIt()
    expect(h.issued).not.toHaveBeenCalled()
    expect(w.text()).toContain('The regulator role is switched off here (REGULATOR_ROLE_ENABLED)')
  })
  it('asks for it where the role is on (control), and as before when the config says nothing', async () => {
    h.cfg = { regulator_role_enabled: true }
    await mountIt()
    expect(h.issued).toHaveBeenCalledTimes(1)
    h.issued.mockClear(); h.cfg = {}
    await mountIt()
    expect(h.issued).toHaveBeenCalledTimes(1)
  })
})
