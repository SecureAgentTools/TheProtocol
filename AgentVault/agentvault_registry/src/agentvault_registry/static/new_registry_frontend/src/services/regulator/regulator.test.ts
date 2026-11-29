import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import V from './regulator.vectors.json'

const h = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: h.post } }))

import {
  RegulatorError, bindingView, canDeliverAgain, canWithdraw, claimOf, deliveryOf, regulatorApi, scopeOf, stateOf, type IssuedCertificate,
} from './regulator'
import { parseJws } from './certificate'

/**
 * V0674 74-RF1: what the Regulator pages read. The claim comes out of the licence's own signed payload (roles.regulator), the certificate's scope out of the
 * registry's own row, and each call says plainly when this registry is no regulator (404) and what a refusal said (its code and its sentence).
 */
const b64u = (s: string): string => btoa(unescape(encodeURIComponent(s))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const jws = (payload: Record<string, unknown>): string => [b64u(JSON.stringify({ alg: 'EdDSA', typ: 'tp-licence+jws' })), b64u(JSON.stringify(payload)), 'AAAA'].join('.')

const ROLE = { kind: 'public_authority', jurisdictions: ['CH', 'DE'], domains: ['financial', 'data_protection'], authority: 'Eidgenössische Aufsicht',
  binding_domain: 'aufsicht.example.ch', binding: { domain: 'aufsicht.example.ch', sha256: 'c'.repeat(64) } }
const LICENCE = { trust_domain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', state: 'licensed', hash: 'd'.repeat(64), issuer: 'genesis.example', plan: 'government',
  expires_at: '2027-06-01T00:00:00+00:00', certificate: jws({ type: 'frame', roles: { regulator: ROLE } }), key: V.jwk }

const row = (over: Partial<IssuedCertificate> = {}): IssuedCertificate => ({
  hash: V.certificate_hash, subject_trust_domain: 'sandbox-alpha.theprotocol.cloud', subject_name: 'Sandbox Alpha', certificate: V.certificate,
  issued_at: '2026-11-20T09:00:00+00:00', expires_at: '2027-02-20T09:00:00+00:00', delivered_at: null, delivery_error: null, withdrawn_at: null, withdrawn_reason: null, ...over,
})

beforeEach(() => { h.get.mockReset(); h.post.mockReset() })
afterEach(() => { vi.unstubAllGlobals() })

describe('the claim', () => {
  it('is read from the licence\'s own signed payload: the authority, its jurisdictions and domains, its binding, the key', () => {
    expect(claimOf(LICENCE)).toEqual({
      trustDomain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', authority: 'Eidgenössische Aufsicht', jurisdictions: ['CH', 'DE'],
      domains: ['financial', 'data_protection'], bindingDomain: 'aufsicht.example.ch', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64),
      licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: V.jwk, demonstration: false,
    })
  })

  it('says demonstration only when the genesis signed the claim as one (V0674 74-DM)', () => {
    const p = parseJws(LICENCE.certificate!).payload
    const demo = { ...LICENCE, certificate: jws({ ...p, roles: { regulator: { ...p.roles.regulator, demonstration: true } } }) }
    expect(claimOf(demo)!.demonstration).toBe(true)
    const odd = { ...LICENCE, certificate: jws({ ...p, roles: { regulator: { ...p.roles.regulator, demonstration: 'yes' } } }) }
    expect(claimOf(odd)!.demonstration).toBe(false)
  })

  it('is null for a frame that carries no regulator role, an unreadable licence and no licence at all', () => {
    expect(claimOf({ ...LICENCE, certificate: jws({ type: 'frame', roles: {} }) })).toBeNull()
    expect(claimOf({ ...LICENCE, certificate: jws({ type: 'frame' }) })).toBeNull()
    expect(claimOf({ ...LICENCE, certificate: 'not a jws' })).toBeNull()
    expect(claimOf({ ...LICENCE, certificate: null })).toBeNull()
    expect(claimOf(null)).toBeNull()
  })

  it('reads the binding: when it is valid until, and whether it names the key that signs certificates', async () => {
    const good = await bindingView({ payload: { licence_key: V.kid, valid_until: '2027-01-01T00:00:00Z' }, key: V.jwk }, V.jwk)
    expect(good).toMatchObject({ validUntil: '2027-01-01T00:00:00Z', namesThisKey: true, authorityKey: V.kid })
    const other = await bindingView({ payload: { licence_key: 'someone-else', valid_until: '2027-01-01T00:00:00Z' } }, V.jwk)
    expect(other!.namesThisKey).toBe(false)
    expect((await bindingView({ payload: { licence_key: V.kid } }, null))!.namesThisKey).toBeNull()
    expect(await bindingView(null, V.jwk)).toBeNull()
  })
})

describe('an issued certificate', () => {
  const now = new Date('2026-12-01T00:00:00Z')

  it('is live, expired or withdrawn, and withdrawn beats expired', () => {
    expect(stateOf(row(), now)).toBe('live')
    expect(stateOf(row({ expires_at: '2026-11-30T00:00:00+00:00' }), now)).toBe('expired')
    expect(stateOf(row({ withdrawn_at: '2026-11-25T00:00:00+00:00' }), now)).toBe('withdrawn')
    expect(stateOf(row({ withdrawn_at: '2026-11-25T00:00:00+00:00', expires_at: '2026-11-30T00:00:00+00:00' }), now)).toBe('withdrawn')
  })

  it('is delivered, failed (with the error) or waiting', () => {
    expect(deliveryOf(row({ delivered_at: '2026-11-20T09:01:00+00:00' }))).toBe('delivered')
    expect(deliveryOf(row({ delivery_error: '502 unreachable: connection refused' }))).toBe('failed')
    expect(deliveryOf(row())).toBe('waiting')
    expect(deliveryOf(row({ delivered_at: '2026-11-20T09:01:00+00:00', delivery_error: 'stale' }))).toBe('delivered')
  })

  it('says what it permits, read from the registry\'s own row', () => {
    expect(scopeOf(row())).toEqual({ actions: ['exchange.listing', 'fiat.lane'], jurisdiction: 'CH', domain: 'financial', decidedByRole: 'owner' })
    expect(scopeOf(row({ certificate: 'garbage' }))).toBeNull()
  })

  it('offers deliver again to a live one and withdraw to any not withdrawn', () => {
    expect(canDeliverAgain(row(), now)).toBe(true)
    expect(canDeliverAgain(row({ withdrawn_at: '2026-11-25T00:00:00+00:00' }), now)).toBe(false)
    expect(canDeliverAgain(row({ expires_at: '2026-11-30T00:00:00+00:00' }), now)).toBe(false)
    expect(canWithdraw(row())).toBe(true)
    expect(canWithdraw(row({ expires_at: '2026-11-30T00:00:00+00:00' }))).toBe(true)
    expect(canWithdraw(row({ withdrawn_at: '2026-11-25T00:00:00+00:00' }))).toBe(false)
  })
})

describe('the calls', () => {
  it('reads the public documents with no credentials, and says "none" for a registry that publishes none', async () => {
    const f = vi.fn()
      .mockResolvedValueOnce({ status: 200, ok: true, json: async () => LICENCE })
      .mockResolvedValueOnce({ status: 404, ok: false, json: async () => ({}) })
      .mockResolvedValueOnce({ status: 200, ok: true, json: async () => ({ list: V.withdrawal_list }) })
      .mockResolvedValueOnce({ status: 409, ok: false, json: async () => ({ code: 'no_role' }) })
    vi.stubGlobal('fetch', f)
    expect(await regulatorApi.licence()).toEqual(LICENCE)
    expect(await regulatorApi.binding()).toBeNull()
    expect(await regulatorApi.withdrawalList()).toBe(V.withdrawal_list)
    expect(await regulatorApi.withdrawalList()).toBeNull()
    expect(f.mock.calls.map((c) => c[0])).toEqual(['/.well-known/federation-licence.json', '/.well-known/theprotocol-regulator.json',
      '/.well-known/regulatory-certificates.json', '/.well-known/regulatory-certificates.json'])
    expect(f.mock.calls.every((c) => c[1].credentials === 'omit')).toBe(true)
  })

  it('a server error on a public document is an error, not "none"', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 503, ok: false, json: async () => ({}) }))
    await expect(regulatorApi.licence()).rejects.toMatchObject({ name: 'RegulatorError', status: 503 })
  })

  it('lists, delivers again and withdraws through the admin routes', async () => {
    h.get.mockResolvedValue({ data: { certificates: [row()] } })
    expect(await regulatorApi.issued()).toEqual([row()])
    expect(h.get).toHaveBeenCalledWith('/admin/regulator/certificates')
    h.post.mockResolvedValue({ data: row({ delivered_at: '2026-12-01T00:00:00+00:00' }) })
    await regulatorApi.deliver(V.certificate_hash)
    expect(h.post).toHaveBeenCalledWith(`/admin/regulator/certificates/${V.certificate_hash}/deliver`)
    await regulatorApi.withdraw(V.certificate_hash, 'the frame was suspended')
    expect(h.post).toHaveBeenLastCalledWith(`/admin/regulator/certificates/${V.certificate_hash}/withdraw`, { reason: 'the frame was suspended' })
  })

  it('carries a refusal as its status, its code and its own sentence', async () => {
    h.get.mockRejectedValue({ response: { status: 404, data: { code: 'not_found', detail: 'Not Found' } } })
    await expect(regulatorApi.issued()).rejects.toMatchObject({ status: 404, code: 'not_found', message: 'Not Found' })
    h.post.mockRejectedValue({ response: { status: 409, data: { code: 'already_withdrawn', detail: 'this certificate was withdrawn already' } } })
    const err = await regulatorApi.withdraw(V.certificate_hash, 'x').catch((e) => e)
    expect(err).toBeInstanceOf(RegulatorError)
    expect(err).toMatchObject({ status: 409, code: 'already_withdrawn', message: 'this certificate was withdrawn already' })
  })

  it('reads a validation refusal (FastAPI\'s list of problems) as a sentence, never as "[object Object]"', async () => {
    h.post.mockRejectedValue({ response: { status: 422, data: { detail: [{ loc: ['body', 'reason'], msg: 'String should have at most 240 characters', type: 'string_too_long' }, { loc: ['body', 'x'], msg: 'Field required' }] } } })
    const err = await regulatorApi.withdraw(V.certificate_hash, 'x').catch((e) => e)
    expect(err).toBeInstanceOf(RegulatorError)
    expect(err.status).toBe(422)
    expect(err.message).toBe('String should have at most 240 characters; Field required')
    expect(err.message).not.toContain('[object')
  })

  it('reads what the administrator stored as the binding, and a frame with none stored', async () => {
    h.get.mockResolvedValue({ data: { stored: true, verifies: true } })
    expect(await regulatorApi.bindingStatus()).toEqual({ stored: true, verifies: true })
    h.get.mockRejectedValue({ response: { status: 404, data: {} } })
    expect(await regulatorApi.bindingStatus()).toEqual({ stored: false })
  })
})
