import { describe, it, expect, vi, afterEach } from 'vitest'
import V from './regulator.vectors.json'
import L from './licence.vectors.json'
import { checkLicenceChain, type LicenceChain } from './licenceChain'
import type { LicenceDoc } from './regulator'
import {
  CERT_TYP, LIST_TYP, JwsError, canonicalJson, checkCertificate, factsDigest, jwkThumbprint, jwsHash, parseJws, readWithdrawalList, verifyJws,
  type Jwk, type WithdrawalList,
} from './certificate'

/**
 * V0674 74-RF1: the browser's own check of a regulatory certificate (the public Regulator page: "paste a certificate and see, verified in the browser against the
 * regulator's published key, who issued it, to whom, for what, until when, and whether it is withdrawn. Nothing pasted leaves the browser").
 *
 * The vectors in regulator.vectors.json were made by the REGISTRY'S OWN signing code (services/federation_licence.sign_jws and regulatory_certificates,
 * with a fixed test key), so what is held here is the server's bytes, not a browser that agrees with itself: the canonical JSON and the facts' digest (the
 * artifact an approval names), the key's thumbprint (the `kid`), the certificate's hash (the id on the withdrawal list), a real EdDSA signature, and a signed
 * withdrawal list. RED before: the module does not exist.
 */
const KEY = V.jwk as Jwk
const NOW = new Date('2026-12-01T12:00:00Z')                                // inside the certificate's period (2026-11-20 to 2027-02-20)
const NO_LIST: WithdrawalList = { state: 'verified', issuer: 'sandbox-r.theprotocol.cloud', iat: 1795000000, withdrawn: [] }
/** a licence verdict as the chain check gives it (licenceChain.test.ts holds the check itself, against the registry-signed licences) */
const CHAIN = (ok: boolean | null, reason = 'a reason'): LicenceChain => ({ ok, reason, steps: [], genesis: null, licenceHash: null, signedKey: null })

afterEach(() => { vi.unstubAllGlobals() })

function b64u(s: string): string { return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') }
function bytesOf(b64: string): string { return atob(b64.replace(/-/g, '+').replace(/_/g, '/')) }

/** the vector certificate with its payload changed and its signature left as it was */
function withPayload(jws: string, change: (p: Record<string, any>) => void): string {
  const [h, p, s] = jws.split('.')
  const body = JSON.parse(new TextDecoder().decode(Uint8Array.from(bytesOf(p), (c) => c.charCodeAt(0))))
  change(body)
  const raw = new TextEncoder().encode(JSON.stringify(body))
  return [h, b64u(String.fromCharCode(...raw)), s].join('.')
}

describe('the server\'s bytes, reproduced in the browser', () => {
  it('writes canonical JSON as the registry does: sorted keys, tight, non-ASCII kept, escapes as Python writes them', () => {
    expect(canonicalJson(V.canonical_sample.input)).toBe(V.canonical_sample.output)
  })

  it('digests the facts as the approval names them (the sha256 of the canonical JSON, unicode included)', async () => {
    expect(await factsDigest(V.facts)).toBe(V.facts_digest)
  })

  it('computes the key\'s thumbprint (the kid) and the certificate\'s hash (its id on the withdrawal list)', async () => {
    expect(await jwkThumbprint(KEY)).toBe(V.kid)
    expect(await jwsHash(V.certificate)).toBe(V.certificate_hash)
    expect(await jwsHash(`  ${V.certificate}\n`)).toBe(V.certificate_hash)         // the server hashes the stripped text
  })

  it('reads a compact JWS and says why one is not', () => {
    const p = parseJws(V.certificate)
    expect(p.header).toMatchObject({ alg: 'EdDSA', typ: CERT_TYP, kid: V.kid })
    expect(p.payload.kind).toBe('tp.regulatory.certificate.v1')
    expect(p.payload.subject.name).toBe('Sandbox Alpha (Prüfung)')               // UTF-8 read as UTF-8
    expect(() => parseJws('only.two')).toThrow(JwsError)
    expect(() => parseJws('a.b.c')).toThrow(/malformed/i)
    expect(() => parseJws([b64u('{"alg":"none"}'), b64u('{}'), 'AAAA'].join('.'))).toThrow(/alg/i)
    expect(() => parseJws([b64u('{"alg":"EdDSA"}'), b64u('[1]'), 'AAAA'].join('.'))).toThrow(/object/i)
  })
})

describe('the signature', () => {
  it('verifies a certificate the registry signed, against the key it publishes', async () => {
    expect(await verifyJws(V.certificate, KEY)).toBe('valid')
    expect(await verifyJws(V.withdrawal_list, KEY)).toBe('valid')
  })

  it('refuses a changed byte in the payload, a changed signature, another key and a key that is no Ed25519 key', async () => {
    expect(await verifyJws(withPayload(V.certificate, (p) => { p.jurisdiction = 'DE' }), KEY)).toBe('invalid')
    const [h, p, s] = V.certificate.split('.')
    const flipped = s.slice(0, 10) + (s[10] === 'A' ? 'B' : 'A') + s.slice(11)
    expect(await verifyJws([h, p, flipped].join('.'), KEY)).toBe('invalid')
    const other: Jwk = { ...KEY, x: 'A'.repeat(43) }
    expect(await verifyJws(V.certificate, other)).toBe('invalid')
    expect(await verifyJws(V.certificate, { kty: 'RSA', crv: 'x', x: 'y' } as Jwk)).toBe('invalid')
  })

  it('says "unsupported" where the browser has no Ed25519, never "valid" and never "invalid"', async () => {
    vi.stubGlobal('crypto', { subtle: { importKey: () => Promise.reject(new Error('NotSupportedError')), digest: crypto.subtle.digest.bind(crypto.subtle) } })
    expect(await verifyJws(V.certificate, KEY)).toBe('unsupported')
  })
})

describe('the withdrawal list', () => {
  it('reads the signed list of the withdrawn, each with its hash, frame and time', async () => {
    const l = await readWithdrawalList(V.withdrawal_list, KEY)
    expect(l.state).toBe('verified')
    expect(l.issuer).toBe('sandbox-r.theprotocol.cloud')
    expect(l.withdrawn).toEqual([{ hash: V.certificate_other_hash, subject: 'sandbox-beta.theprotocol.cloud', at: '2026-11-22T10:00:00+00:00' }])
    expect((await readWithdrawalList(V.empty_list, KEY)).withdrawn).toEqual([])
  })

  it('does not trust a list it cannot verify, and says why', async () => {
    const bad = withPayload(V.withdrawal_list, (p) => { p.withdrawn = [] })
    const l = await readWithdrawalList(bad, KEY)
    expect(l.state).toBe('invalid')
    expect(l.withdrawn).toEqual([])
    expect((await readWithdrawalList(null, KEY)).state).toBe('unavailable')
    expect((await readWithdrawalList(V.withdrawal_list, null)).state).toBe('unavailable')
    expect((await readWithdrawalList(V.certificate, KEY)).state).toBe('invalid')   // a certificate is no list
  })
})

describe('checking a pasted certificate', () => {
  const ctx = (over: Record<string, unknown> = {}) => ({ key: KEY, regulatorTrustDomain: 'sandbox-r.theprotocol.cloud', withdrawn: NO_LIST, licence: CHAIN(true), now: NOW, ...over })

  it('a good certificate is in force, and says who issued it, to whom, for what and until when', async () => {
    const r = await checkCertificate(V.certificate, ctx())
    expect(r.verdict).toBe('in_force')
    expect(r.checks.every((c) => c.ok === true)).toBe(true)
    expect(r.signed).toBe(true)
    expect(r.hash).toBe(V.certificate_hash)
    expect(r.facts).toMatchObject({
      issuer: 'sandbox-r.theprotocol.cloud', subjectTrustDomain: 'sandbox-alpha.theprotocol.cloud', subjectName: 'Sandbox Alpha (Prüfung)',
      permittedActions: ['exchange.listing', 'fiat.lane'], jurisdiction: 'CH', domain: 'financial',
      issuedAt: '2026-11-20T09:00:00+00:00', expiresAt: '2027-02-20T09:00:00+00:00', decidedByRole: 'owner',
    })
  })

  it('takes the certificate however it was copied: the bare text, with whitespace, quoted, or the JSON the regulator\'s own list gives', async () => {
    for (const pasted of [`  ${V.certificate}\n\n`, JSON.stringify(V.certificate), JSON.stringify({ hash: V.certificate_hash, certificate: V.certificate })]) {
      expect((await checkCertificate(pasted, ctx())).verdict).toBe('in_force')
    }
  })

  it('refuses a changed byte: the signature does not verify, and the facts are shown as what the paste SAYS, not as signed', async () => {
    const r = await checkCertificate(withPayload(V.certificate, (p) => { p.jurisdiction = 'DE' }), ctx())
    expect(r.verdict).toBe('forged')
    expect(r.signed).toBe(false)
    expect(r.checks.find((c) => c.id === 'signature')!.ok).toBe(false)
    expect(r.facts!.jurisdiction).toBe('DE')
  })

  it('says when a demonstration regulator issued it, and never for a real one (V0674 74-DM)', async () => {
    expect((await checkCertificate(V.certificate, ctx())).facts!.demonstration).toBe(false)
    const demo = await checkCertificate(withPayload(V.certificate, (p) => { p.demonstration = true }), ctx())
    expect(demo.facts!.demonstration).toBe(true)
    const odd = await checkCertificate(withPayload(V.certificate, (p) => { p.demonstration = 'yes' }), ctx())
    expect(odd.facts!.demonstration).toBe(false)
  })

  it('a withdrawn certificate is genuine and withdrawn, with the time it went on the list', async () => {
    const list = await readWithdrawalList(V.withdrawal_list, KEY)
    const r = await checkCertificate(V.certificate_other, ctx({ withdrawn: list }))
    expect(r.verdict).toBe('withdrawn')
    expect(r.signed).toBe(true)
    expect(r.withdrawnAt).toBe('2026-11-22T10:00:00+00:00')
    expect(r.checks.find((c) => c.id === 'withdrawn')!.ok).toBe(false)
    // the same list leaves the first certificate alone
    expect((await checkCertificate(V.certificate, ctx({ withdrawn: list }))).verdict).toBe('in_force')
  })

  it('an expired one, and one not yet valid, are genuine and not in force', async () => {
    expect((await checkCertificate(V.certificate, ctx({ now: new Date('2027-03-01T00:00:00Z') }))).verdict).toBe('expired')
    expect((await checkCertificate(V.certificate, ctx({ now: new Date('2026-11-01T00:00:00Z') }))).verdict).toBe('not_yet_valid')
  })

  it('"in force" needs the regulator\'s licence verified to the genesis: it is a check of its own, between who signed it and its dates', async () => {
    const r = await checkCertificate(V.certificate, ctx())
    expect(r.checks.map((c) => c.id)).toEqual(['format', 'type', 'key', 'signature', 'regulator', 'licence', 'period', 'withdrawn'])
    expect(r.checks.find((c) => c.id === 'licence')).toMatchObject({ ok: true })
    expect(r.verdict).toBe('in_force')
  })

  it('a licence that failed makes the certificate not in force, whatever else is true of it, and says why', async () => {
    const r = await checkCertificate(V.certificate, ctx({ licence: CHAIN(false, 'the genesis signature on the licence does not verify') }))
    expect(r.verdict).toBe('licence_failed')
    expect(r.signed).toBe(true)                                                                            // the certificate itself is what the published key signed
    expect(r.checks.find((c) => c.id === 'licence')).toMatchObject({ ok: false, detail: 'the genesis signature on the licence does not verify' })
    // it outranks what comes after it: a withdrawn or expired certificate of an unlicensed regulator is not "genuine and withdrawn"
    const list: WithdrawalList = { state: 'verified', issuer: 'sandbox-r.theprotocol.cloud', iat: 1, withdrawn: [{ hash: V.certificate_hash, subject: 'x', at: '2026-11-22T10:00:00+00:00' }] }
    expect((await checkCertificate(V.certificate, ctx({ licence: CHAIN(false), withdrawn: list }))).verdict).toBe('licence_failed')
    expect((await checkCertificate(V.certificate, ctx({ licence: CHAIN(false), now: new Date('2027-03-01T00:00:00Z') }))).verdict).toBe('licence_failed')
    // and it does not outrank a forgery or another regulator's certificate
    expect((await checkCertificate(withPayload(V.certificate, (p) => { p.jurisdiction = 'DE' }), ctx({ licence: CHAIN(false) }))).verdict).toBe('forged')
    expect((await checkCertificate(V.certificate, ctx({ licence: CHAIN(false), regulatorTrustDomain: 'rosa-regulator.example' }))).verdict).toBe('wrong_regulator')
  })

  it('a licence that could not be checked leaves a good certificate "genuine, not fully checked", naming what was not checked: never "in force"', async () => {
    const r = await checkCertificate(V.certificate, ctx({ licence: CHAIN(null, 'the genesis of genesis-test could not be read: answered 502') }))
    expect(r.verdict).toBe('genuine_unchecked')
    expect(r.unchecked).toEqual(['licence'])
    expect(r.checks.find((c) => c.id === 'licence')).toMatchObject({ ok: null, detail: 'the genesis of genesis-test could not be read: answered 502' })
    const both = await checkCertificate(V.certificate, ctx({ licence: CHAIN(null), withdrawn: { state: 'unavailable', withdrawn: [] } }))
    expect(both.verdict).toBe('genuine_unchecked')
    expect(both.unchecked).toEqual(['licence', 'withdrawn'])
    // a page that did not even try (no licence result handed in) is the same: not checked, never a pass
    const none = await checkCertificate(V.certificate, { key: KEY, regulatorTrustDomain: 'sandbox-r.theprotocol.cloud', withdrawn: NO_LIST, now: NOW })
    expect(none.verdict).toBe('genuine_unchecked')
    expect(none.checks.find((c) => c.id === 'licence')!.ok).toBeNull()
  })

  it('end to end on the registry-signed licences: a certificate signed by a key the licence does not carry is not in force, and a good chain lets it be', async () => {
    const anchor = { trustDomain: L.genesis_td, pin: null, certificate: L.genesis, list: L.list_active }
    const now = new Date(L.now)
    const good = await checkLicenceChain(L.licence_doc as unknown as LicenceDoc, anchor, now)
    expect((await checkCertificate(V.certificate, ctx({ licence: good }))).verdict).toBe('in_force')
    const otherKey = await checkLicenceChain({ ...(L.licence_doc as any), certificate: L.licence_carries_other_key, hash: undefined } as LicenceDoc, anchor, now)
    const r = await checkCertificate(V.certificate, ctx({ licence: otherKey }))
    expect(r.verdict).toBe('licence_failed')
    expect(r.checks.find((c) => c.id === 'licence')!.detail).toMatch(/key/)
  })

  it('names what it could not check instead of passing it: no published key, an unreadable list, a browser without Ed25519', async () => {
    const noKey = await checkCertificate(V.certificate, ctx({ key: null }))
    expect(noKey.verdict).toBe('unverifiable')
    expect(noKey.signed).toBeNull()
    const noList = await checkCertificate(V.certificate, ctx({ withdrawn: { state: 'unavailable', withdrawn: [] } }))
    expect(noList.verdict).toBe('genuine_unchecked')
    expect(noList.checks.find((c) => c.id === 'withdrawn')!.ok).toBeNull()
    vi.stubGlobal('crypto', { subtle: { importKey: () => Promise.reject(new Error('x')), digest: crypto.subtle.digest.bind(crypto.subtle) } })
    expect((await checkCertificate(V.certificate, ctx())).verdict).toBe('unverifiable')
  })

  it('a certificate that names another regulator is not this regulator\'s, whatever its signature', async () => {
    const r = await checkCertificate(V.certificate, ctx({ regulatorTrustDomain: 'rosa-regulator.example' }))
    expect(r.verdict).toBe('wrong_regulator')
  })

  it('says what a paste is when it is no certificate: nothing, text, another signed document', async () => {
    expect((await checkCertificate('   ', ctx())).verdict).toBe('empty')
    expect((await checkCertificate('hello, I am a certificate', ctx())).verdict).toBe('malformed')
    const list = await checkCertificate(V.withdrawal_list, ctx())
    expect(list.verdict).toBe('malformed')
    expect(list.checks.find((c) => c.id === 'type')!.ok).toBe(false)
    expect(LIST_TYP).toBe('tp-regulatory-withdrawals+jws')
  })

  it('never sends what was pasted anywhere', async () => {
    const f = vi.fn()
    vi.stubGlobal('fetch', f)
    const xhr = vi.fn()
    vi.stubGlobal('XMLHttpRequest', xhr)
    const beacon = vi.fn()
    vi.stubGlobal('navigator', { ...navigator, sendBeacon: beacon })
    await checkCertificate(V.certificate, ctx())
    await checkCertificate('garbage', ctx())
    expect(f).not.toHaveBeenCalled()
    expect(xhr).not.toHaveBeenCalled()
    expect(beacon).not.toHaveBeenCalled()
  })
})
