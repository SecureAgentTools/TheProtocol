/**
 * V0680 80-RC: the Verify door on a registry card's certificate (session-lead's ruling, work room 2026-11-30 02:03Z, point 6).
 *
 * A certificate on a card is checked in the reader's browser exactly as the regulator's own public page checks a pasted one
 * (services/regulator/certificate.checkCertificate): its Ed25519 signature against the key the regulator's licence publishes, the regulator
 * named being the one whose key it is, the regulator's licence verified to the network's genesis, the period, and the regulator's signed
 * withdrawal list. The licence and the list are read from the ISSUING REGULATOR'S OWN ORIGIN (the frame manifest's public origin for its
 * trust domain, else https://<trust domain>), as its public page loads them, never through the registry whose card it is; the genesis's
 * documents come from the genesis's origin (services/regulator/licenceAnchor.loadLicenceChain).
 *
 * The answer has three values, never two: VALID (in force), NOT VALID (the check found a defect: forged, withdrawn, expired, not yet valid, a
 * wrong regulator, a licence that fails, an issuer that holds no regulator role, a text that is no certificate), and CANNOT TELL HERE (a part
 * could not be read or checked in this browser): a check that could not run is never reported as a failure, nor as a pass.
 */
import { whenFrameManifest } from '@/composables/useFrameManifest'
import { checkCertificate, jwsHash, parseJws, readWithdrawalList, type Check, type Verdict } from '@/services/regulator/certificate'
import { fetchJson as directFetch, loadLicenceChain } from '@/services/regulator/licenceAnchor'
import type { LicenceChain } from '@/services/regulator/licenceChain'
import { claimOf, type LicenceDoc } from '@/services/regulator/regulator'
import { LICENCE_PATH, WITHDRAWALS_PATH } from './plate'

export type VerifyAnswer = 'valid' | 'not_valid' | 'cannot_tell'
export type VerifyVerdict = Verdict | 'regulator_unknown' | 'regulator_unreadable' | 'not_a_regulator'

export interface VerifyResult {
  answer: VerifyAnswer
  verdict: VerifyVerdict
  /** the certificate id: the sha256 of its text, as the regulator's checker names it */
  hash: string | null
  checks: Check[]
  /** where the regulator's documents were read */
  origin: string | null
  /** what could not be checked here, when anything */
  unchecked?: string[]
}

export interface VerifyDeps {
  /** the frames the reader's registry knows (itself and its peers), to find a regulator's public origin by its trust domain */
  frames: { trust_domain: string | null; public_url: string | null }[]
  /** one GET of a public document, without credentials */
  fetchJson: (url: string) => Promise<{ status: number; body: any }>
  /** the regulator's licence verified to the network's genesis */
  licenceChain: (licence: LicenceDoc | null) => Promise<LicenceChain>
  now?: Date
}

const NOT_VALID: readonly VerifyVerdict[] = ['withdrawn', 'expired', 'not_yet_valid', 'forged', 'wrong_regulator', 'licence_failed', 'malformed', 'not_a_regulator']

/** The door's answer for a verdict: valid only in force; not valid only for a defect the check found; everything else cannot be told here. */
export function answerOf(verdict: VerifyVerdict): VerifyAnswer {
  if (verdict === 'in_force') return 'valid'
  return NOT_VALID.includes(verdict) ? 'not_valid' : 'cannot_tell'
}

const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const HOST = /^(?=.{4,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/

/** The regulator's own public origin: the one the reader's registry knows for its trust domain, else https://<trust domain>. */
export function regulatorOriginFor(trustDomain: string, frames: VerifyDeps['frames']): string | null {
  const f = frames.find((x) => normTd(x.trust_domain) === normTd(trustDomain))
  if (f?.public_url) {
    try { return new URL(f.public_url).origin } catch { /* the trust domain below */ }
  }
  const td = normTd(trustDomain)
  return HOST.test(td) ? `https://${td}` : null
}

async function readJson(deps: VerifyDeps, url: string): Promise<any | null> {
  try {
    const r = await deps.fetchJson(url)
    return r.status === 200 && r.body && typeof r.body === 'object' ? r.body : null
  } catch {
    return null
  }
}

/** Check one certificate a card publishes, against its issuing regulator's own documents. Never throws. */
export async function verifyCertificate(jws: string, deps: VerifyDeps): Promise<VerifyResult> {
  const text = String(jws ?? '').trim()
  const hash = text ? await jwsHash(text).catch(() => null) : null
  let issuer = ''
  try {
    issuer = String(parseJws(text).payload?.regulator?.trust_domain || '')
  } catch {
    return { answer: 'not_valid', verdict: 'malformed', hash, checks: [{ id: 'format', ok: false }], origin: null }
  }
  const origin = issuer ? regulatorOriginFor(issuer, deps.frames) : null
  if (!origin) return { answer: 'cannot_tell', verdict: 'regulator_unknown', hash, checks: [], origin: null }
  const licence = (await readJson(deps, origin + LICENCE_PATH)) as LicenceDoc | null
  if (!licence) return { answer: 'cannot_tell', verdict: 'regulator_unreadable', hash, checks: [], origin }
  const claim = claimOf(licence)
  if (!claim) return { answer: 'not_valid', verdict: 'not_a_regulator', hash, checks: [{ id: 'regulator', ok: false }], origin }
  const list = await readJson(deps, origin + WITHDRAWALS_PATH)
  const listJws = typeof list?.list === 'string' ? list.list : null
  const [withdrawn, chain] = await Promise.all([readWithdrawalList(listJws, claim.key), deps.licenceChain(licence).catch(() => null)])
  const report = await checkCertificate(text, { key: claim.key, regulatorTrustDomain: claim.trustDomain, withdrawn, licence: chain, now: deps.now })
  return { answer: answerOf(report.verdict), verdict: report.verdict, hash: report.hash ?? hash, checks: report.checks, origin,
    ...(report.unchecked?.length ? { unchecked: report.unchecked } : {}) }
}

/** The door's sources: the frames the reader's registry knows, and plain reads of each document at its own origin. */
export async function directDeps(): Promise<VerifyDeps> {
  const manifest = await whenFrameManifest().catch(() => null)
  const frames = [manifest?.self, ...(manifest?.peers ?? [])].filter(Boolean)
    .map((f: any) => ({ trust_domain: f.trust_domain ?? null, public_url: f.public_url ?? null }))
  return { frames, fetchJson: directFetch, licenceChain: (l) => loadLicenceChain(l) }
}
