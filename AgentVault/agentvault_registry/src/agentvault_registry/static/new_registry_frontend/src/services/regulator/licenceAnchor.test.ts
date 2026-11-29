import { describe, it, expect, vi } from 'vitest'
import V from './licence.vectors.json'
import { loadLicenceChainFrom, readGenesisAnchor, type AnchorSources } from './licenceAnchor'
import type { LicenceDoc } from './regulator'

/**
 * V0674 74-RF1b: where the browser reads the genesis from. The anchor is what the SERVING registry's own verifier is configured with (its public config: the genesis trust
 * domain and the pin) and what the GENESIS REGISTRY publishes itself (its certificate and its signed list, from its own origin): never the regulator's own `chain` alone.
 * The fetch is injected here, so nothing touches a network; every way a read can fail has its own sentence and is "not checked", never a pass.
 */
const DOC = V.licence_doc as unknown as LicenceDoc
const GOD = `https://api.${V.genesis_td}`
const OWN = 'https://genesis-own-origin.example'
type Reply = { status: number; body: any } | Error
const sources = (replies: Record<string, Reply>, over: Partial<AnchorSources> = {}) => {
  const calls: string[] = []
  const src: AnchorSources = {
    config: { federation_genesis_trust_domain: V.genesis_td, federation_genesis_cert_pin: null },
    frames: [{ trust_domain: V.genesis_td, public_url: GOD }, { trust_domain: 'other.example', public_url: 'https://other.example' }],
    fetchJson: async (url: string) => {
      calls.push(url)
      const r = replies[url]
      if (!r) return { status: 404, body: null }
      if (r instanceof Error) throw r
      return r
    },
    ...over,
  }
  return { src, calls }
}
const GENESIS_OK: Record<string, Reply> = {
  [`${GOD}/.well-known/federation-licence.json`]: { status: 200, body: { trust_domain: V.genesis_td, state: 'genesis', certificate: V.genesis } },
  [`${GOD}/.well-known/federation-licences.json`]: { status: 200, body: { jws: V.list_active, payload: {}, count: 1 } },
}

describe('reading the genesis from its own origin', () => {
  it('takes the trust domain and the pin from the serving registry\'s config, and the certificate and the list from the genesis registry\'s own published documents', async () => {
    const { src, calls } = sources(GENESIS_OK, { config: { federation_genesis_trust_domain: V.genesis_td, federation_genesis_cert_pin: V.genesis_hash.toUpperCase() } })
    const a = await readGenesisAnchor(DOC, src)
    expect(a).toMatchObject({ trustDomain: V.genesis_td, pin: V.genesis_hash, certificate: V.genesis, list: V.list_active })
    expect(calls.sort()).toEqual([`${GOD}/.well-known/federation-licence.json`, `${GOD}/.well-known/federation-licences.json`])      // the genesis's origin, never the regulator's
  })

  it('uses https://<trust domain> when the frame manifest does not know the genesis\'s origin', async () => {
    const { src, calls } = sources({ [`https://${V.genesis_td}/.well-known/federation-licence.json`]: GENESIS_OK[`${GOD}/.well-known/federation-licence.json`] as Reply }, { frames: [] })
    const a = await readGenesisAnchor(DOC, src)
    expect(a.certificate).toBe(V.genesis)
    expect(calls).toContain(`https://${V.genesis_td}/.well-known/federation-licence.json`)
    expect(a.list).toBeNull()
    expect(a.listError).toMatch(/404|could not be read/)
  })

  it('reads this registry\'s own documents when the regulator is the genesis itself (no other origin exists to ask)', async () => {
    const own: LicenceDoc = { ...(DOC as any), trust_domain: V.genesis_td }
    const { src, calls } = sources({ '/.well-known/federation-licence.json': { status: 200, body: { state: 'genesis', certificate: V.genesis } }, '/.well-known/federation-licences.json': { status: 200, body: { jws: V.list_active } } })
    const a = await readGenesisAnchor(own, src)
    expect(calls.sort()).toEqual(['/.well-known/federation-licence.json', '/.well-known/federation-licences.json'])
    expect(a.certificate).toBe(V.genesis)
  })

  it('asks nobody when the config names no genesis: the regulator\'s own licence naming one is no reason to go and fetch from it', async () => {
    const { src, calls } = sources(GENESIS_OK, { config: {} })
    const a = await readGenesisAnchor(DOC, src)
    expect(a).toMatchObject({ trustDomain: null, pin: null, certificate: null, list: null })
    expect(calls).toEqual([])
  })

  it('says why a read failed, each with its own sentence: a refusal, an answer that is no genesis, a network or CORS failure, a list that does not exist', async () => {
    const down = await readGenesisAnchor(DOC, sources({ [`${GOD}/.well-known/federation-licence.json`]: { status: 502, body: null }, [`${GOD}/.well-known/federation-licences.json`]: { status: 200, body: { jws: null, note: 'this registry holds no licence key' } } }).src)
    expect(down.certificate).toBeNull()
    expect(down.certificateError).toContain('answered 502')
    expect(down.certificateError).toContain(GOD)
    expect(down.listError).toMatch(/publishes no list/)
    const notGenesis = await readGenesisAnchor(DOC, sources({ [`${GOD}/.well-known/federation-licence.json`]: { status: 200, body: { state: 'licensed', certificate: V.licence } } }).src)
    expect(notGenesis.certificate).toBeNull()
    expect(notGenesis.certificateError).toMatch(/no genesis certificate/)
    const blocked = await readGenesisAnchor(DOC, sources({ [`${GOD}/.well-known/federation-licence.json`]: new TypeError('Failed to fetch') }).src)
    expect(blocked.certificate).toBeNull()
    expect(blocked.certificateError).toMatch(/could not be reached.*Failed to fetch/)
  })
})

describe('the whole check, with the registry-signed licences', () => {
  it('a good chain verifies end to end through the reader; a regulator that publishes a revoked licence does not', async () => {
    const good = await loadLicenceChainFrom(DOC, sources(GENESIS_OK).src, new Date(V.now))
    expect(good.ok).toBe(true)
    const revoked = await loadLicenceChainFrom(DOC, sources({ ...GENESIS_OK, [`${GOD}/.well-known/federation-licences.json`]: { status: 200, body: { jws: V.list_revoked } } }).src, new Date(V.now))
    expect(revoked.ok).toBe(false)
    expect(revoked.reason).toContain('revoked')
  })

  it('a registry that cannot be reached is "not checked", never a pass', async () => {
    const r = await loadLicenceChainFrom(DOC, sources({ [`${GOD}/.well-known/federation-licence.json`]: new TypeError('Failed to fetch') }).src, new Date(V.now))
    expect(r.ok).toBeNull()
    expect(r.steps.find((s) => s.id === 'root')!.ok).toBeNull()
  })

  it('never throws: a source that fails to answer at all is a "not checked" with the reason', async () => {
    const boom = vi.fn(async () => { throw new Error('boom') })
    const r = await loadLicenceChainFrom(DOC, sources({}, { fetchJson: boom }).src, new Date(V.now))
    expect(r.ok).toBeNull()
  })
})
