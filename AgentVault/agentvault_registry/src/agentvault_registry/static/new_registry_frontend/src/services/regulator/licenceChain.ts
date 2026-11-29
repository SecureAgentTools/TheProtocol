/**
 * V0674 74-RF1b: the regulator's licence, verified in the browser to the network's genesis, the way the registry's own verifier does it
 * (services/federation_licence.py: verify_root, evaluate, verify_list; the same checks in the same order, and the same words for a state).
 *
 *   genesis   self-signed by the network's root; its sha256 is the network's pin
 *   frame     signed by the genesis; carries the frame's own licence-signing public key (`key`) and, for a regulator, `roles.regulator`
 *   list      the genesis's signed list of every licence it issued: the revocation source
 *
 * THE ANCHOR IS NOT THE REGULATOR'S TO SUPPLY. It is (1) the genesis trust domain the SERVING registry's own verifier is configured with
 * (FEDERATION_GENESIS_TRUST_DOMAIN, published in its public config), (2) the genesis certificate and (3) the signed list that the GENESIS REGISTRY
 * publishes itself, read from its own origin (what the registry's sync cycle reads: GET /.well-known/federation-licence.json of the genesis peer), and
 * (4) the pin when one is set (FEDERATION_GENESIS_CERT_HASH). The `chain` the regulator's own licence document carries is only cross-checked against it.
 * What the browser cannot establish it does not claim: a step that could not be checked says so, with the reason, and is never a pass.
 *
 * Pure: takes the documents and the clock, makes no request (services/regulator/licenceAnchor.ts reads them).
 */
import { jwkThumbprint, jwsHash, parseJws, verifyJws, type Jwk, type ParsedJws } from './certificate'
import type { LicenceDoc } from './regulator'

export const LICENCE_KIND = 'tp.federation.licence.v1'
export const FED_LIST_KIND = 'tp.federation.licence-list.v1'
const SKEW_MS = 300_000                                              // the registry's own tolerance for a licence "issued in the future"

/** What was read from where the registry's own verifier reads the genesis (see the header). */
export interface GenesisAnchor {
  /** the genesis trust domain the serving registry's verifier is configured with; null when its public config does not say */
  trustDomain: string | null
  /** FEDERATION_GENESIS_CERT_HASH, when pinned */
  pin: string | null
  /** the certificate the genesis registry itself publishes (its own licence document, state genesis); null when it could not be read */
  certificate: string | null
  certificateError?: string
  /** the genesis's signed list of the licences it issued (a compact JWS); null when it could not be read */
  list: string | null
  listError?: string
}

export type StepId = 'licence' | 'root' | 'agree' | 'signature' | 'dates' | 'role' | 'revocation'
export interface LicenceStep { id: StepId; ok: boolean | null; detail?: string }

export interface LicenceChain {
  /** true: every step passed; false: one failed; null: none failed but one could not be checked here */
  ok: boolean | null
  /** one sentence: the first failure, else the first step that could not be checked, else what verified */
  reason: string
  steps: LicenceStep[]
  genesis: { trustDomain: string; certificateHash: string } | null
  licenceHash: string | null
  /** the licence-signing key the genesis-signed licence itself carries (what certificates must be checked with); null when it carries none */
  signedKey: Jwk | null
}

/** A result for a check that could not run at all: "not checked", with the reason. Never a pass. */
export const notChecked = (reason: string): LicenceChain => ({ ok: null, reason, steps: [], genesis: null, licenceHash: null, signedKey: null })

interface Cert { jws: string; parsed: ParsedJws; payload: Record<string, any>; hash: string }

const isObj = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)
const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const str = (v: unknown): string => (typeof v === 'string' ? v : '')

/** A licence certificate parsed, never verified (federation_licence.load_cert): or why it is not one. */
async function readCert(jws: string): Promise<Cert | string> {
  let parsed: ParsedJws
  try { parsed = parseJws(jws.trim()) } catch (e: any) { return String(e?.message || 'not a signed document') }
  if (parsed.payload.kind !== LICENCE_KIND) return `not a licence certificate (kind ${JSON.stringify(parsed.payload.kind ?? null)})`
  if (!['genesis', 'frame', 'operator'].includes(parsed.payload.type)) return `unknown licence type ${JSON.stringify(parsed.payload.type ?? null)}`
  return { jws: jws.trim(), parsed, payload: parsed.payload, hash: await jwsHash(jws) }
}

const subTd = (c: Cert): string => normTd(c.payload.sub?.trust_domain)
const issTd = (c: Cert): string => normTd(c.payload.iss?.trust_domain)
const keyOf = (c: Cert): Jwk | null => (isObj(c.payload.key) ? (c.payload.key as Jwk) : null)

export async function checkLicenceChain(licence: LicenceDoc | null, anchor: GenesisAnchor, now: Date = new Date()): Promise<LicenceChain> {
  const steps: LicenceStep[] = []
  const done = (id: StepId, ok: boolean | null, detail?: string) => { steps.push({ id, ok, ...(detail ? { detail } : {}) }) }
  const result = (genesis: LicenceChain['genesis'], licenceHash: string | null, signedKey: Jwk | null): LicenceChain => {
    const bad = steps.find((s) => s.ok === false)
    const open = steps.find((s) => s.ok === null)
    const ok = bad ? false : open ? null : true
    const reason = bad?.detail || open?.detail || (genesis ? `signed by ${genesis.trustDomain}, active on its list` : 'verified')
    return { ok, reason, steps, genesis, licenceHash, signedKey }
  }
  const nowMs = now.getTime()

  // 1. the licence the regulator publishes: a licence certificate, for this frame
  let cert: Cert | null = null
  if (!licence || !licence.certificate) {
    done('licence', false, 'the regulator publishes no licence certificate')
  } else {
    const c = await readCert(licence.certificate)
    if (typeof c === 'string') done('licence', false, `the regulator's licence is unreadable: ${c}`)
    else if (!['frame', 'genesis'].includes(c.payload.type)) done('licence', false, `a ${c.payload.type} certificate is not a network licence`)
    else if (licence.trust_domain && subTd(c) !== normTd(licence.trust_domain)) done('licence', false, `the licence names ${subTd(c) || '(nothing)'}, the regulator is ${normTd(licence.trust_domain)}`)
    else { cert = c; done('licence', true) }
  }

  // 2. the root: the genesis certificate the genesis registry itself publishes, for the genesis the serving registry is configured with
  let root: Cert | null = null
  let rootKey: Jwk | null = null
  const gtd = anchor.trustDomain ? normTd(anchor.trustDomain) : ''
  if (!gtd) {
    const named = normTd(licence?.network) || normTd(cert?.payload.network)
    done('root', null, `this registry does not say which genesis to trust (its verifier names none in its public config)${named ? `; the regulator's own licence names ${named}, which is not an anchor` : ''}`)
  } else if (!anchor.certificate) {
    done('root', null, anchor.certificateError || `the genesis certificate of ${gtd} could not be read`)
  } else {
    const c = await readCert(anchor.certificate)
    const pin = (anchor.pin || '').trim().toLowerCase()
    if (typeof c === 'string') done('root', false, `the genesis certificate is unreadable: ${c}`)
    else if (c.payload.type !== 'genesis') done('root', false, `the root is a ${c.payload.type} certificate, not a genesis`)
    else if (subTd(c) !== gtd || issTd(c) !== gtd) done('root', false, `the root names ${subTd(c) || '(nothing)'}, the network's genesis is ${gtd}`)
    else if (pin && c.hash !== pin) done('root', false, 'the genesis certificate does not match the pinned hash (FEDERATION_GENESIS_CERT_HASH)')
    else if (!keyOf(c)) done('root', false, 'the genesis certificate carries no key')
    else {
      const self = await verifyJws(c.jws, keyOf(c))
      if (self === 'invalid') done('root', false, 'the genesis certificate\'s self-signature does not verify')
      else if (self === 'unsupported') done('root', null, 'this browser cannot verify Ed25519 signatures, so the genesis could not be checked')
      else { root = c; rootKey = keyOf(c); done('root', true, pin ? 'matches the pinned hash' : 'as the genesis registry itself publishes it (no pin is set)') }
    }
  }
  const needRoot = (id: StepId): boolean => {
    if (root) return false
    done(id, null, 'needs the genesis certificate, which could not be established')
    return true
  }

  // 3. the chain the regulator publishes names the same root (it is never the anchor, only checked against it)
  if (!needRoot('agree')) {
    const offered: string[] = Array.isArray(licence?.chain) ? licence.chain.filter((x): x is string => typeof x === 'string') : []
    let other: string | null = null
    for (const j of offered) {
      const c = await readCert(j)
      if (typeof c !== 'string' && c.payload.type === 'genesis' && c.hash !== root!.hash) other = c.hash
    }
    if (other) done('agree', false, `the chain this regulator publishes names another genesis certificate (${other.slice(0, 12)}…) than the genesis publishes (${root!.hash.slice(0, 12)}…)`)
    else done('agree', true, offered.length ? undefined : 'the regulator publishes no chain to compare')
  }

  // 4. the genesis signed it: issued by the genesis, signature verifies with the root's key
  if (!cert) done('signature', null, 'needs the regulator\'s licence, which could not be read')
  else if (!needRoot('signature')) {
    if (cert.payload.type === 'genesis') {
      if (cert.hash === root!.hash) done('signature', true, 'the regulator is the genesis itself')
      else done('signature', false, 'a second genesis certificate: only the network\'s pinned root is a genesis')
    } else if (issTd(cert) !== subTd(root!) || (str(cert.payload.iss?.licence) && str(cert.payload.iss.licence).toLowerCase() !== root!.hash)) {
      done('signature', false, `issued by ${issTd(cert) || '(nothing)'}, not by the network's genesis`)
    } else {
      const v = await verifyJws(cert.jws, rootKey)
      if (v === 'valid') done('signature', true)
      else if (v === 'unsupported') done('signature', null, 'this browser cannot verify Ed25519 signatures, so the licence signature could not be checked')
      else done('signature', false, 'the genesis signature on the licence does not verify')
    }
  }

  // 5. its dates (federation_licence._temporal)
  if (!cert) done('dates', null, 'needs the regulator\'s licence, which could not be read')
  else {
    const iat = typeof cert.payload.iat === 'number' ? cert.payload.iat * 1000 : null
    const exp = typeof cert.payload.exp === 'number' ? cert.payload.exp * 1000 : null
    if (iat !== null && iat > nowMs + SKEW_MS) done('dates', false, 'the licence is not valid yet (issued in the future)')
    else if (exp !== null && exp <= nowMs) done('dates', false, 'the licence has expired')
    else done('dates', true)
  }

  // 6. it carries the regulator role, and the key the certificates are checked with is the key the genesis-signed licence carries
  let signedKey: Jwk | null = null
  if (!cert) done('role', null, 'needs the regulator\'s licence, which could not be read')
  else {
    signedKey = keyOf(cert)
    const role = isObj(cert.payload.roles) ? cert.payload.roles.regulator : null
    if (!isObj(role)) done('role', false, 'the licence carries no regulator role')
    else if (!signedKey) done('role', false, 'the licence carries no licence-signing key')
    else if (!licence?.key) done('role', false, 'the regulator publishes no licence key to check its certificates with')
    else {
      let same = false
      try { same = (await jwkThumbprint(signedKey)) === (await jwkThumbprint(licence.key)) } catch { same = false }
      if (same) done('role', true)
      else done('role', false, 'the key this page checks certificates with is not the key the genesis-signed licence carries')
    }
  }

  // 7. revocation: the genesis's signed list (federation_licence.verify_list and the states it maps)
  if (!needRoot('revocation')) {
    if (!anchor.list) done('revocation', null, anchor.listError || `the genesis's list of its licences could not be read`)
    else if (!cert) done('revocation', null, 'needs the regulator\'s licence, which could not be read')
    else {
      let parsed: ParsedJws | null = null
      try { parsed = parseJws(anchor.list.trim()) } catch { parsed = null }
      if (!parsed) done('revocation', false, 'the genesis\'s list is unreadable')
      else if (parsed.payload.kind !== FED_LIST_KIND) done('revocation', false, `not a licence list (kind ${JSON.stringify(parsed.payload.kind ?? null)})`)
      else if (normTd(parsed.payload.issuer?.trust_domain) !== subTd(root!)) done('revocation', false, 'the list names another issuer than the genesis')
      else {
        const v = await verifyJws(anchor.list.trim(), rootKey)
        if (v === 'unsupported') done('revocation', null, 'this browser cannot verify Ed25519 signatures, so the genesis\'s list could not be checked')
        else if (v !== 'valid') done('revocation', false, 'the genesis\'s list signature does not verify')
        else {
          const hit = (Array.isArray(parsed.payload.licences) ? parsed.payload.licences : []).find((x: any) => isObj(x) && str(x.hash).toLowerCase() === cert!.hash)
          const state = hit ? str(hit.state) : ''
          if (!hit) done('revocation', null, 'the genesis\'s list does not name this licence, so whether it is revoked could not be checked')
          else if (state === 'active') done('revocation', true, 'active on the genesis\'s list')
          else if (['revoked', 'superseded', 'suspended', 'expired'].includes(state)) {
            done('revocation', false, `the genesis's list says ${state}${state === 'superseded' ? ' (a newer licence replaced it)' : ''}`)
          } else done('revocation', null, `the genesis's list gives a state this page does not know (${JSON.stringify(state)})`)
        }
      }
    }
  }

  return result(root ? { trustDomain: subTd(root), certificateHash: root.hash } : null, cert ? cert.hash : null, signedKey)
}
