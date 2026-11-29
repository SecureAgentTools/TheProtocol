/**
 * V0674 74-RF1: the Regulator in the console. What a regulator frame publishes (public), what its administrator does (admin_platform), and the pure reading of both.
 *
 * Public, no sign-in (anyone may check a regulator without trusting the frame that shows it):
 *   /.well-known/federation-licence.json        its licence: the signed JWS carrying the role claim (jurisdictions, domains, the authority, its binding) and the licence key
 *   /.well-known/theprotocol-regulator.json     the authority's own signed binding of the frame (404 when none is stored)
 *   /.well-known/regulatory-certificates.json   the signed list of the certificates it withdrew
 * Admin (routers/regulatory_certificates.py, admin_platform): the certificates it issued, deliver again, withdraw; issuing is the regulator's AGENT's act on a decided approval.
 * A frame that is no regulator answers 404 on the admin routes and publishes no list: the pages say so, they never draw an empty regulator.
 */
import { apiClient } from '@/services/api/client'
import { jwkThumbprint, parseJws, type Jwk } from './certificate'

// ── what a regulator publishes ──────────────────────────────────────────────────────────────────────────────────────────────────

export interface LicenceDoc {
  trust_domain: string
  name?: string
  state?: string
  hash?: string | null
  issuer?: string | null
  plan?: string | null
  expires_at?: string | null
  /** the licence itself: a compact JWS signed by the network's genesis, carrying the role claim */
  certificate?: string | null
  /** the frame's licence-signing public key: the key a certificate it issues is signed with */
  key?: Jwk | null
  /** the genesis trust domain the licence names: what the REGULATOR says, never an anchor (V0674 74-RF1b) */
  network?: string | null
  /** the certificates the regulator publishes behind its licence (the genesis's): cross-checked against the genesis's own copy, never trusted alone */
  chain?: string[] | null
}

export interface RegulatorClaim {
  trustDomain: string
  name: string
  authority: string
  jurisdictions: string[]
  domains: string[]
  bindingDomain: string | null
  bindingSha256: string | null
  licenceHash: string | null
  licenceState: string
  licenceExpiresAt: string | null
  key: Jwk | null
  /** V0674 74-DM: the genesis signed this claim as a demonstration regulator (it covers no regulated act on production) */
  demonstration: boolean
}

/**
 * The regulator claim a licence document carries, read from the licence's own signed payload (roles.regulator), or null when it carries none (a frame that is
 * no regulator). The licence's chain to the genesis is what certified frames check; this page reads the claim and does not claim to have checked the chain.
 */
export function claimOf(doc: LicenceDoc | null | undefined): RegulatorClaim | null {
  if (!doc || !doc.certificate) return null
  let payload: Record<string, any>
  try { payload = parseJws(doc.certificate).payload } catch { return null }
  const role = payload.roles && typeof payload.roles === 'object' ? payload.roles.regulator : null
  if (!role || typeof role !== 'object') return null
  const list = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [])
  const binding = role.binding && typeof role.binding === 'object' ? role.binding : {}
  return {
    trustDomain: String(doc.trust_domain || ''),
    name: String(doc.name || doc.trust_domain || ''),
    authority: String(role.authority || ''),
    jurisdictions: list(role.jurisdictions),
    domains: list(role.domains),
    bindingDomain: typeof binding.domain === 'string' ? binding.domain : (typeof role.binding_domain === 'string' ? role.binding_domain : null),
    bindingSha256: typeof binding.sha256 === 'string' ? binding.sha256 : null,
    licenceHash: doc.hash ?? null,
    licenceState: String(doc.state || 'unknown'),
    licenceExpiresAt: doc.expires_at ?? null,
    key: doc.key ?? null,
    demonstration: role.demonstration === true,
  }
}

export interface BindingDoc {
  payload?: { kind?: string; trust_domain?: string; licence_key?: string; valid_until?: string }
  key?: Jwk
  signature?: { kid?: string; value?: string }
}

export interface BindingView {
  validUntil: string | null
  /** the binding names the key that signs certificates (its licence_key is that key's thumbprint); null when either is missing */
  namesThisKey: boolean | null
  /** the authority's key that signed the binding, by thumbprint */
  authorityKey: string | null
}

export async function bindingView(doc: BindingDoc | null | undefined, key: Jwk | null | undefined): Promise<BindingView | null> {
  if (!doc || !doc.payload) return null
  let namesThisKey: boolean | null = null
  if (key && doc.payload.licence_key) {
    try { namesThisKey = doc.payload.licence_key === await jwkThumbprint(key) } catch { namesThisKey = false }
  }
  let authorityKey: string | null = null
  if (doc.key) { try { authorityKey = await jwkThumbprint(doc.key) } catch { authorityKey = null } }
  return { validUntil: doc.payload.valid_until ?? null, namesThisKey, authorityKey }
}

// ── the certificates this regulator issued ────────────────────────────────────────────────────────────────────────────────────

export interface IssuedCertificate {
  hash: string
  subject_trust_domain: string
  subject_name: string | null
  certificate: string
  issued_at: string
  expires_at: string
  delivered_at: string | null
  delivery_error: string | null
  withdrawn_at: string | null
  withdrawn_reason: string | null
  /** V0674 74-DM: issued by a demonstration regulator (the registry's own row) */
  demonstration?: boolean
}

export type CertState = 'live' | 'withdrawn' | 'expired'
export type DeliveryState = 'delivered' | 'failed' | 'waiting'

/** withdrawn beats expired beats live: a withdrawn certificate is withdrawn whatever its dates say. */
export function stateOf(c: Pick<IssuedCertificate, 'withdrawn_at' | 'expires_at'>, now: Date = new Date()): CertState {
  if (c.withdrawn_at) return 'withdrawn'
  const e = Date.parse(c.expires_at)
  return !Number.isNaN(e) && e <= now.getTime() ? 'expired' : 'live'
}

/** delivered: the certified frame took it; failed: it did not (the error says why; deliver again); waiting: no delivery was recorded yet. */
export function deliveryOf(c: Pick<IssuedCertificate, 'delivered_at' | 'delivery_error'>): DeliveryState {
  if (c.delivered_at) return 'delivered'
  return c.delivery_error ? 'failed' : 'waiting'
}

/** What the certificate permits, read from the registry's own row (it signed it): the actions, the jurisdiction and the domain; null when the text is unreadable. */
export function scopeOf(c: Pick<IssuedCertificate, 'certificate'>): { actions: string[]; jurisdiction: string | null; domain: string | null; decidedByRole: string | null } | null {
  try {
    const p = parseJws(c.certificate).payload
    return {
      actions: Array.isArray(p.permitted_actions) ? p.permitted_actions.filter((a: unknown): a is string => typeof a === 'string') : [],
      jurisdiction: typeof p.jurisdiction === 'string' ? p.jurisdiction : null,
      domain: typeof p.domain === 'string' ? p.domain : null,
      decidedByRole: typeof p.decided_by_role === 'string' ? p.decided_by_role : null,
    }
  } catch { return null }
}

/** A certificate may be delivered again while it stands (live): a withdrawn one is refused by the registry, an expired one has nothing to deliver. */
export const canDeliverAgain = (c: IssuedCertificate, now: Date = new Date()): boolean => stateOf(c, now) === 'live'
/** Withdrawing is open to anything not withdrawn yet (an expired one may still be put on the list). */
export const canWithdraw = (c: IssuedCertificate): boolean => !c.withdrawn_at

// ── the calls ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

export class RegulatorError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) { super(message); this.name = 'RegulatorError'; this.status = status; this.code = code }
}

/** A refusal's sentence: the registry's `detail` when it is one, FastAPI's list of validation problems joined into one, else its message. */
function sentenceOf(body: any, e: any): string {
  const d = body?.detail
  if (typeof d === 'string' && d) return d
  if (Array.isArray(d)) {
    const msgs = d.map((x) => (typeof x === 'string' ? x : String(x?.msg || ''))).filter(Boolean)
    if (msgs.length) return msgs.join('; ')
  }
  return String(body?.message || e?.message || 'the request failed')
}

function failed(e: any): never {
  const r = e?.response
  throw new RegulatorError(Number(r?.status) || 0, String(r?.data?.code || ''), sentenceOf(r?.data, e))
}

/** A public document of the regulator: its JSON, or null when this registry does not publish it (404) or a regulator frame has nothing to say (409). */
async function publicJson(path: string): Promise<any | null> {
  const r = await fetch(path, { headers: { Accept: 'application/json' }, credentials: 'omit' })
  if (r.status === 404 || r.status === 409) return null
  if (!r.ok) throw new RegulatorError(r.status, '', `${path} answered ${r.status}`)
  return r.json()
}

export const regulatorApi = {
  licence(): Promise<LicenceDoc | null> { return publicJson('/.well-known/federation-licence.json') },
  binding(): Promise<BindingDoc | null> { return publicJson('/.well-known/theprotocol-regulator.json') },
  /** the signed withdrawal list (a compact JWS), or null when this registry publishes none */
  async withdrawalList(): Promise<string | null> {
    const body = await publicJson('/.well-known/regulatory-certificates.json')
    return body && typeof body.list === 'string' ? body.list : null
  },

  async issued(): Promise<IssuedCertificate[]> {
    try { return (await apiClient.get('/admin/regulator/certificates')).data?.certificates ?? [] } catch (e) { failed(e) }
  },
  async deliver(hash: string): Promise<IssuedCertificate> {
    try { return (await apiClient.post(`/admin/regulator/certificates/${encodeURIComponent(hash)}/deliver`)).data } catch (e) { failed(e) }
  },
  async withdraw(hash: string, reason: string): Promise<IssuedCertificate> {
    try { return (await apiClient.post(`/admin/regulator/certificates/${encodeURIComponent(hash)}/withdraw`, { reason })).data } catch (e) { failed(e) }
  },
  /** what the administrator stored as the authority's binding, and whether it verifies against this frame now */
  async bindingStatus(): Promise<{ stored: boolean; verifies?: boolean; why?: string } | null> {
    try { return (await apiClient.get('/admin/federation/regulator-binding')).data } catch (e) {
      if ((e as any)?.response?.status === 404) return { stored: false }
      failed(e)
    }
  },
}
