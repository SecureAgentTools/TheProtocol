// V0680 80-RC (session-lead's ruling, work room 2026-11-30 02:03Z, point 6): the Verify door on a card's certificate checks it in this browser
// as the regulator's own page does, against the issuing regulator's own documents, read at the regulator's own origin; it answers VALID,
// NOT VALID or CANNOT BE CHECKED HERE, never a pass or a failure for a check that could not run. The certificate, the key and the lists are
// the registry's own signed vectors (services/regulator/regulator.vectors.json), as in plate.test.ts.
import { describe, expect, it } from 'vitest'
import V from '@/services/regulator/regulator.vectors.json'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import { readWithdrawalList, type Jwk } from '@/services/regulator/certificate'
import { answerOf, regulatorOriginFor, verifyCertificate, type VerifyDeps, type VerifyVerdict } from './verify'
import { LICENCE_PATH, WITHDRAWALS_PATH } from './plate'

const KEY = V.jwk as Jwk
const NOW = new Date('2026-12-01T12:00:00Z')                       // inside the vector certificate's period
const ISSUER = (V.facts as any).regulator.trust_domain as string
const ORIGIN = 'https://regulator.example.test'
const CHAIN = (ok: boolean | null): LicenceChain => ({ ok, reason: 'a reason', steps: [], genesis: null, licenceHash: null, signedKey: null })
const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const ROLE = { authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'] }
function licence(role: Record<string, unknown>) {
  return {
    trust_domain: ISSUER, name: 'Sample Regulator', state: 'active', key: KEY,
    certificate: `${b64u({ alg: 'EdDSA', typ: 'tp-federation-licence+jws' })}.${b64u({ roles: { regulator: role } })}.c2ln`,
  }
}

/** the regulator's documents at `origin`; every URL the door reads is recorded */
function deps(o: { list?: string | null, role?: Record<string, unknown> | null, chain?: boolean | null, licence404?: boolean,
  frames?: VerifyDeps['frames'], origin?: string, now?: Date } = {}) {
  const origin = o.origin ?? ORIGIN
  const lic = o.role === null ? { trust_domain: ISSUER, name: 'x', key: KEY } : licence(o.role ?? ROLE)
  const urls: string[] = []
  const d: VerifyDeps = {
    frames: o.frames ?? [{ trust_domain: ISSUER, public_url: ORIGIN + '/' }],
    fetchJson: async (url: string) => {
      urls.push(url)
      if (url === origin + LICENCE_PATH) return o.licence404 ? { status: 404, body: null } : { status: 200, body: lic }
      if (url === origin + WITHDRAWALS_PATH) return o.list === null ? { status: 404, body: null } : { status: 200, body: { list: o.list ?? V.empty_list } }
      return { status: 404, body: null }
    },
    licenceChain: async () => CHAIN(o.chain === undefined ? true : o.chain),
    now: o.now ?? NOW,
  }
  return { d, urls }
}

describe('VALID', () => {
  it('a certificate in force: VALID, with the id the regulator\'s checker prints, every check passed, read at the regulator\'s own origin', async () => {
    const { d, urls } = deps()
    const r = await verifyCertificate(V.certificate, d)
    expect(r.answer).toBe('valid')
    expect(r.verdict).toBe('in_force')
    expect(r.hash).toBe(V.certificate_hash)
    expect(r.checks.length).toBeGreaterThan(0)
    expect(r.checks.every((c) => c.ok === true)).toBe(true)
    expect(r.origin).toBe(ORIGIN)
    expect(urls.sort()).toEqual([ORIGIN + LICENCE_PATH, ORIGIN + WITHDRAWALS_PATH].sort())   // nothing through the card's registry
  })
})

describe('NOT VALID', () => {
  it('one byte changed in the signature: forged', async () => {
    const [h, p, s] = V.certificate.split('.')
    const flipped = `${h}.${p}.${(s[0] === 'A' ? 'B' : 'A') + s.slice(1)}`
    const r = await verifyCertificate(flipped, deps().d)
    expect([r.answer, r.verdict]).toEqual(['not_valid', 'forged'])
  })
  it('a certificate on its regulator\'s signed withdrawal list: withdrawn', async () => {
    const listed = (await readWithdrawalList(V.withdrawal_list, KEY)).withdrawn.map((w) => w.hash)
    const which = [V.certificate, V.certificate_other].find((c, i) => listed.includes([V.certificate_hash, V.certificate_other_hash][i]))
    expect(which).toBeTruthy()
    const r = await verifyCertificate(which as string, deps({ list: V.withdrawal_list }).d)
    expect([r.answer, r.verdict]).toEqual(['not_valid', 'withdrawn'])
  })
  it('past its end: expired', async () => {
    const r = await verifyCertificate(V.certificate, deps({ now: new Date('2199-01-01T00:00:00Z') }).d)
    expect([r.answer, r.verdict]).toEqual(['not_valid', 'expired'])
  })
  it('a regulator whose licence does not verify to the genesis, or an issuer that holds no regulator role', async () => {
    expect((await verifyCertificate(V.certificate, deps({ chain: false }).d)).verdict).toBe('licence_failed')
    const r = await verifyCertificate(V.certificate, deps({ role: null }).d)
    expect([r.answer, r.verdict]).toEqual(['not_valid', 'not_a_regulator'])
  })
  it('a text that is no certificate', async () => {
    const r = await verifyCertificate('not.a-certificate', deps().d)
    expect(r.answer).toBe('not_valid')
  })
})

describe('CANNOT BE CHECKED HERE, never a pass and never a failure', () => {
  it('the licence chain or the withdrawal list could not be checked: the signature is good, and the answer says what was not checked', async () => {
    const noChain = await verifyCertificate(V.certificate, deps({ chain: null }).d)
    expect([noChain.answer, noChain.verdict]).toEqual(['cannot_tell', 'genuine_unchecked'])
    expect(noChain.unchecked).toContain('licence')
    const noList = await verifyCertificate(V.certificate, deps({ list: null }).d)
    expect([noList.answer, noList.verdict]).toEqual(['cannot_tell', 'genuine_unchecked'])
    expect(noList.unchecked).toContain('withdrawn')
  })
  it('the regulator\'s documents could not be read', async () => {
    const r = await verifyCertificate(V.certificate, deps({ licence404: true }).d)
    expect([r.answer, r.verdict]).toEqual(['cannot_tell', 'regulator_unreadable'])
    expect(r.hash).toBe(V.certificate_hash)                                   // the id is still shown
  })
})

describe('the regulator\'s own origin', () => {
  it('the origin the reader\'s registry knows for the trust domain, else https://<trust domain>; never the card\'s registry', async () => {
    expect(regulatorOriginFor(ISSUER, [{ trust_domain: ISSUER, public_url: 'https://reg.example.test/ui/' }])).toBe('https://reg.example.test')
    expect(regulatorOriginFor(ISSUER, [])).toBe(`https://${ISSUER}`)
    expect(regulatorOriginFor('not a host', [])).toBeNull()
    const { d, urls } = deps({ frames: [], origin: `https://${ISSUER}` })
    const r = await verifyCertificate(V.certificate, d)
    expect(r.answer).toBe('valid')
    expect(urls.every((u) => u.startsWith(`https://${ISSUER}/`))).toBe(true)
  })
})

describe('the three answers', () => {
  it('VALID only in force; NOT VALID only for a defect the check found; anything else cannot be told here', () => {
    const verdicts: VerifyVerdict[] = ['in_force', 'withdrawn', 'expired', 'not_yet_valid', 'genuine_unchecked', 'forged', 'wrong_regulator',
      'licence_failed', 'malformed', 'unverifiable', 'empty', 'regulator_unknown', 'regulator_unreadable', 'not_a_regulator']
    expect(Object.fromEntries(verdicts.map((v) => [v, answerOf(v)]))).toEqual({
      in_force: 'valid', withdrawn: 'not_valid', expired: 'not_valid', not_yet_valid: 'not_valid', genuine_unchecked: 'cannot_tell',
      forged: 'not_valid', wrong_regulator: 'not_valid', licence_failed: 'not_valid', malformed: 'not_valid', unverifiable: 'cannot_tell',
      empty: 'cannot_tell', regulator_unknown: 'cannot_tell', regulator_unreadable: 'cannot_tell', not_a_regulator: 'not_valid',
    })
  })
})
