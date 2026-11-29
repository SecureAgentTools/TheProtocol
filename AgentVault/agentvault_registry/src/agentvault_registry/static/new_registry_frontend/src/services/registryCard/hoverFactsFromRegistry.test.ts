// V0677 77-KH: the registry serves what the hover card and the plate need.
// 1. A topology row carries the registry's display name, unit and regulated-by from its own signed card, and the shared
//    hover card shows the three (it read "unknown" for each); a regulation verified here (a plate) still comes first.
// 2. The plate reads a regulator's licence and withdrawal list through this registry (GET /api/v1/public/frame-documents),
//    so a regulator host that sends no CORS header still gets its plate drawn.
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import V from '@/services/regulator/regulator.vectors.json'
import type { Jwk } from '@/services/regulator/certificate'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import RegistryHoverCard from '@/components/RegistryHoverCard.vue'
import { certificatePlate, LICENCE_PATH, WITHDRAWALS_PATH } from './plate'
import { viaRegistry } from './frameDocuments'
import { clearTopologyFacts, rememberTopologyFacts, topologyFacts } from './topologyFacts'
import { rememberPlates, plateKey } from './usePlate'

const stubs = { global: { stubs: { FlareEncirclement: true, UserAvatar: true } } }
const ROW = {
  name: 'asia-registry', trust_domain: 'asia.theprotocol.cloud', display_name: 'ASIA', unit: 'ACU',
  regulated_by: [{ regulator_trust_domain: 'sandbox-r.theprotocol.cloud', regulator: 'Sandbox Regulator', jurisdiction: 'DE', domain: 'financial',
    expires_at: '2027-02-20T00:00:00+00:00', demonstration: true, regulator_licence_passing: true, stated: true }],
}

afterEach(() => clearTopologyFacts())

describe('a hover row with the three facts (77-KH)', () => {
  it('the topology row names the registry, its unit and who regulates it, said as the card states it', () => {
    rememberTopologyFacts([ROW])
    const w = mount(RegistryHoverCard, { props: { registry: { name: 'asia-registry' } }, ...stubs })
    expect(w.find('.rhc-name').text()).toBe('ASIA')
    expect(w.find('[data-testid="rhc-unit"]').text()).toContain('ACU')
    const reg = w.find('[data-testid="rhc-regulated"]')
    expect(reg.text()).toContain('Sandbox Regulator · DE · financial')
    expect(reg.text()).toContain('DEMONSTRATION')
    expect(reg.text()).toContain('as its card states')
    expect(w.text()).not.toMatch(/official/i)
  })

  it('a plate verified in this browser comes first; a row with no facts says nothing of regulation', () => {
    rememberTopologyFacts([ROW, { name: 'plain', display_name: null, unit: null, regulated_by: null }])
    rememberPlates(plateKey({ name: 'asia-registry' }), [{ kind: 'regulated', authority: 'Verified Authority', regulator: 'R', regulatorTrustDomain: 'r',
      jurisdiction: 'DE', domain: 'financial', expiresAt: null, demonstration: false }], null)
    const w = mount(RegistryHoverCard, { props: { registry: { name: 'asia-registry' } }, ...stubs })
    expect(w.find('[data-testid="registry-plate"]').text()).toContain('Verified Authority')
    expect(w.find('[data-testid="rhc-regulated"]').exists()).toBe(false)
    const p = mount(RegistryHoverCard, { props: { registry: { name: 'plain' } }, ...stubs })
    expect(p.find('.rhc-name').text()).toBe('plain')
    expect(p.find('[data-testid="rhc-regulated"]').exists()).toBe(false)
    expect(topologyFacts({ name: 'nobody' })).toBeNull()
  })
})

// ------------------------------------------------------------------------------------------------ the plate without CORS
const KEY = V.jwk as Jwk
const ISSUER = (V.facts as any).regulator.trust_domain as string
const REGULATOR = 'https://regulator.example.test'
const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const LICENCE = {
  trust_domain: ISSUER, name: 'Sample Regulator', state: 'active', key: KEY,
  certificate: `${b64u({ alg: 'EdDSA', typ: 'tp-federation-licence+jws' })}.${b64u({ roles: { regulator: { authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'] } } })}.c2ln`,
}
const CHAIN: LicenceChain = { ok: true, reason: 'ok', steps: [], genesis: null, licenceHash: null, signedKey: null }
const FRAMES = [{ trust_domain: ISSUER, public_url: REGULATOR + '/' }]

/** the browser's view: the regulator's host refuses every cross-origin read (no CORS header); this registry answers its route */
function browser(calls: string[]) {
  return async (url: string) => {
    calls.push(url)
    if (url.startsWith(REGULATOR)) throw new TypeError('Failed to fetch')
    const u = new URL(url, 'https://console.example.test')
    if (u.pathname !== '/api/v1/public/frame-documents' || u.searchParams.get('trust_domain') !== ISSUER.toLowerCase()) return { status: 404, body: null }
    const doc = u.searchParams.get('doc')
    if (doc === 'licence') return { status: 200, body: { status: 200, body: LICENCE, error: null, source: REGULATOR + LICENCE_PATH } }
    if (doc === 'regulatory_certificates') return { status: 200, body: { status: 200, body: { list: V.empty_list }, error: null, source: REGULATOR + WITHDRAWALS_PATH } }
    return { status: 404, body: null }
  }
}

describe('a plate drawn for a regulator host that sends no CORS (77-KH)', () => {
  it('reads the regulator\'s documents through this registry and draws the plate', async () => {
    const calls: string[] = []
    const r = await certificatePlate(V.certificate, { frames: FRAMES, fetchJson: viaRegistry(FRAMES, { fetch: browser(calls), pageOrigin: 'https://console.example.test' }),
      licenceChain: async () => CHAIN, now: new Date('2026-12-01T12:00:00Z') })
    expect(r.verdict).toBe('in_force')
    expect(r.plate).toMatchObject({ kind: 'regulated', authority: 'Sample Authority' })
    expect(calls.every((c) => c.startsWith('/api/v1/public/frame-documents?'))).toBe(true)
  })

  it('the same documents read straight from the browser draw nothing (the control)', async () => {
    const calls: string[] = []
    const r = await certificatePlate(V.certificate, { frames: FRAMES, fetchJson: browser(calls), licenceChain: async () => CHAIN, now: new Date('2026-12-01T12:00:00Z') })
    expect(r.plate).toBeNull()
    expect(r.verdict).toBe('regulator_unreadable')
  })

  it('a document the registry could not read stays unread, this page\'s own origin and unknown hosts are fetched as before', async () => {
    const seen: string[] = []
    const f = viaRegistry(FRAMES, { pageOrigin: REGULATOR, fetch: async (u) => { seen.push(u); return { status: 200, body: { status: 404, body: null, error: 'the frame answered 404' } } } })
    await f(REGULATOR + LICENCE_PATH)
    await f('https://elsewhere.example/.well-known/federation-licence.json')
    expect(seen).toEqual([REGULATOR + LICENCE_PATH, 'https://elsewhere.example/.well-known/federation-licence.json'])
    const g = viaRegistry(FRAMES, { pageOrigin: 'https://console.example.test', fetch: async () => ({ status: 200, body: { status: 404, body: null, error: 'the frame answered 404' } }) })
    expect(await g(REGULATOR + WITHDRAWALS_PATH)).toEqual({ status: 404, body: null })
  })
})
