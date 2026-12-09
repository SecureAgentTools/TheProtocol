/**
 * V0674 74-RF1: issuing a regulatory certificate, as the console walks it. Pure: no network, no store.
 *
 * The registry's rule (services/regulatory_certificates.issue) is a two-person act, and this page never shortcuts it:
 *   1. the facts are what the official decides: {kind, subject, regulator, permitted_actions, jurisdiction, domain, issued_at, expires_at, co_hosted, ...};
 *      their sha256 (the canonical JSON) is the artifact an APPROVAL names;
 *   2. the regulator's AGENT asks that approval in the regulator's own organization's room (it is the asker, never the decider);
 *   3. a PERSON with the owner's or an approver's role decides it, WITH PRESENCE (the approval rail's own step-up), in the Approvals; the asker cannot;
 *   4. the agent consumes the decided approval once, and the registry signs and delivers the certificate.
 * What this module holds is the draft's validation (the registry's own refusals, said early), the exact facts and ask, and what state the flow is in.
 */
import { CERT_KIND } from './certificate'
import type { RegulatorClaim } from './regulator'

/** REGAUTH's closed vocabulary (services/regulatory_auth.REG_ACTIONS): a certificate permits one or more of these. */
export const REG_ACTIONS = ['exchange.listing', 'exchange.launch', 'fiat.lane', 'registry.operation', 'fx.conversion', 'transfer.cross_registry'] as const   // V0680 80-RC: exchange.launch, refused under its earlier id; 79-RB's two acts
/** The domains a rail reads (regulator_role.ACTING_DOMAINS): data_protection and ai_act are displayed and never gate. */
export const ACTING_DOMAINS = ['financial'] as const
export const MAX_DAYS = 366
export const DEFAULT_DAYS = 90
/** how long the decision stays open once asked (the room's own rule is 60 s to 7 days) */
export const ASK_EXPIRES_S = 24 * 3600

const TRUST_DOMAIN = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$/
const JURISDICTION = /^[A-Z]{2}$/

export interface Draft {
  subjectTrustDomain: string
  subjectName: string
  actions: string[]
  jurisdiction: string
  domain: string
  days: number
  /** whether the regulator runs on the host of the frame it certifies: the facts must state it, so null (not chosen) is a problem */
  coHosted: boolean | null
  cutSeq: string
  profileHash: string
}

export function emptyDraft(claim?: RegulatorClaim | null): Draft {
  const acting = (claim?.domains ?? []).filter((d) => (ACTING_DOMAINS as readonly string[]).includes(d))
  return {
    subjectTrustDomain: '', subjectName: '', actions: [],
    jurisdiction: claim?.jurisdictions.length === 1 ? claim.jurisdictions[0] : '',
    domain: acting.length === 1 ? acting[0] : '',
    days: DEFAULT_DAYS, coHosted: null, cutSeq: '', profileHash: '',
  }
}

export type ProblemId = 'subject' | 'subject_self' | 'actions' | 'jurisdiction' | 'domain' | 'validity' | 'co_hosted' | 'cut_seq' | 'profile_hash' | 'claim'

const normTd = (v: string): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')

/** What the registry would refuse, in the order of the form. An empty list is a draft the registry's validate_facts accepts (it still decides). */
export function problems(d: Draft, claim: RegulatorClaim | null): ProblemId[] {
  const out: ProblemId[] = []
  if (!claim || !claim.licenceHash || !claim.bindingSha256) { out.push('claim'); return out }
  const std = normTd(d.subjectTrustDomain)
  if (!TRUST_DOMAIN.test(std)) out.push('subject')
  else if (std === normTd(claim.trustDomain)) out.push('subject_self')
  const acts = d.actions
  if (!acts.length || new Set(acts).size !== acts.length || !acts.every((a) => (REG_ACTIONS as readonly string[]).includes(a))) out.push('actions')
  if (!JURISDICTION.test(d.jurisdiction) || !claim.jurisdictions.includes(d.jurisdiction)) out.push('jurisdiction')
  if (!d.domain || !claim.domains.includes(d.domain) || !(ACTING_DOMAINS as readonly string[]).includes(d.domain)) out.push('domain')
  if (!Number.isInteger(d.days) || d.days < 1 || d.days > MAX_DAYS) out.push('validity')
  if (typeof d.coHosted !== 'boolean') out.push('co_hosted')
  if (d.cutSeq.trim() !== '' && !/^\d+$/.test(d.cutSeq.trim())) out.push('cut_seq')
  if (d.profileHash.trim().length > 128) out.push('profile_hash')
  return out
}

const stamp = (t: Date): string => t.toISOString().replace(/\.\d{3}Z$/, 'Z')

/** The facts exactly as the approval will name them. Call only for a draft with no problems. */
export function buildFacts(d: Draft, claim: RegulatorClaim, now: Date = new Date()): Record<string, any> {
  const issued = new Date(Math.floor(now.getTime() / 1000) * 1000)
  const expires = new Date(issued.getTime() + d.days * 86_400_000)
  const subject: Record<string, string> = { trust_domain: normTd(d.subjectTrustDomain) }
  if (d.subjectName.trim()) subject.name = d.subjectName.trim()
  const facts: Record<string, any> = {
    kind: CERT_KIND,
    subject,
    regulator: { trust_domain: claim.trustDomain, licence_hash: claim.licenceHash, binding_sha256: claim.bindingSha256 },
    permitted_actions: [...d.actions],
    jurisdiction: d.jurisdiction,
    domain: d.domain,
    issued_at: stamp(issued),
    expires_at: stamp(expires),
    co_hosted: d.coHosted === true,
  }
  if (d.cutSeq.trim() !== '') facts.cut_seq = Number(d.cutSeq.trim())
  if (d.profileHash.trim() !== '') facts.profile_hash = d.profileHash.trim()
  return facts
}

/** The body the registry's approval request takes (routers/chat.py ApprovalRequestBody), the fields this flow sets. */
export interface AskBody {
  client_ref: string
  title: string
  reason?: string
  unlocks?: string
  artifact_sha256?: string
  artifact_label?: string
  production_impact?: boolean
  expires_in_seconds?: number
}

/** The body of the ask (POST /chat/conversations/{room}/approvals): what is decided, in the decider's words, and the digest that binds the decision to these facts. */
export function askBody(facts: Record<string, any>, digest: string): AskBody {
  const s = facts.subject || {}
  const who = s.name ? `${s.name} (${s.trust_domain})` : s.trust_domain
  return {
    client_ref: `regcert-${digest.slice(0, 40)}`,
    title: `Issue a regulatory certificate to ${who}`.slice(0, 200),
    reason: `For ${(facts.permitted_actions || []).join(', ')} in ${facts.jurisdiction} (${facts.domain}), from ${facts.issued_at} until ${facts.expires_at}. `
      + `Deciding this approves exactly these facts (sha256 ${digest}); decide it with presence.`,
    unlocks: 'This one certificate, signed and delivered by the regulator\'s agent.',
    artifact_sha256: digest,
    artifact_label: 'Regulatory certificate facts',
    // declared, so the registry asks the decider for presence under its default policy (a certificate is issued only from an approval decided with presence: no_presence otherwise)
    production_impact: true,
    expires_in_seconds: ASK_EXPIRES_S,
  }
}

// ── the approval, as the flow reads it ───────────────────────────────────────────────────────────────────────────────────────

export interface ApprovalView {
  id: string
  status: string
  title: string
  artifactSha256: string | null
  requester: string | null
  expiresAt: string | null
  decidedAt: string | null
  deciderRole: string | null
  deciderName: string | null
  /** the decision carries a presence step (the approval rail's own step-up): the registry refuses a certificate decided without one */
  presence: boolean
  presenceMethod: string | null
  consumedAt: string | null
}

export function approvalView(raw: any): ApprovalView | null {
  const a = raw && raw.approval ? raw.approval : raw
  if (!a || typeof a !== 'object' || !a.id) return null
  const dec = a.decision && typeof a.decision === 'object' ? a.decision : null
  return {
    id: String(a.id), status: String(a.status || ''), title: String(a.title || ''), artifactSha256: a.artifact_sha256 ?? null,
    requester: a.requester?.name ?? a.requester?.agent_did ?? null, expiresAt: a.expires_at ?? null,
    decidedAt: dec?.decided_at ?? null, deciderRole: dec?.decided_by?.role ?? null, deciderName: dec?.decided_by?.name ?? null,
    presence: !!dec?.presence_method, presenceMethod: dec?.presence_method ?? null,
    consumedAt: a.consumed?.at ?? null,
  }
}

/**
 * Where the flow is.
 *   compose      nothing was asked yet
 *   waiting      asked; no one has decided it (a person with the owner's or an approver's role must, with presence)
 *   ready        approved with presence and not used: the agent may issue
 *   no_presence  approved WITHOUT presence: the registry will refuse it; ask again
 *   closed       denied, expired or taken back: nothing can be issued from it
 *   issued       the approval was consumed: the certificate exists
 */
export type FlowState = 'compose' | 'waiting' | 'ready' | 'no_presence' | 'closed' | 'issued'

export function flowState(a: ApprovalView | null): FlowState {
  if (!a) return 'compose'
  if (a.consumedAt) return 'issued'
  if (a.status === 'pending') return 'waiting'
  if (a.status === 'approved') return a.presence ? 'ready' : 'no_presence'
  return 'closed'
}

/** The approval names these facts, and no others: a changed draft after the ask is a different act and must be asked again. */
export const namesFacts = (a: ApprovalView | null, digest: string | null): boolean => !!a && !!digest && a.artifactSha256 === digest
