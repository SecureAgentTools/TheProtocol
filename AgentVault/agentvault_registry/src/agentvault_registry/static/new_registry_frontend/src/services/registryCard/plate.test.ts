// V0677 77-KP: a plate is drawn only from a certificate that verifies in this browser (DESIGN_2026-11-25_REGISTRY_CARD.md, What proves each part done:
// "a demonstration certificate reads DEMONSTRATION; one byte changed, or a withdrawal, and no plate is drawn"). The certificate, the key and the lists are
// the registry's own signed vectors (services/regulator/regulator.vectors.json).
import { describe, expect, it } from 'vitest'
import V from '@/services/regulator/regulator.vectors.json'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import { readWithdrawalList, jwsHash, type Jwk } from '@/services/regulator/certificate'
import { certificatePlate, regulatorFramePlate, cardPlates, LICENCE_PATH, WITHDRAWALS_PATH, type PlateDeps } from './plate'

const KEY = V.jwk as Jwk
const NOW = new Date('2026-12-01T12:00:00Z')                       // inside the vector certificate's period
const ISSUER = (V.facts as any).regulator.trust_domain as string
const ORIGIN = 'https://regulator.example.test'
const CHAIN = (ok: boolean | null): LicenceChain => ({ ok, reason: 'a reason', steps: [], genesis: null, licenceHash: null, signedKey: null })
const b64u = (o: unknown) => btoa(JSON.stringify(o)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
/** a licence document carrying a regulator role claim (its chain to the genesis is the stubbed licenceChain's verdict) */
function licence(role: Record<string, unknown>) {
  return {
    trust_domain: ISSUER, name: 'Sample Regulator', state: 'active', key: KEY,
    certificate: `${b64u({ alg: 'EdDSA', typ: 'tp-federation-licence+jws' })}.${b64u({ roles: { regulator: role } })}.c2ln`,
  }
}
const ROLE = { authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'] }

function deps(o: { list?: string | null, role?: Record<string, unknown> | null, chain?: boolean | null, frames?: PlateDeps['frames'] } = {}): PlateDeps {
  const lic = o.role === null ? { trust_domain: ISSUER, name: 'x', key: KEY } : licence(o.role ?? ROLE)
  return {
    frames: o.frames ?? [{ trust_domain: ISSUER, public_url: ORIGIN + '/' }],
    fetchJson: async (url: string) => {
      if (url === ORIGIN + LICENCE_PATH) return { status: 200, body: lic }
      if (url === ORIGIN + WITHDRAWALS_PATH) return o.list === null ? { status: 404, body: null } : { status: 200, body: { list: o.list ?? V.empty_list } }
      return { status: 404, body: null }
    },
    licenceChain: async () => CHAIN(o.chain === undefined ? true : o.chain),
    now: NOW,
  }
}

describe('the plate of a certificate on a card', () => {
  it('a certificate in force draws a plate naming the authority, the scope and the end date', async () => {
    const r = await certificatePlate(V.certificate, deps())
    expect(r.verdict).toBe('in_force')
    expect(r.plate).toMatchObject({ kind: 'regulated', authority: 'Sample Authority', jurisdiction: (V.facts as any).jurisdiction, demonstration: false })
    expect(r.plate!.expiresAt).toBe((V.facts as any).expires_at)
  })

  it('a demonstration regulator\'s plate says so', async () => {
    const r = await certificatePlate(V.certificate, deps({ role: { ...ROLE, demonstration: true } }))
    expect(r.plate?.demonstration).toBe(true)
  })

  it('one byte changed in the signature: no plate', async () => {
    const [h, p, s] = V.certificate.split('.')
    const flipped = s[0] === 'A' ? 'B' + s.slice(1) : 'A' + s.slice(1)
    const r = await certificatePlate([h, p, flipped].join('.'), deps())
    expect(r.plate).toBeNull()
    expect(r.verdict).toBe('forged')
  })

  it('a withdrawn certificate: no plate', async () => {
    const listed = (await readWithdrawalList(V.withdrawal_list, KEY)).withdrawn.map((w) => w.hash)
    let withdrawn = 0
    for (const c of [V.certificate, V.certificate_other]) {
      if (!listed.includes(await jwsHash(c))) continue
      const r = await certificatePlate(c, deps({ list: V.withdrawal_list }))
      expect(r.plate).toBeNull()
      expect(r.verdict).toBe('withdrawn')
      withdrawn += 1
    }
    expect(withdrawn).toBeGreaterThan(0)
  })

  it('a regulator whose licence does not verify to the genesis, or whose list cannot be read: no plate', async () => {
    expect((await certificatePlate(V.certificate, deps({ chain: false }))).plate).toBeNull()
    expect((await certificatePlate(V.certificate, deps({ chain: null }))).plate).toBeNull()
    expect((await certificatePlate(V.certificate, deps({ list: null }))).plate).toBeNull()
  })

  it('a regulator this registry does not know, or a frame that is no regulator: no plate, and the reason', async () => {
    expect((await certificatePlate(V.certificate, deps({ frames: [] }))).verdict).toBe('regulator_unknown')
    expect((await certificatePlate(V.certificate, deps({ role: null }))).verdict).toBe('not_a_regulator')
    expect((await certificatePlate('garbage', deps())).verdict).toBe('malformed')
  })

  it('a card\'s certificates are each checked on their own', async () => {
    const r = await cardPlates({ compliance: { regulatory_certificates: [V.certificate, 'garbage'] } }, deps())
    expect(r.map((x) => !!x.plate)).toEqual([true, false])
    expect(await cardPlates({}, deps())).toEqual([])
  })
})

describe('a regulator frame\'s own plate', () => {
  const card = { identity: { public_url: ORIGIN } }
  it('wears its role claim when its licence verifies to the genesis', async () => {
    expect(await regulatorFramePlate(card, deps())).toEqual({ kind: 'regulator_frame', authority: 'Sample Authority', jurisdictions: ['CH'], domains: ['payments'], demonstration: false })
  })
  it('wears nothing when it does not, or when it holds no claim', async () => {
    expect(await regulatorFramePlate(card, deps({ chain: false }))).toBeNull()
    expect(await regulatorFramePlate(card, deps({ role: null }))).toBeNull()
    expect(await regulatorFramePlate({}, deps())).toBeNull()
  })
})
