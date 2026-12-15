// V0685 85-LA4: a certificate is one text. The same text published twice on a card is one certificate (drawn once, counted once, naming each act
// once); two different certificates stay two; a text that cannot be read is still counted as unreadable, once per publication of it.
import { describe, expect, it } from 'vitest'
import { cardCertificates } from './regulatory'

const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (p: Record<string, unknown>) => `${b64u({ typ: 'tp-regulatory-certificate+jws', alg: 'EdDSA' })}.${b64u(p)}.c2ln`
const cert = (td: string, acts: string[]) => jws({
  kind: 'tp.regulatory.certificate.v1', subject: { trust_domain: 'eu.theprotocol.cloud', name: 'EU' }, regulator: { trust_domain: td },
  jurisdiction: 'EU', domain: 'financial', permitted_actions: acts, issued_at: '2026-11-29T09:19:18+00:00', expires_at: '2099-12-29T09:19:18+00:00',
})
const card = (list: unknown[]) => ({ compliance: { regulatory_certificates: list } })
const A = cert('rosa.theprotocol.cloud', ['fiat.lane'])
const B = cert('finma.example', ['fiat.lane'])

describe('cardCertificates reads each distinct certificate once', () => {
  it('the same text twice is one certificate', () => {
    const r = cardCertificates(card([A, A, A]))
    expect(r.certificates).toHaveLength(1)
    expect(r.unreadable).toBe(0)
  })
  it('two different texts are two certificates, in the card\'s order', () => {
    expect(cardCertificates(card([A, B, A])).certificates.map((c) => c.regulatorTrustDomain)).toEqual(['rosa.theprotocol.cloud', 'finma.example'])
  })
  it('a text that cannot be read is counted, not drawn, and a repeat of a good one does not count as unreadable', () => {
    const r = cardCertificates(card([A, 'not-a-certificate', A, 7]))
    expect(r.certificates).toHaveLength(1)
    expect(r.unreadable).toBe(2)
  })
  it('a card without the block names no regulator', () => {
    expect(cardCertificates({})).toEqual({ certificates: [], unreadable: 0 })
  })
})
