// V0674 74-RF2: the pure rules behind the Regulator's views on a certified frame and on an auditor's side.
//
// A regulatory certificate (services/regulatory_certificates.py) is a JWS a regulator signs about a frame: who regulates it, in which jurisdiction and domain, which
// lifecycle acts it permits, from when to when. A frame HOLDS the ones its regulator delivered (an admin reads them at /admin/regulatory-certificates/held) and
// PUBLISHES them whole on its registry card (compliance.regulatory_certificates). This module decides what a view says about them; it verifies no signature: the
// held list is what the frame's own registry accepted, and a card's certificate is shown as the card publishes it (the page says so).

export type HeldState = 'live' | 'withdrawn' | 'expired'

/** one entry of GET /api/v1/admin/regulatory-certificates/held (services/regulatory_certificates.held_view) */
export interface HeldCertificate {
  hash: string
  regulator: string
  jurisdiction: string
  domain: string | null
  permitted_actions: string[]
  expires_at: string
  withdrawn_at: string | null
  co_hosted: boolean
  /** set when the frame declares another country than the certificate names */
  warning: string | null
}

const at = (iso: unknown): number => {
  const n = typeof iso === 'string' ? Date.parse(iso) : NaN
  return Number.isFinite(n) ? n : NaN
}

/** Withdrawal is the regulator's act and outranks the clock; then the end of validity. A date that cannot be read is not called live. */
export function heldState(c: Pick<HeldCertificate, 'withdrawn_at' | 'expires_at'>, now: number = Date.now()): HeldState {
  if (c.withdrawn_at) return 'withdrawn'
  const end = at(c.expires_at)
  return Number.isFinite(end) && end > now ? 'live' : 'expired'
}

const RANK: Record<HeldState, number> = { live: 0, withdrawn: 1, expired: 2 }

/** live first, then withdrawn, then expired; within a state the one that ends last first */
export function heldInOrder(list: HeldCertificate[] | null | undefined, now: number = Date.now()): HeldCertificate[] {
  if (!Array.isArray(list)) return []
  return [...list].sort((a, b) => RANK[heldState(a, now)] - RANK[heldState(b, now)] || (at(b.expires_at) || 0) - (at(a.expires_at) || 0))
}

/** GET /api/v1/admin/federation/regulator-binding (services/regulator_role.binding_status) */
export interface BindingStatus {
  stored: boolean
  verifies?: boolean
  why?: string
  sha256?: string
  size?: number
  binding_sha256?: string
  trust_domain?: string
  licence_key?: string
  valid_until?: string
  updated_at?: string | null
  path?: string
}

/** none; verifying; or stored and not verifying, with the reason the API gave word for word (a rotated key, a passed end date) */
export function bindingState(s: BindingStatus | null | undefined): { kind: 'none' | 'verifies' | 'broken'; why: string | null } {
  if (!s || !s.stored) return { kind: 'none', why: null }
  if (s.verifies === true) return { kind: 'verifies', why: null }
  return { kind: 'broken', why: typeof s.why === 'string' && s.why ? s.why : null }
}

// ── a certificate read from a registry card ───────────────────────────────────────────────────────────────────────
const KIND = 'tp.regulatory.certificate.v1'
const TYP = 'tp-regulatory-certificate+jws'

export interface CardCertificate {
  regulator: string | null
  regulatorTrustDomain: string | null
  jurisdiction: string | null
  domain: string | null
  permittedActions: string[]
  issuedAt: string | null
  expiresAt: string | null
  coHosted: boolean
  /** V0677 77-KP: the certificate says a demonstration regulator issued it (V0674 74-DM); drawn as DEMONSTRATION */
  demonstration: boolean
  state: 'live' | 'expired'
  /** V0680 80-RC: the certificate's own text, as the card publishes it (its id is the sha256 of it; the regulator's checker names it so) */
  jws: string
}

function part(seg: string): any {
  try {
    const pad = seg.replace(/-/g, '+').replace(/_/g, '/')
    const bin = atob(pad + '='.repeat((4 - (pad.length % 4)) % 4))
    const bytes = Uint8Array.from(bin, (ch) => ch.charCodeAt(0))
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
  } catch {
    return null
  }
}

const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim().slice(0, 200) : null)

/** The certificate a card publishes, as text. The signature is NOT checked here (the regulator's own page checks a pasted certificate in the browser); what comes back is
 *  only what the JWS says, and only the parts that are text: anything else is dropped, never drawn. */
export function decodeCertificate(jws: unknown, now: number = Date.now()): CardCertificate | null {
  if (typeof jws !== 'string') return null
  const segs = jws.split('.')
  if (segs.length !== 3 || segs.some((s) => !/^[A-Za-z0-9_-]*$/.test(s)) || !segs[0] || !segs[1]) return null
  const header = part(segs[0])
  const p = part(segs[1])
  if (!header || typeof header !== 'object' || header.typ !== TYP) return null
  if (!p || typeof p !== 'object' || p.kind !== KIND) return null
  const reg = p.regulator && typeof p.regulator === 'object' ? p.regulator : {}
  const acts = Array.isArray(p.permitted_actions) ? p.permitted_actions.filter((a: unknown): a is string => typeof a === 'string').slice(0, 20) : []
  const end = at(p.expires_at)
  return {
    regulator: text(reg.name) || text(reg.trust_domain),
    regulatorTrustDomain: text(reg.trust_domain),
    jurisdiction: text(p.jurisdiction), domain: text(p.domain), permittedActions: acts,
    issuedAt: text(p.issued_at), expiresAt: text(p.expires_at), coHosted: p.co_hosted === true, demonstration: p.demonstration === true,
    state: Number.isFinite(end) && end > now ? 'live' : 'expired',
    jws: jws.trim(),
  }
}

/** compliance.regulatory_certificates of a registry card, read; what could not be read is counted, never invented, and a card with no block names no regulator */
export function cardCertificates(card: unknown, now: number = Date.now()): { certificates: CardCertificate[]; unreadable: number } {
  const list = (card as any)?.compliance?.regulatory_certificates
  if (!Array.isArray(list)) return { certificates: [], unreadable: 0 }
  const certificates: CardCertificate[] = []
  const seen = new Set<string>()
  let unreadable = 0
  for (const j of list) {
    // V0685 85-LA4: a certificate is one text: the same text published twice is the same certificate, drawn and counted once
    if (typeof j === 'string' && seen.has(j)) continue
    const c = decodeCertificate(j, now)
    if (c) { certificates.push(c); if (typeof j === 'string') seen.add(j) }
    else unreadable += 1
  }
  return { certificates, unreadable }
}

// ── the auditor's side: what is checked before the server is asked ──────────────────────────────────────────────────
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function keyBytes(b64: string): number {
  try { return atob(b64.trim()).length } catch { return -1 }
}

/** the opening key is an X25519 public key: 32 bytes, base64 (the server also refuses a degenerate point); the attestation is named by its id */
export function openingProblems(v: { key?: string; attestation?: string }): { key: string | null; attestation: string | null } {
  return {
    key: v.key === undefined ? null : keyBytes(v.key || '') === 32 ? null : 'The opening key is an X25519 public key: 32 bytes, base64.',
    attestation: v.attestation === undefined ? null : UUID.test((v.attestation || '').trim()) ? null : 'Name the attestation by its id (a UUID).',
  }
}
