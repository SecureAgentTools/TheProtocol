import { describe, it, expect } from 'vitest'
import V from './licence.vectors.json'
import { checkLicenceChain, type GenesisAnchor, type LicenceChain } from './licenceChain'
import type { LicenceDoc } from './regulator'

/**
 * V0674 74-RF1b: the regulator's licence, verified in the browser to the network's genesis the way the registry's own verifier does it
 * (services/federation_licence.verify_root / evaluate / verify_list). Every vector is signed by the registry's own signing code with fixed test keys
 * (the generator is in the hand-in): a good chain, a licence signed by another key, an expired licence, a certificate signed by a key the licence does not carry,
 * a genesis the regulator's own origin made up, and the genesis's signed list in each state.
 *
 * The anchor is never the regulator's own `chain` alone: it is the genesis trust domain the serving registry's verifier is configured with, the genesis certificate
 * and list the genesis registry itself published, and the pin when one is set. The regulator's chain is only cross-checked against it.
 */
const NOW = new Date(V.now)
const DOC = V.licence_doc as unknown as LicenceDoc
const anchor = (over: Partial<GenesisAnchor> = {}): GenesisAnchor => ({
  trustDomain: V.genesis_td, pin: null, certificate: V.genesis, list: V.list_active, ...over,
})
const docWith = (certificate: string, over: Record<string, unknown> = {}): LicenceDoc => ({ ...(DOC as any), certificate, hash: undefined, ...over })
const step = (r: LicenceChain, id: string) => r.steps.find((s) => s.id === id)

describe('a good chain', () => {
  it('verifies to the genesis: every step passes, and the result names the genesis and the key the licence carries', async () => {
    const r = await checkLicenceChain(DOC, anchor(), NOW)
    expect(r.steps.map((s) => [s.id, s.ok])).toEqual([['licence', true], ['root', true], ['agree', true], ['signature', true], ['dates', true], ['role', true], ['revocation', true]])
    expect(r.ok).toBe(true)
    expect(r.genesis).toEqual({ trustDomain: V.genesis_td, certificateHash: V.genesis_hash })
    expect(r.licenceHash).toBe(V.licence_hash)
    expect(r.signedKey).toEqual(V.regulator_jwk)
    expect(r.reason).toMatch(/signed by genesis-test\.theprotocol\.cloud/)
  })

  it('holds when the genesis is pinned to the hash it publishes, and the regulator\'s chain names the same root', async () => {
    const r = await checkLicenceChain(DOC, anchor({ pin: V.genesis_hash }), NOW)
    expect(r.ok).toBe(true)
    expect(step(r, 'root')?.detail ?? '').toMatch(/pinned/)
  })
})

describe('the anchor is not the regulator\'s to supply', () => {
  it('does not check, and says why, when the serving registry does not name the genesis it trusts (the regulator\'s own licence naming one is no anchor)', async () => {
    const r = await checkLicenceChain(DOC, anchor({ trustDomain: null }), NOW)
    expect(r.ok).toBeNull()
    expect(step(r, 'root')?.ok).toBeNull()
    expect(r.reason).toMatch(/does not say which genesis/)
    expect(r.reason).toContain(V.genesis_td)                                                  // what the regulator's own licence names is shown, not trusted
    expect(r.steps.filter((s) => s.ok === false)).toEqual([])
  })

  it('does not check, with the reason, when the genesis could not be read from its own origin', async () => {
    const r = await checkLicenceChain(DOC, anchor({ certificate: null, certificateError: 'https://genesis-test.theprotocol.cloud answered 502' }), NOW)
    expect(r.ok).toBeNull()
    expect(r.reason).toContain('answered 502')
    expect(step(r, 'signature')?.ok).toBeNull()
  })

  it('a genesis certificate that is not the pinned one fails, even though it verifies against itself', async () => {
    const r = await checkLicenceChain(DOC, anchor({ certificate: V.forged_genesis, pin: V.genesis_hash }), NOW)
    expect(r.ok).toBe(false)
    expect(step(r, 'root')?.ok).toBe(false)
    expect(step(r, 'root')?.detail).toMatch(/pin/)
  })

  it('a genesis the regulator\'s own origin made up does not sign its licence: the signature fails', async () => {
    const r = await checkLicenceChain(DOC, anchor({ certificate: V.forged_genesis }), NOW)           // self-consistent, right trust domain, wrong key, no pin
    expect(step(r, 'root')?.ok).toBe(true)
    expect(step(r, 'signature')?.ok).toBe(false)
    expect(r.ok).toBe(false)
  })

  it('a regulator\'s published chain that names another root than the genesis publishes fails', async () => {
    const r = await checkLicenceChain({ ...(DOC as any), chain: [V.forged_genesis] }, anchor(), NOW)
    expect(step(r, 'agree')?.ok).toBe(false)
    expect(r.ok).toBe(false)
  })

  it('a root that is not self-signed, or is not a genesis, or names another domain, is no root', async () => {
    expect((await checkLicenceChain(DOC, anchor({ certificate: V.licence }), NOW)).ok).toBe(false)          // a frame licence offered as the root
    expect((await checkLicenceChain(DOC, anchor({ certificate: 'not.a.jws' }), NOW)).ok).toBe(false)
    expect((await checkLicenceChain(DOC, anchor({ trustDomain: 'another-network.example' }), NOW)).ok).toBe(false)
  })
})

describe('the regulator\'s licence', () => {
  it('signed by another key than the genesis\' fails', async () => {
    const r = await checkLicenceChain(docWith(V.licence_signed_by_other), anchor(), NOW)
    expect(step(r, 'signature')?.ok).toBe(false)
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/signature/)
  })

  it('expired fails, and one not valid yet fails', async () => {
    const e = await checkLicenceChain(docWith(V.licence_expired), anchor(), NOW)
    expect(step(e, 'dates')?.ok).toBe(false)
    expect(e.reason).toMatch(/expired/)
    expect(e.ok).toBe(false)
    const n = await checkLicenceChain(docWith(V.licence_not_yet), anchor(), NOW)
    expect(step(n, 'dates')?.ok).toBe(false)
    expect(n.reason).toMatch(/future|not valid yet/)
  })

  it('issued by another issuer than the genesis, or for another frame, fails', async () => {
    expect(step(await checkLicenceChain(docWith(V.licence_wrong_issuer), anchor(), NOW), 'signature')?.ok).toBe(false)
    const other = await checkLicenceChain(docWith(V.licence_for_another_frame), anchor(), NOW)
    expect(step(other, 'licence')?.ok).toBe(false)
    expect(other.ok).toBe(false)
  })

  it('carries the regulator role, or fails', async () => {
    const r = await checkLicenceChain(docWith(V.licence_no_role), anchor(), NOW)
    expect(step(r, 'role')?.ok).toBe(false)
    expect(r.reason).toMatch(/regulator role/)
  })

  it('carries the key the certificates are checked with, or fails: a certificate signed by a key the licence does not carry cannot be in force', async () => {
    const r = await checkLicenceChain(docWith(V.licence_carries_other_key), anchor(), NOW)           // the doc says the regulator key; the signed licence carries another
    expect(step(r, 'role')?.ok).toBe(false)
    expect(step(r, 'role')?.detail).toMatch(/key/)
    expect(r.ok).toBe(false)
    expect(r.signedKey).toEqual(V.other_jwk)                                                          // what the genesis-signed licence really carries, for the page to say
  })

  it('is not read at all from a document that publishes none', async () => {
    const r = await checkLicenceChain({ ...(DOC as any), certificate: null }, anchor(), NOW)
    expect(step(r, 'licence')?.ok).toBe(false)
    expect((await checkLicenceChain(null, anchor(), NOW)).ok).toBe(false)
  })
})

describe('revocation, where the genesis publishes it', () => {
  it.each([['list_revoked', 'revoked'], ['list_suspended', 'suspended'], ['list_superseded', 'superseded']])('%s: fails, naming the state %s', async (key, state) => {
    const r = await checkLicenceChain(DOC, anchor({ list: (V as any)[key] }), NOW)
    expect(step(r, 'revocation')?.ok).toBe(false)
    expect(r.reason).toContain(state)
    expect(r.ok).toBe(false)
  })

  it('a list that does not name this licence is not a pass: not checked, with the reason', async () => {
    const r = await checkLicenceChain(DOC, anchor({ list: V.list_not_named }), NOW)
    expect(step(r, 'revocation')?.ok).toBeNull()
    expect(r.ok).toBeNull()
    expect(r.reason).toMatch(/does not name/)
  })

  it('a list signed by another key, or naming another issuer, is not believed', async () => {
    expect(step(await checkLicenceChain(DOC, anchor({ list: V.list_signed_by_other }), NOW), 'revocation')?.ok).toBe(false)
    expect(step(await checkLicenceChain(DOC, anchor({ list: V.list_other_issuer }), NOW), 'revocation')?.ok).toBe(false)
  })

  it('a list that could not be read is not checked, with the reason; it never reads as active', async () => {
    const r = await checkLicenceChain(DOC, anchor({ list: null, listError: 'the genesis publishes no list' }), NOW)
    expect(step(r, 'revocation')?.ok).toBeNull()
    expect(r.ok).toBeNull()
    expect(r.reason).toContain('publishes no list')
  })

  it('a failing step outranks a step that could not be checked', async () => {
    const r = await checkLicenceChain(docWith(V.licence_expired), anchor({ list: null, listError: 'no list' }), NOW)
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/expired/)
  })
})
