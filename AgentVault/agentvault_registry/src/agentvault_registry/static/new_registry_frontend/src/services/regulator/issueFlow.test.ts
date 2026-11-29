import { describe, it, expect } from 'vitest'
import { factsDigest } from './certificate'
import { ASK_EXPIRES_S, MAX_DAYS, approvalView, askBody, buildFacts, emptyDraft, flowState, namesFacts, problems, type Draft } from './issueFlow'
import type { RegulatorClaim } from './regulator'

/**
 * V0674 74-RF1: issuing a certificate on the Regulator page walks the registry's TWO-PERSON rule and never shortcuts it: facts -> an approval naming their sha256, asked by the
 * regulator's agent -> decided by a person with presence -> consumed once by the agent. These tests hold what the page says before it asks (the registry's own refusals, early),
 * the exact facts and ask, and the state the flow is in as the approval moves.
 */
const CLAIM: RegulatorClaim = {
  trustDomain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', authority: 'Eidgenössische Aufsicht', jurisdictions: ['CH', 'DE'],
  domains: ['financial', 'data_protection'], bindingDomain: 'aufsicht.example.ch', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64),
  licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: null,
  demonstration: false,
}
const GOOD: Draft = { subjectTrustDomain: 'Sandbox-Alpha.theprotocol.cloud', subjectName: 'Sandbox Alpha (Prüfung)', actions: ['exchange.listing', 'fiat.lane'], jurisdiction: 'CH',
  domain: 'financial', days: 90, coHosted: false, cutSeq: '41', profileHash: '' }
const NOW = new Date('2026-12-01T12:34:56.789Z')

describe('the draft, checked before anything is asked', () => {
  it('a complete draft has no problem', () => { expect(problems(GOOD, CLAIM)).toEqual([]) })

  it('starts empty but for what the claim fixes: a single jurisdiction and the one acting domain', () => {
    expect(emptyDraft(CLAIM)).toMatchObject({ jurisdiction: '', domain: 'financial', days: 90, coHosted: null, actions: [] })
    expect(emptyDraft({ ...CLAIM, jurisdictions: ['CH'] }).jurisdiction).toBe('CH')
    expect(problems(emptyDraft(CLAIM), CLAIM)).toEqual(['subject', 'actions', 'jurisdiction', 'co_hosted'])
  })

  it('names another frame, never itself', () => {
    expect(problems({ ...GOOD, subjectTrustDomain: 'not a host' }, CLAIM)).toContain('subject')
    expect(problems({ ...GOOD, subjectTrustDomain: '' }, CLAIM)).toContain('subject')
    expect(problems({ ...GOOD, subjectTrustDomain: 'spiffe://sandbox-r.theprotocol.cloud/' }, CLAIM)).toEqual(['subject_self'])
    expect(problems({ ...GOOD, subjectTrustDomain: 'SANDBOX-R.theprotocol.cloud' }, CLAIM)).toEqual(['subject_self'])
  })

  it('permits one or more of REGAUTH\'s actions, each once, and nothing outside the list', () => {
    expect(problems({ ...GOOD, actions: [] }, CLAIM)).toEqual(['actions'])
    expect(problems({ ...GOOD, actions: ['exchange.listing', 'exchange.listing'] }, CLAIM)).toEqual(['actions'])
    expect(problems({ ...GOOD, actions: ['exchange.listing', 'payments.everything'] }, CLAIM)).toEqual(['actions'])
  })

  it('stays inside the claim: a jurisdiction it covers, and a domain a rail reads', () => {
    expect(problems({ ...GOOD, jurisdiction: 'FR' }, CLAIM)).toEqual(['jurisdiction'])
    expect(problems({ ...GOOD, jurisdiction: 'ch' }, CLAIM)).toEqual(['jurisdiction'])
    expect(problems({ ...GOOD, domain: 'data_protection' }, CLAIM)).toEqual(['domain'])          // in the claim, but displayed only: it gates nothing
    expect(problems({ ...GOOD, domain: 'ai_act' }, CLAIM)).toEqual(['domain'])
  })

  it('is valid for at most 366 days, a whole number of them, and states whether the regulator is co-hosted', () => {
    expect(problems({ ...GOOD, days: MAX_DAYS }, CLAIM)).toEqual([])
    expect(problems({ ...GOOD, days: MAX_DAYS + 1 }, CLAIM)).toEqual(['validity'])
    expect(problems({ ...GOOD, days: 0 }, CLAIM)).toEqual(['validity'])
    expect(problems({ ...GOOD, days: 1.5 }, CLAIM)).toEqual(['validity'])
    expect(problems({ ...GOOD, coHosted: null }, CLAIM)).toEqual(['co_hosted'])
    expect(problems({ ...GOOD, coHosted: true }, CLAIM)).toEqual([])
  })

  it('takes a cut sequence that is a whole number and a profile hash that is short', () => {
    expect(problems({ ...GOOD, cutSeq: '-3' }, CLAIM)).toEqual(['cut_seq'])
    expect(problems({ ...GOOD, cutSeq: '4.1' }, CLAIM)).toEqual(['cut_seq'])
    expect(problems({ ...GOOD, cutSeq: '' }, CLAIM)).toEqual([])
    expect(problems({ ...GOOD, profileHash: 'x'.repeat(129) }, CLAIM)).toEqual(['profile_hash'])
  })

  it('cannot issue at all from a licence with no claim, or a claim with no binding (the registry would refuse the facts)', () => {
    expect(problems(GOOD, null)).toEqual(['claim'])
    expect(problems(GOOD, { ...CLAIM, bindingSha256: null })).toEqual(['claim'])
    expect(problems(GOOD, { ...CLAIM, licenceHash: null })).toEqual(['claim'])
  })
})

describe('the facts and the ask', () => {
  it('are exactly what the registry validates: this regulator and its licence and binding named as the regulator, the frame by its trust domain', () => {
    const f = buildFacts(GOOD, CLAIM, NOW)
    expect(f).toEqual({
      kind: 'tp.regulatory.certificate.v1',
      subject: { trust_domain: 'sandbox-alpha.theprotocol.cloud', name: 'Sandbox Alpha (Prüfung)' },
      regulator: { trust_domain: 'sandbox-r.theprotocol.cloud', licence_hash: 'd'.repeat(64), binding_sha256: 'c'.repeat(64) },
      permitted_actions: ['exchange.listing', 'fiat.lane'], jurisdiction: 'CH', domain: 'financial',
      issued_at: '2026-12-01T12:34:56Z', expires_at: '2027-03-01T12:34:56Z', co_hosted: false, cut_seq: 41,
    })
  })

  it('leave out what was not given: no name, no cut sequence, no profile hash', () => {
    const f = buildFacts({ ...GOOD, subjectName: ' ', cutSeq: '', profileHash: '' }, CLAIM, NOW)
    expect(f.subject).toEqual({ trust_domain: 'sandbox-alpha.theprotocol.cloud' })
    expect('cut_seq' in f).toBe(false)
    expect('profile_hash' in f).toBe(false)
    expect(buildFacts({ ...GOOD, profileHash: 'abc' }, CLAIM, NOW).profile_hash).toBe('abc')
    expect(buildFacts({ ...GOOD, cutSeq: '0' }, CLAIM, NOW).cut_seq).toBe(0)
  })

  it('end exactly `days` after they begin, to the second, the two stamps the registry\'s parser reads', () => {
    for (const days of [1, 90, 366]) {
      const f = buildFacts({ ...GOOD, days }, CLAIM, NOW)
      expect(Date.parse(f.expires_at) - Date.parse(f.issued_at)).toBe(days * 86_400_000)
      expect(f.issued_at).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/)
    }
  })

  it('are asked as an approval that names their digest, in the decider\'s words, once per facts', async () => {
    const f = buildFacts(GOOD, CLAIM, NOW)
    const digest = await factsDigest(f)
    const ask = askBody(f, digest)
    expect(ask.artifact_sha256).toBe(digest)
    expect(ask.client_ref).toBe(`regcert-${digest.slice(0, 40)}`)                 // the same facts are the same request: a repeat returns the original
    expect(ask.client_ref.length).toBeGreaterThanOrEqual(8)
    expect(ask.client_ref.length).toBeLessThanOrEqual(64)
    expect(ask.title).toContain('Sandbox Alpha (Prüfung) (sandbox-alpha.theprotocol.cloud)')
    expect(ask.title.length).toBeLessThanOrEqual(200)
    expect(ask.reason).toContain(digest)
    expect(ask.reason).toContain('exchange.listing, fiat.lane')
    expect(ask.reason).toMatch(/presence/)
    expect(ask.expires_in_seconds).toBe(ASK_EXPIRES_S)
    expect(ask).not.toHaveProperty('options')                                    // an approval, not a choice
  })

  it('declares the act as production-class, because that is what makes the registry ask the decider for presence under its default policy', async () => {
    // routers/chat.py ApprovalRequestBody.production_impact, services/chat_approvals.presence_required: the registry's floor is "production", which demands presence only of an approval
    // that declares it. A certificate is issued only from an approval decided WITH presence (services/regulatory_certificates: no_presence), so an ask that did not declare it could be approved
    // without presence on a default frame and could never be issued: the two-person walk would end in a dead approval.
    const f = buildFacts(GOOD, CLAIM, NOW)
    expect(askBody(f, await factsDigest(f)).production_impact).toBe(true)
  })

  it('a changed draft is another act: its digest is another, so the old approval does not name it', async () => {
    const a = await factsDigest(buildFacts(GOOD, CLAIM, NOW))
    const b = await factsDigest(buildFacts({ ...GOOD, days: 91 }, CLAIM, NOW))
    expect(a).not.toBe(b)
    const approval = approvalView({ id: 'apr_1', status: 'pending', artifact_sha256: a })
    expect(namesFacts(approval, a)).toBe(true)
    expect(namesFacts(approval, b)).toBe(false)
    expect(namesFacts(null, a)).toBe(false)
    expect(namesFacts(approval, null)).toBe(false)
  })
})

describe('the approval, as it moves', () => {
  const base = { id: 'apr_1', conversation_id: 'room-1', title: 'Issue a regulatory certificate', artifact_sha256: 'a'.repeat(64), expires_at: '2026-12-02T12:00:00Z',
    requester: { agent_did: 'did:theprotocol:r:1', name: 'Regulator Agent' }, consumed: null }

  it('is read from the registry\'s own serialization, whether bare or wrapped', () => {
    const decided = { ...base, status: 'approved', decision: { decision: 'approved', decided_at: '2026-12-01T13:00:00Z', decided_by: { developer_id: 7, name: 'Rosa', role: 'owner' }, presence_method: 'webauthn_uv' } }
    expect(approvalView({ approval: decided })).toEqual(approvalView(decided))
    expect(approvalView(decided)).toMatchObject({ id: 'apr_1', status: 'approved', requester: 'Regulator Agent', deciderRole: 'owner', deciderName: 'Rosa', presence: true,
      presenceMethod: 'webauthn_uv', consumedAt: null, artifactSha256: 'a'.repeat(64) })
    expect(approvalView(null)).toBeNull()
    expect(approvalView({})).toBeNull()
  })

  it('walks compose, waiting, ready, issued; and says when it cannot go on', () => {
    expect(flowState(null)).toBe('compose')
    expect(flowState(approvalView({ ...base, status: 'pending' }))).toBe('waiting')
    const ok = { ...base, status: 'approved', decision: { decided_by: { role: 'owner' }, presence_method: 'webauthn_uv' } }
    expect(flowState(approvalView(ok))).toBe('ready')
    expect(flowState(approvalView({ ...ok, consumed: { at: '2026-12-01T13:05:00Z' } }))).toBe('issued')
    for (const s of ['denied', 'expired', 'withdrawn']) expect(flowState(approvalView({ ...base, status: s }))).toBe('closed')
  })

  it('an approval decided WITHOUT presence is not a way in: the page says so, and does not offer to issue', () => {
    const weak = { ...base, status: 'approved', decision: { decided_by: { role: 'owner' }, presence_method: null } }
    expect(flowState(approvalView(weak))).toBe('no_presence')
    expect(approvalView(weak)!.presence).toBe(false)
  })
})
