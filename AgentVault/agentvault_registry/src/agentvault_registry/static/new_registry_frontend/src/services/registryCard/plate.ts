/**
 * V0677 77-KP: the plate a registry card wears (DESIGN_2026-11-25_REGISTRY_CARD.md, Console, "The plate").
 *
 * "Regulated by": the authority, the scope and the end date, drawn ONLY when the certificate verifies in the reader's own
 * browser: its Ed25519 signature against the key the regulator publishes in its own licence, the regulator named being
 * the one whose key it is, the regulator's licence verified to the network's genesis, the certificate inside its period
 * and absent from the regulator's signed withdrawal list (services/regulator/certificate.checkCertificate, verdict
 * in_force). Anything less draws no plate. A demonstration regulator's plate says so. A regulator frame's own card wears
 * "Regulator frame" with the jurisdictions and domains of the role claim in its licence, verified to the genesis.
 * Nothing here says "official": a certificate is the authority's statement, not this console's.
 */
import { checkCertificate, parseJws, readWithdrawalList, type CertificateReport, type Verdict } from '@/services/regulator/certificate'
import { claimOf, type LicenceDoc } from '@/services/regulator/regulator'
import type { LicenceChain } from '@/services/regulator/licenceChain'

export const LICENCE_PATH = '/.well-known/federation-licence.json'
export const WITHDRAWALS_PATH = '/.well-known/regulatory-certificates.json'

export interface PlateDeps {
  /** the frames this registry knows (itself and its peers), to find a regulator's public origin by its trust domain */
  frames: { trust_domain: string | null; public_url: string | null }[]
  /** one GET of a public document, without credentials */
  fetchJson: (url: string) => Promise<{ status: number; body: any }>
  /** a licence verified to the network's genesis (services/regulator/licenceAnchor.loadLicenceChain) */
  licenceChain: (licence: LicenceDoc | null) => Promise<LicenceChain>
  now?: Date
}

export interface RegulatedPlate {
  kind: 'regulated'
  authority: string
  regulator: string
  regulatorTrustDomain: string
  jurisdiction: string | null
  domain: string | null
  expiresAt: string | null
  demonstration: boolean
}

/** V0680 80-MP: one header line per regulator, however many of its certificates verified: its scopes once each, in the order its
 *  certificates came; DEMONSTRATION when any of them is one; the end as the last of their ends; and how many certificates it stands
 *  for. The plates themselves stay one per certificate (the jurisdiction profile reads each against its act). */
export interface RegulatorLine {
  authority: string
  regulatorTrustDomain: string
  scopes: string[]
  expiresAt: string | null
  demonstration: boolean
  certificates: number
}

export function regulatorLines(plates: RegulatedPlate[]): RegulatorLine[] {
  const lines: RegulatorLine[] = []
  const byKey = new Map<string, RegulatorLine>()
  for (const p of plates) {
    const key = normTd(p.regulatorTrustDomain) || `authority:${p.authority}`
    let line = byKey.get(key)
    if (!line) {
      line = { authority: p.authority, regulatorTrustDomain: normTd(p.regulatorTrustDomain), scopes: [], expiresAt: null, demonstration: false, certificates: 0 }
      byKey.set(key, line)
      lines.push(line)
    }
    const scope = [p.jurisdiction, p.domain].filter(Boolean).join(' · ')
    if (scope && !line.scopes.includes(scope)) line.scopes.push(scope)
    if (p.expiresAt && (!line.expiresAt || Date.parse(p.expiresAt) > Date.parse(line.expiresAt))) line.expiresAt = p.expiresAt
    line.demonstration = line.demonstration || p.demonstration
    line.certificates += 1
  }
  return lines
}

export interface RegulatorFramePlate {
  kind: 'regulator_frame'
  authority: string
  jurisdictions: string[]
  domains: string[]
  demonstration: boolean
}

export interface PlateResult {
  plate: RegulatedPlate | null
  /** why there is no plate, for a quiet note: the checker's verdict, or what could not be read */
  verdict: Verdict | 'regulator_unknown' | 'regulator_unreadable' | 'not_a_regulator'
}

const normTd = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')
const originOf = (u: string | null | undefined): string | null => {
  if (!u) return null
  try { return new URL(u).origin } catch { return null }
}

function regulatorOrigin(trustDomain: string, frames: PlateDeps['frames']): string | null {
  const f = frames.find((x) => normTd(x.trust_domain) === normTd(trustDomain))
  return originOf(f?.public_url)
}

async function readLicence(origin: string, deps: PlateDeps): Promise<LicenceDoc | null> {
  try {
    const r = await deps.fetchJson(origin + LICENCE_PATH)
    return r.status === 200 && r.body && typeof r.body === 'object' ? (r.body as LicenceDoc) : null
  } catch { return null }
}

/** The plate of one certificate a card publishes, or no plate and the reason. */
export async function certificatePlate(jws: unknown, deps: PlateDeps): Promise<PlateResult> {
  if (typeof jws !== 'string') return { plate: null, verdict: 'malformed' }
  let issuer = ''
  try {
    const reg = parseJws(jws).payload?.regulator
    issuer = typeof reg?.trust_domain === 'string' ? reg.trust_domain : ''
  } catch { return { plate: null, verdict: 'malformed' } }
  const origin = issuer ? regulatorOrigin(issuer, deps.frames) : null
  if (!origin) return { plate: null, verdict: 'regulator_unknown' }
  const licence = await readLicence(origin, deps)
  const claim = claimOf(licence)
  if (!licence || !claim) return { plate: null, verdict: licence ? 'not_a_regulator' : 'regulator_unreadable' }
  let listJws: string | null = null
  try {
    const r = await deps.fetchJson(origin + WITHDRAWALS_PATH)
    listJws = r.status === 200 && typeof r.body?.list === 'string' ? r.body.list : null
  } catch { listJws = null }
  const [withdrawn, chain] = await Promise.all([readWithdrawalList(listJws, claim.key), deps.licenceChain(licence).catch(() => null)])
  const report: CertificateReport = await checkCertificate(jws, {
    key: claim.key, regulatorTrustDomain: claim.trustDomain, withdrawn, licence: chain, now: deps.now,
  })
  if (report.verdict !== 'in_force' || report.signed !== true || !report.facts) return { plate: null, verdict: report.verdict }
  return {
    verdict: 'in_force',
    plate: {
      kind: 'regulated',
      authority: claim.authority || claim.name,
      regulator: claim.name,
      regulatorTrustDomain: claim.trustDomain,
      jurisdiction: report.facts.jurisdiction,
      domain: report.facts.domain,
      expiresAt: report.facts.expiresAt,
      demonstration: report.facts.demonstration || claim.demonstration,
    },
  }
}

/** Every plate a card's certificates earn, each checked on its own. */
export async function cardPlates(card: unknown, deps: PlateDeps): Promise<PlateResult[]> {
  const list = (card as any)?.compliance?.regulatory_certificates
  if (!Array.isArray(list)) return []
  return Promise.all(list.map((j: unknown) => certificatePlate(j, deps)))
}

/** A regulator frame's own plate: the role claim in its licence, drawn only when that licence verifies to the genesis. */
export async function regulatorFramePlate(card: unknown, deps: PlateDeps): Promise<RegulatorFramePlate | null> {
  const origin = originOf((card as any)?.identity?.public_url)
  if (!origin) return null
  const licence = await readLicence(origin, deps)
  const claim = claimOf(licence)
  if (!claim) return null
  const chain = await deps.licenceChain(licence).catch(() => null)
  if (!chain || chain.ok !== true) return null
  return { kind: 'regulator_frame', authority: claim.authority || claim.name, jurisdictions: claim.jurisdictions, domains: claim.domains, demonstration: claim.demonstration }
}
