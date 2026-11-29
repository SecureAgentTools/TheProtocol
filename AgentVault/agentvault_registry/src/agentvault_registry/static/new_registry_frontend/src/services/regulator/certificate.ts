/**
 * V0674 74-RF1: the browser's own check of a regulatory certificate, and the few functions of the regulator's side that must produce the registry's bytes.
 *
 * A regulatory certificate (services/regulatory_certificates.py) is a compact JWS: {alg: EdDSA, kid: the thumbprint of the regulator's licence key, typ} . the
 * facts as canonical JSON . an Ed25519 signature. The regulator publishes that key (its licence document, /.well-known/federation-licence.json) and a signed list of
 * the certificates it withdrew (/.well-known/regulatory-certificates.json, signed with the same key). So anyone can check a certificate without trusting the
 * frame that shows it, and so can this page, in the browser: nothing pasted is sent anywhere (no fetch, no request: the only reads are the regulator's own
 * public documents, made by the page before anything is pasted).
 *
 * Nothing here guesses. A browser without Ed25519 in WebCrypto answers "unsupported" and the verdict is "cannot be checked here", never "valid" and never "forged".
 * The pure parts (the canonical JSON, the digest, the thumbprint, the hash) are held to the registry's own bytes by regulator.vectors.json.
 */

import type { LicenceChain } from './licenceChain'

export const CERT_KIND = 'tp.regulatory.certificate.v1'
export const CERT_TYP = 'tp-regulatory-certificate+jws'
export const LIST_KIND = 'tp.regulatory.withdrawals.v1'
export const LIST_TYP = 'tp-regulatory-withdrawals+jws'
/** the registry accepts a certificate issued up to this long before its own clock (validate_facts) */
const ISSUED_SKEW_MS = 60_000

export interface Jwk { kty: string; crv: string; x: string }

export class JwsError extends Error {
  constructor(message: string) { super(message); this.name = 'JwsError' }
}

export interface ParsedJws {
  header: Record<string, any>
  payload: Record<string, any>
  /** the exact text the signature covers: base64url(header) + '.' + base64url(payload) */
  signingInput: string
  signature: Uint8Array
}

const isObject = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)

// ── bytes ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

function b64uToBytes(s: string): Uint8Array {
  const std = s.trim().replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(std + '='.repeat((4 - (std.length % 4)) % 4))
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

function bytesToB64u(b: Uint8Array): string {
  let bin = ''
  for (const x of b) bin += String.fromCharCode(x)
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function sha256(data: Uint8Array): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', data as unknown as BufferSource))
}

const hex = (b: Uint8Array): string => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')

// ── what the registry computes, computed the same way ────────────────────────────────────────────────────────────────────────────

/** json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False), as services/regulatory_certificates.canonical writes it. */
export function canonicalJson(v: unknown): string {
  if (v === null || typeof v === 'boolean' || typeof v === 'number' || typeof v === 'string') return JSON.stringify(v)
  if (Array.isArray(v)) return '[' + v.map(canonicalJson).join(',') + ']'
  if (isObject(v)) return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + canonicalJson(v[k])).join(',') + '}'
  return 'null'
}

/** The sha256 an approval card names as its artifact: the facts' canonical JSON (regulatory_certificates.facts_digest). */
export async function factsDigest(facts: unknown): Promise<string> {
  return hex(await sha256(new TextEncoder().encode(canonicalJson(facts))))
}

/** RFC 7638 thumbprint of an Ed25519 JWK (the required members only): what a certificate's `kid` names. */
export async function jwkThumbprint(jwk: Jwk): Promise<string> {
  return bytesToB64u(await sha256(new TextEncoder().encode(canonicalJson({ crv: jwk.crv, kty: jwk.kty, x: jwk.x }))))
}

/** A certificate's id, on the withdrawal list: the sha256 of its text (federation_licence.licence_hash). */
export async function jwsHash(jws: string): Promise<string> {
  return hex(await sha256(new TextEncoder().encode((jws || '').trim())))
}

// ── the JWS ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

export function parseJws(jws: string): ParsedJws {
  if (typeof jws !== 'string') throw new JwsError('not a compact JWS (not a string)')
  const parts = jws.split('.')
  if (parts.length !== 3) throw new JwsError('not a compact JWS')
  let header: unknown
  let payload: unknown
  let signature: Uint8Array
  try {
    const dec = new TextDecoder('utf-8', { fatal: true })
    header = JSON.parse(dec.decode(b64uToBytes(parts[0])))
    payload = JSON.parse(dec.decode(b64uToBytes(parts[1])))
    signature = b64uToBytes(parts[2])
  } catch {
    throw new JwsError('malformed JWS: it could not be decoded')
  }
  if (!isObject(header) || !isObject(payload)) throw new JwsError('JWS header or payload is not an object')
  if (header.alg !== 'EdDSA') throw new JwsError(`unsupported alg ${JSON.stringify(header.alg)}`)
  return { header, payload, signingInput: parts[0] + '.' + parts[1], signature }
}

export type SignatureVerdict = 'valid' | 'invalid' | 'unsupported'

/**
 * Whether the JWS was signed with this key. 'unsupported' only where the browser cannot do Ed25519 at all; a key that is no key, a signature of the wrong shape
 * and a signature that does not verify are all 'invalid'. A `kid` that is not this key's thumbprint is 'invalid' too, as the registry's own verifier has it.
 */
export async function verifyJws(jws: string, jwk: Jwk | null | undefined): Promise<SignatureVerdict> {
  let p: ParsedJws
  try { p = parseJws(jws) } catch { return 'invalid' }
  if (!jwk || jwk.kty !== 'OKP' || jwk.crv !== 'Ed25519' || typeof jwk.x !== 'string' || !jwk.x) return 'invalid'
  try {
    if (p.header.kid && p.header.kid !== await jwkThumbprint(jwk)) return 'invalid'
  } catch { return 'invalid' }
  let key: CryptoKey
  try {
    key = await crypto.subtle.importKey('jwk', { kty: 'OKP', crv: 'Ed25519', x: jwk.x }, { name: 'Ed25519' } as any, false, ['verify'])
  } catch (e: any) {
    // a key the browser reads as malformed is no valid key; anything else (no Ed25519 in this browser) is "cannot be checked here"
    return e && (e.name === 'DataError' || e.name === 'SyntaxError') ? 'invalid' : 'unsupported'
  }
  try {
    const ok = await crypto.subtle.verify({ name: 'Ed25519' } as any, key, p.signature as unknown as BufferSource,
      new TextEncoder().encode(p.signingInput) as unknown as BufferSource)
    return ok ? 'valid' : 'invalid'
  } catch {
    return 'invalid'
  }
}

// ── the withdrawal list ──────────────────────────────────────────────────────────────────────────────────────────────────────────

export interface Withdrawn { hash: string; subject: string; at: string }
export interface WithdrawalList {
  /** verified: signed by the published key; invalid: it does not verify, so nothing on it is believed; unavailable: not read, or the key is missing, or the browser cannot check */
  state: 'verified' | 'invalid' | 'unavailable'
  issuer?: string
  iat?: number
  withdrawn: Withdrawn[]
}

export async function readWithdrawalList(jws: string | null | undefined, jwk: Jwk | null | undefined): Promise<WithdrawalList> {
  if (!jws || !jwk) return { state: 'unavailable', withdrawn: [] }
  let p: ParsedJws
  try { p = parseJws(jws) } catch { return { state: 'invalid', withdrawn: [] } }
  if (p.header.typ !== LIST_TYP || p.payload.kind !== LIST_KIND) return { state: 'invalid', withdrawn: [] }
  const verdict = await verifyJws(jws, jwk)
  if (verdict === 'unsupported') return { state: 'unavailable', withdrawn: [] }
  if (verdict !== 'valid') return { state: 'invalid', withdrawn: [] }
  const rows = Array.isArray(p.payload.withdrawn) ? p.payload.withdrawn : []
  return {
    state: 'verified',
    issuer: typeof p.payload.issuer === 'string' ? p.payload.issuer : undefined,
    iat: typeof p.payload.iat === 'number' ? p.payload.iat : undefined,
    withdrawn: rows.filter(isObject).map((r) => ({ hash: String(r.hash || ''), subject: String(r.subject || ''), at: String(r.at || '') })),
  }
}

// ── checking a pasted certificate ────────────────────────────────────────────────────────────────────────────────────────────────

export interface CertFacts {
  issuer: string | null
  subjectTrustDomain: string | null
  subjectName: string | null
  permittedActions: string[]
  jurisdiction: string | null
  domain: string | null
  issuedAt: string | null
  expiresAt: string | null
  decidedByRole: string | null
  coHosted: boolean | null
  /** V0674 74-DM: the certificate says a demonstration regulator issued it */
  demonstration: boolean
}

export type CheckId = 'format' | 'type' | 'key' | 'signature' | 'regulator' | 'licence' | 'period' | 'withdrawn'
/** ok: true passed, false failed, null could not be checked here */
export interface Check { id: CheckId; ok: boolean | null; detail?: string }

export type Verdict =
  | 'in_force' | 'withdrawn' | 'expired' | 'not_yet_valid' | 'genuine_unchecked'
  | 'forged' | 'wrong_regulator' | 'licence_failed' | 'malformed' | 'unverifiable' | 'empty'

export interface CertificateReport {
  verdict: Verdict
  checks: Check[]
  /** true: the signature verifies with the published key; false: it does not; null: it could not be checked here */
  signed: boolean | null
  hash: string | null
  /** what the certificate SAYS (read from the paste; only to be believed when `signed` is true) */
  facts: CertFacts | null
  withdrawnAt?: string
  /** V0674 74-RF1b: what could not be checked here and so keeps a good certificate from being "in force": the regulator's licence (to the genesis) and/or the withdrawal list */
  unchecked?: CheckId[]
}

export interface CheckContext {
  /** the regulator's published licence-signing key; null when it could not be read */
  key: Jwk | null
  /** the trust domain of the regulator whose page this is; a certificate that names another is not its own */
  regulatorTrustDomain?: string | null
  withdrawn: WithdrawalList | null
  /** V0674 74-RF1b: the regulator's licence verified to the network's genesis (services/regulator/licenceChain). Absent or null: it was not checked, and "in force" cannot be said. */
  licence?: LicenceChain | null
  now?: Date
}

/** The certificate inside whatever was pasted: the bare text, quoted, or the JSON the regulator's own list gives (`{"certificate": "..."}`). */
export function extractCertificate(pasted: string): string {
  const t = (pasted ?? '').trim()
  if (!t) return ''
  if (t.startsWith('{') || t.startsWith('"')) {
    try {
      const v = JSON.parse(t)
      if (typeof v === 'string') return v.trim()
      if (isObject(v) && typeof v.certificate === 'string') return v.certificate.trim()
    } catch { /* not JSON: the text itself */ }
  }
  return t
}

function factsOf(p: Record<string, any>): CertFacts {
  const subject = isObject(p.subject) ? p.subject : {}
  const reg = isObject(p.regulator) ? p.regulator : {}
  const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)
  return {
    issuer: str(reg.trust_domain),
    subjectTrustDomain: str(subject.trust_domain),
    subjectName: str(subject.name),
    permittedActions: Array.isArray(p.permitted_actions) ? p.permitted_actions.filter((a: unknown) => typeof a === 'string') : [],
    jurisdiction: str(p.jurisdiction),
    domain: str(p.domain),
    issuedAt: str(p.issued_at),
    expiresAt: str(p.expires_at),
    decidedByRole: str(p.decided_by_role),
    coHosted: typeof p.co_hosted === 'boolean' ? p.co_hosted : null,
    demonstration: p.demonstration === true,
  }
}

const time = (v: string | null): number | null => {
  const t = v ? Date.parse(v) : NaN
  return Number.isNaN(t) ? null : t
}

const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')

export async function checkCertificate(pasted: string, ctx: CheckContext): Promise<CertificateReport> {
  const text = extractCertificate(pasted)
  if (!text) return { verdict: 'empty', checks: [], signed: null, hash: null, facts: null }
  const now = (ctx.now ?? new Date()).getTime()
  const checks: Check[] = []

  let parsed: ParsedJws
  try {
    parsed = parseJws(text)
  } catch (e: any) {
    return { verdict: 'malformed', checks: [{ id: 'format', ok: false, detail: String(e?.message || e) }], signed: null, hash: null, facts: null }
  }
  checks.push({ id: 'format', ok: true })
  const hash = await jwsHash(text)
  const facts = factsOf(parsed.payload)

  const isCert = parsed.header.typ === CERT_TYP && parsed.payload.kind === CERT_KIND
  checks.push({ id: 'type', ok: isCert, detail: isCert ? undefined : `${String(parsed.header.typ || '')} ${String(parsed.payload.kind || '')}`.trim() })
  if (!isCert) return { verdict: 'malformed', checks, signed: null, hash, facts: null }

  // the key the certificate names, and the signature
  let signed: boolean | null = null
  let keyOk: boolean | null = null
  if (ctx.key) {
    try { keyOk = !parsed.header.kid || parsed.header.kid === await jwkThumbprint(ctx.key) } catch { keyOk = false }
    const v = await verifyJws(text, ctx.key)
    signed = v === 'valid' ? true : v === 'invalid' ? false : null
  }
  checks.push({ id: 'key', ok: keyOk })
  checks.push({ id: 'signature', ok: signed })

  // the regulator named in the facts is the regulator whose key this is
  let regOk: boolean | null = null
  if (ctx.regulatorTrustDomain) regOk = !!facts.issuer && normTd(facts.issuer) === normTd(ctx.regulatorTrustDomain)
  checks.push({ id: 'regulator', ok: regOk })

  // the regulator's own licence, verified to the network's genesis (V0674 74-RF1b): a certificate is only "in force" when whoever signed it is a licensed regulator
  const lic = ctx.licence ?? null
  checks.push({ id: 'licence', ok: lic ? lic.ok : null, detail: lic ? lic.reason : 'the regulator\'s licence to the network\'s genesis was not checked here' })

  // the period
  const issued = time(facts.issuedAt)
  const expires = time(facts.expiresAt)
  let period: Check['ok'] = null
  let periodState: 'ok' | 'expired' | 'not_yet' | 'unreadable' = 'unreadable'
  if (issued !== null && expires !== null) {
    periodState = issued > now + ISSUED_SKEW_MS ? 'not_yet' : expires <= now ? 'expired' : 'ok'
    period = periodState === 'ok'
  }
  checks.push({ id: 'period', ok: period })

  // the withdrawal list
  let withdrawnOk: boolean | null = null
  let withdrawnAt: string | undefined
  if (ctx.withdrawn && ctx.withdrawn.state === 'verified') {
    const hit = ctx.withdrawn.withdrawn.find((w) => w.hash === hash)
    withdrawnOk = !hit
    withdrawnAt = hit?.at
  }
  checks.push({ id: 'withdrawn', ok: withdrawnOk })

  const unchecked = checks.filter((c) => c.ok === null && (c.id === 'licence' || c.id === 'withdrawn')).map((c) => c.id)
  const report = (verdict: Verdict): CertificateReport => ({ verdict, checks, signed, hash, facts, ...(withdrawnAt ? { withdrawnAt } : {}), ...(unchecked.length ? { unchecked } : {}) })
  if (signed === null) return report('unverifiable')
  if (signed === false || keyOk === false) return report('forged')
  if (regOk === false) return report('wrong_regulator')
  if (lic && lic.ok === false) return report('licence_failed')            // whoever signed it is not a licensed regulator: that outranks what is true of the certificate itself
  if (withdrawnOk === false) return report('withdrawn')
  if (periodState === 'expired') return report('expired')
  if (periodState === 'not_yet') return report('not_yet_valid')
  if (periodState === 'unreadable') return report('forged')            // a signed certificate whose dates cannot be read is not one the registry would have issued
  if (withdrawnOk === null || !lic || lic.ok === null) return report('genuine_unchecked')
  return report('in_force')
}
