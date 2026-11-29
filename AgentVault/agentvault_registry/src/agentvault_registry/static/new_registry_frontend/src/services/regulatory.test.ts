// V0674 74-RF2: the pure rules behind the Regulator's views on a certified frame, in the console: a held certificate's state, the regulator binding's state,
// and a certificate read from a registry card's own words (the public registry page). Nothing here verifies a signature: the console shows what is held and what
// the card publishes, and says so.
import { describe, it, expect } from 'vitest'
import { bindingState, cardCertificates, decodeCertificate, heldInOrder, heldState, openingProblems, type HeldCertificate } from './regulatory'

const NOW = Date.parse('2026-11-23T12:00:00Z')
const held = (over: Partial<HeldCertificate> = {}): HeldCertificate => ({
  hash: 'h1', regulator: 'Rosa Regulator', jurisdiction: 'CH', domain: 'payments', permitted_actions: ['stock_exchange'],
  expires_at: '2027-01-01T00:00:00+00:00', withdrawn_at: null, co_hosted: false, warning: null, ...over,
})
const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: unknown, header: unknown = { typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' }) => `${b64u(header)}.${b64u(payload)}.c2ln`
const PAYLOAD = {
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'asia.theprotocol.cloud', name: 'ASIA' },
  regulator: { trust_domain: 'rosa.example', name: 'Rosa Regulator', licence_hash: 'abc', binding_sha256: 'def' },
  jurisdiction: 'CH', domain: 'payments', permitted_actions: ['stock_exchange', 'fiat_onramp'], issued_at: '2026-11-01T00:00:00+00:00',
  expires_at: '2027-02-01T00:00:00+00:00', co_hosted: true,
}

describe('a held certificate has one of three states, withdrawal first', () => {
  it('live while it is in force and not withdrawn', () => expect(heldState(held(), NOW)).toBe('live'))
  it('withdrawn once the regulator withdrew it, even when it has also expired', () => {
    expect(heldState(held({ withdrawn_at: '2026-11-10T00:00:00+00:00' }), NOW)).toBe('withdrawn')
    expect(heldState(held({ withdrawn_at: '2026-11-10T00:00:00+00:00', expires_at: '2026-01-01T00:00:00+00:00' }), NOW)).toBe('withdrawn')
  })
  it('expired once its end has passed', () => expect(heldState(held({ expires_at: '2026-11-23T11:59:59+00:00' }), NOW)).toBe('expired'))
  it('an end that cannot be read is not called live', () => expect(heldState(held({ expires_at: 'soon' }), NOW)).toBe('expired'))
})

describe('the list: live first, then withdrawn, then expired, the one ending last first within a state', () => {
  it('orders them', () => {
    const a = held({ hash: 'a', expires_at: '2027-03-01T00:00:00+00:00' })
    const b = held({ hash: 'b', expires_at: '2027-06-01T00:00:00+00:00' })
    const w = held({ hash: 'w', withdrawn_at: '2026-11-01T00:00:00+00:00' })
    const x = held({ hash: 'x', expires_at: '2026-01-01T00:00:00+00:00' })
    expect(heldInOrder([x, w, a, b], NOW).map((c) => c.hash)).toEqual(['b', 'a', 'w', 'x'])
  })
  it('an answer that is not a list is no certificate, never a crash', () => expect(heldInOrder(null as any, NOW)).toEqual([]))
})

describe('the regulator binding is none, verifying, or stored but not verifying (with the API\'s own reason)', () => {
  it('none when nothing is stored', () => expect(bindingState({ stored: false, path: '/x' })).toEqual({ kind: 'none', why: null }))
  it('verifying', () => expect(bindingState({ stored: true, verifies: true, sha256: 's' } as any).kind).toBe('verifies'))
  it('broken carries the reason the API gave, word for word', () => {
    const s = bindingState({ stored: true, verifies: false, why: 'the binding is for another licence key' } as any)
    expect(s).toEqual({ kind: 'broken', why: 'the binding is for another licence key' })
  })
  it('a stored binding that says nothing of verifying is not called verifying', () => expect(bindingState({ stored: true } as any).kind).toBe('broken'))
})

describe('a certificate read from the card\'s own words', () => {
  it('decodes the regulator, the scope, the validity and the host flag', () => {
    const c = decodeCertificate(jws(PAYLOAD))!
    expect(c.regulator).toBe('Rosa Regulator')
    expect(c.regulatorTrustDomain).toBe('rosa.example')
    expect(c.jurisdiction).toBe('CH')
    expect(c.domain).toBe('payments')
    expect(c.permittedActions).toEqual(['stock_exchange', 'fiat_onramp'])
    expect(c.issuedAt).toBe('2026-11-01T00:00:00+00:00')
    expect(c.expiresAt).toBe('2027-02-01T00:00:00+00:00')
    expect(c.coHosted).toBe(true)
  })
  it('names the regulator by its trust domain where the certificate carries no name', () => {
    const c = decodeCertificate(jws({ ...PAYLOAD, regulator: { trust_domain: 'rosa.example' } }))!
    expect(c.regulator).toBe('rosa.example')
  })
  it('refuses what is not a regulatory certificate: other kind, other type, not a JWS, garbage', () => {
    expect(decodeCertificate(jws({ ...PAYLOAD, kind: 'something.else' }))).toBeNull()
    expect(decodeCertificate(jws(PAYLOAD, { typ: 'JWT' }))).toBeNull()
    for (const bad of ['', 'a.b', 'not a token', null, undefined, 42, {}, 'x.y.z']) expect(decodeCertificate(bad)).toBeNull()
  })
  it('keeps only what it can show as text: a scope that is not text or a list is dropped, not drawn', () => {
    const c = decodeCertificate(jws({ ...PAYLOAD, domain: { evil: 1 }, permitted_actions: ['ok', 3, { x: 1 }] }))!
    expect(c.domain).toBeNull()
    expect(c.permittedActions).toEqual(['ok'])
  })
})

describe('the card\'s certificate block', () => {
  const card = (list: unknown) => ({ compliance: { regulatory_certificates: list } })
  it('lists what the card publishes and counts what it could not read', () => {
    const r = cardCertificates(card([jws(PAYLOAD), 'garbage', jws({ ...PAYLOAD, regulator: { trust_domain: 'b.example', name: 'B' } })]), NOW)
    expect(r.certificates.map((c) => c.regulator)).toEqual(['Rosa Regulator', 'B'])
    expect(r.unreadable).toBe(1)
  })
  it('a card with no block names no regulator (nothing is invented)', () => {
    for (const c of [{}, { compliance: {} }, card([]), card(null), card('x'), null, undefined]) {
      expect(cardCertificates(c as any, NOW)).toEqual({ certificates: [], unreadable: 0 })
    }
  })
  it('a certificate past its end is marked expired by the card\'s own dates, not hidden', () => {
    const r = cardCertificates(card([jws({ ...PAYLOAD, expires_at: '2026-01-01T00:00:00+00:00' })]), NOW)
    expect(r.certificates[0].state).toBe('expired')
    expect(cardCertificates(card([jws(PAYLOAD)]), NOW).certificates[0].state).toBe('live')
  })
})

describe('the opening key and the attestation, checked before they are sent', () => {
  const KEY32 = btoa(String.fromCharCode(...Array.from({ length: 32 }, (_, i) => i + 1)))
  it('a key is 32 bytes of base64', () => {
    expect(openingProblems({ key: KEY32 }).key).toBeNull()
    expect(openingProblems({ key: 'abc' }).key).toMatch(/32 bytes/i)
    expect(openingProblems({ key: '' }).key).toMatch(/32 bytes/i)
    expect(openingProblems({ key: btoa('x'.repeat(31)) }).key).toMatch(/32 bytes/i)
  })
  it('an attestation id is a UUID', () => {
    expect(openingProblems({ attestation: '3f2b8c1e-2d4a-4c9e-9a63-0e1f6b7a8c90' }).attestation).toBeNull()
    expect(openingProblems({ attestation: '' }).attestation).toMatch(/id/i)
    expect(openingProblems({ attestation: 'nope' }).attestation).toMatch(/id/i)
  })
})

// V0677 77-KP: the decoder kept everything but the demonstration mark, so a demonstration regulator was not marked in Discovery (DESIGN_2026-11-25_REGISTRY_CARD.md,
// Found on the way 2; chapter 43). It is read as the certificate states it: true only when the payload says true.
describe('a card certificate keeps the demonstration mark', () => {
  const base = { kind: 'tp.regulatory.certificate.v1', regulator: { trust_domain: 'r.example', name: 'R' }, jurisdiction: 'CH', expires_at: '2099-01-01T00:00:00+00:00' }
  it('a demonstration regulator\'s certificate is marked, a real one is not, and an odd value is not a demonstration', () => {
    expect(decodeCertificate(jws({ ...base, demonstration: true }))!.demonstration).toBe(true)
    expect(decodeCertificate(jws(base))!.demonstration).toBe(false)
    expect(decodeCertificate(jws({ ...base, demonstration: 'yes' }))!.demonstration).toBe(false)
  })
})
