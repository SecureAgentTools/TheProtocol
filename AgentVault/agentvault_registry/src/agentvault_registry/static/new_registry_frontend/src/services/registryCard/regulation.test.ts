// V0679 79-JP: everything that can be regulated, each with this registry's state, read from its card. The jurisdiction profile showed only the
// declared lines ("fiat.lane · None held [ENFORCE]") and never who held what; a demonstration authority's certificate read like any other.
import { describe, expect, it } from 'vitest'
import { decodeCertificate } from '@/services/regulatory'
import type { RegulatedPlate } from './plate'
import { REGULATED_ACTIONS, REGULATOR_DOMAINS, cardRegulators, regulationLines, regulatorDomains, regulatorPage } from './regulation'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
const NOW = Date.parse('2026-11-28T21:00:00Z')
const CERT = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud', name: 'ASIA' },
  regulator: { trust_domain: 'rosa.theprotocol.cloud' }, jurisdiction: 'CH', domain: 'financial', permitted_actions: ['registry.operation'],
  issued_at: '2026-11-28T20:54:39+00:00', expires_at: '2026-12-28T20:54:39+00:00', co_hosted: true, demonstration: true,
}
const certs = (...ps: Record<string, unknown>[]) => ps.map((p) => decodeCertificate(jws(p), NOW)!)
const PLATE: RegulatedPlate = { kind: 'regulated', authority: 'Rosa Regulator (demonstration, Basel)', regulator: 'Rosa Regulator',
  regulatorTrustDomain: 'rosa.theprotocol.cloud', jurisdiction: 'CH', domain: 'financial', expiresAt: '2026-12-28T20:54:39+00:00', demonstration: true }
const line = (ls: ReturnType<typeof regulationLines>, a: string) => ls.find((l) => l.action === a)!

describe('everything that can be regulated', () => {
  it('lists every regulated action the protocol knows, in order, on a card that declares nothing', () => {
    const ls = regulationLines({}, [], [])
    expect(ls.map((l) => l.action)).toEqual(['exchange.listing', 'exchange.launch', 'fiat.lane', 'fx.conversion', 'transfer.cross_registry', 'registry.operation'])   // V0680 80-RC, 79-RB
    expect(ls.every((l) => l.state === 'none' && l.holdings.length === 0 && l.declared === null)).toBe(true)
    expect(REGULATED_ACTIONS.map((a) => a.action)).toEqual(ls.map((l) => l.action))
    expect(line(ls, 'registry.operation').displayOnly).toBe(true)
  })
  it('names the domains a regulator can hold, and which a rail reads today', () => {
    expect(REGULATOR_DOMAINS.map((d) => [d.domain, d.acting])).toEqual([['financial', true], ['data_protection', false], ['ai_act', false]])
  })
  it('keeps the operator\'s declaration: its authority words and its mode, and says none is held', () => {
    const card = { compliance: { jurisdiction_profile: { regulated_actions: { 'fiat.lane': { authority: 'None held', scope: 'registry', mode: 'enforce' } } } } }
    const l = line(regulationLines(card, [], []), 'fiat.lane')
    expect(l.declared).toEqual({ authority: 'None held', mode: 'enforce', scope: 'registry', authorityFrame: null })
    expect(l.state).toBe('none')
  })
  it('a live certificate from a demonstration authority is held from a demonstration authority, never plainly held', () => {
    const l = line(regulationLines({}, certs(CERT), [], NOW), 'registry.operation')
    expect(l.state).toBe('held_demonstration')
    expect(l.holdings).toHaveLength(1)
    expect(l.holdings[0]).toMatchObject({ regulatorTrustDomain: 'rosa.theprotocol.cloud', jurisdiction: 'CH', domain: 'financial',
      expiresAt: '2026-12-28T20:54:39+00:00', demonstration: true, verified: false, page: 'https://rosa.theprotocol.cloud/ui/#/regulator' })
    expect(line(regulationLines({}, certs(CERT), [], NOW), 'fiat.lane').state).toBe('none')
  })
  it('the authority\'s name comes from a certificate that verified in this browser; unverified, the trust domain stands in', () => {
    const verified = line(regulationLines({}, certs(CERT), [PLATE], NOW), 'registry.operation').holdings[0]
    expect(verified).toMatchObject({ authority: 'Rosa Regulator (demonstration, Basel)', verified: true })
    expect(line(regulationLines({}, certs(CERT), [], NOW), 'registry.operation').holdings[0].authority).toBe('rosa.theprotocol.cloud')
  })
  it('a plate that says demonstration marks the holding, even when the certificate itself carries no mark', () => {
    const { demonstration: _d, ...unmarked } = CERT
    const l = line(regulationLines({}, certs(unmarked), [PLATE], NOW), 'registry.operation')
    expect(l.holdings[0].demonstration).toBe(true)
    expect(l.state).toBe('held_demonstration')
  })
  it('a certificate from an authority that is not a demonstration is held', () => {
    const real = { ...CERT, demonstration: false, regulator: { trust_domain: 'finma.example' }, permitted_actions: ['fiat.lane', 'exchange.listing'] }
    const ls = regulationLines({}, certs(real), [], NOW)
    expect(line(ls, 'fiat.lane').state).toBe('held')
    expect(line(ls, 'exchange.listing').state).toBe('held')
    expect(line(ls, 'fiat.lane').holdings[0].demonstration).toBe(false)
  })
  it('a real holding beside a demonstration one reads held, and both holdings stay listed', () => {
    const real = { ...CERT, demonstration: false, regulator: { trust_domain: 'finma.example' } }
    const l = line(regulationLines({}, certs(CERT, real), [], NOW), 'registry.operation')
    expect(l.state).toBe('held')
    expect(l.holdings.map((h) => h.demonstration)).toEqual([true, false])
  })
  it('an expired certificate holds nothing', () => {
    const l = line(regulationLines({}, certs({ ...CERT, expires_at: '2026-01-01T00:00:00+00:00' }), [], NOW), 'registry.operation')
    expect(l.state).toBe('none')
    expect(l.holdings).toHaveLength(0)
  })
  it('an operator-recorded authorization reads recorded, with its reference', () => {
    const card = { compliance: { regulatory_authorizations: [{ action: 'exchange.listing', authority: 'BaFin', reference_id: 'REF-1' }] } }
    const l = line(regulationLines(card, [], []), 'exchange.listing')
    expect(l.state).toBe('recorded')
    expect(l.recorded.map((r) => r.reference_id)).toEqual(['REF-1'])
  })
  it('an action the console does not know yet is listed after the known ones, never dropped', () => {
    const card = { compliance: { jurisdiction_profile: { regulated_actions: { 'bridge.mint': { authority: 'X', mode: 'shadow' } } } } }
    const ls = regulationLines(card, certs({ ...CERT, permitted_actions: ['forge.publication'] }), [], NOW)
    expect(ls.map((l) => l.action).slice(REGULATED_ACTIONS.length)).toEqual(['bridge.mint', 'forge.publication'])   // after every known one
    expect(line(ls, 'forge.publication').label).toBe('forge.publication')
  })
  it('the authority\'s page is its own registry\'s public Regulator page, from the trust domain the certificate names', () => {
    expect(regulatorPage('rosa.theprotocol.cloud')).toBe('https://rosa.theprotocol.cloud/ui/#/regulator')
    expect(regulatorPage('spiffe://Rosa.Theprotocol.Cloud/')).toBe('https://rosa.theprotocol.cloud/ui/#/regulator')
    expect(regulatorPage('')).toBeNull()
    expect(regulatorPage('not a host')).toBeNull()
  })
})

// V0679 79-JS: the registry publishes the catalogue (registry-config `regulation_catalogue`) and a card 0.8 names its regulators
// (compliance.regulators); the list in this module is only the fallback for an older registry.
describe('the registry\'s own catalogue and the card\'s regulators', () => {
  const CATALOGUE = {
    actions: [{ action: 'fiat.lane', display_only: false, default_scope: 'registry' }, { action: 'registry.operation', display_only: true, default_scope: 'registry' },
      { action: 'bridge.mint', display_only: false, default_scope: 'registry' }],
    domains: [{ domain: 'financial', acting: true }, { domain: 'data_protection', acting: true }, { domain: 'ai_act', acting: false }],
  }
  it('lists the acts in the catalogue\'s order, labels the known ones and names a new one by its code', () => {
    const ls = regulationLines({}, [], [], NOW, CATALOGUE)
    expect(ls.map((l) => l.action)).toEqual(['fiat.lane', 'registry.operation', 'bridge.mint'])
    expect(line(ls, 'fiat.lane').label).toBe('The fiat purchase lane')
    expect(line(ls, 'registry.operation').displayOnly).toBe(true)
    expect(line(ls, 'bridge.mint').label).toBe('bridge.mint')
    expect(line(ls, 'bridge.mint').i18nKey).toBeNull()
  })
  it('a registry that publishes no catalogue, or a malformed one, gets this module\'s list', () => {
    for (const c of [undefined, null, {}, { actions: [] }, { actions: 'x', domains: [] }]) {
      expect(regulationLines({}, [], [], NOW, c).map((l) => l.action)).toEqual(REGULATED_ACTIONS.map((a) => a.action))
      expect(regulatorDomains(c).map((d) => d.domain)).toEqual(REGULATOR_DOMAINS.map((d) => d.domain))
    }
  })
  it('the domains and which a rail reads come from the catalogue', () => {
    expect(regulatorDomains(CATALOGUE).map((d) => [d.domain, d.acting])).toEqual([['financial', true], ['data_protection', true], ['ai_act', false]])
  })
  it('a card 0.8 names the regulator, marks it and gives its console, for a reader that verified nothing', () => {
    const { demonstration: _d, ...unmarked } = CERT
    const card = { compliance: { regulators: [{ trust_domain: 'rosa.theprotocol.cloud', regulator: 'Rosa Regulator', demonstration: true,
      console_url: 'https://rosa.theprotocol.cloud' }] } }
    const h = line(regulationLines(card, certs(unmarked), [], NOW), 'registry.operation').holdings[0]
    expect(h).toMatchObject({ authority: 'Rosa Regulator', demonstration: true, verified: false, page: 'https://rosa.theprotocol.cloud/#/regulator' })
    expect(line(regulationLines(card, certs(unmarked), [], NOW), 'registry.operation').state).toBe('held_demonstration')
  })
  it('a verified certificate\'s authority still comes first; a card without regulators keeps the derived page', () => {
    const card = { compliance: { regulators: [{ trust_domain: 'rosa.theprotocol.cloud', regulator: 'Rosa Regulator', demonstration: true, console_url: null }] } }
    const h = line(regulationLines(card, certs(CERT), [PLATE], NOW), 'registry.operation').holdings[0]
    expect(h.authority).toBe('Rosa Regulator (demonstration, Basel)')
    expect(h.page).toBe('https://rosa.theprotocol.cloud/ui/#/regulator')
  })
  it('reads only well-formed entries, and only an https console', () => {
    const regs = cardRegulators({ compliance: { regulators: [{ trust_domain: 'Rosa.Theprotocol.Cloud', regulator: 'R', demonstration: 'yes',
      console_url: 'http://rosa:8000' }, { regulator: 'no domain' }, null] } })
    expect(regs).toEqual([{ trustDomain: 'rosa.theprotocol.cloud', regulator: 'R', demonstration: false, consoleUrl: null }])
    expect(cardRegulators({})).toEqual([])
  })
})
