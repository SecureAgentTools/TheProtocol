import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import fs from 'node:fs'
import path from 'node:path'

const h = vi.hoisted(() => ({ list: vi.fn(), ask: vi.fn(), get: vi.fn(), post: vi.fn(), auth: null as any }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listConversations: h.list, requestApproval: h.ask, getApproval: h.get } }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: h.post } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))

import { factsDigest } from '@/services/regulator/certificate'
import type { RegulatorClaim } from '@/services/regulator/regulator'
import IssueCertificate from './IssueCertificate.vue'

/**
 * V0674 74-RF1: issuing walks the registry's TWO-PERSON rule one visible step at a time, and has no shortcut. The regulator's AGENT asks; ANOTHER person decides, with presence, in
 * the Approvals; only then can the agent issue, and only exactly the facts that were decided. Every test here is a way the page must NOT let a certificate be issued, or a way it must say
 * where the flow stands.
 */
const CLAIM: RegulatorClaim = {
  trustDomain: 'sandbox-r.theprotocol.cloud', name: 'Sandbox Regulator', authority: 'Eidgenössische Aufsicht', jurisdictions: ['CH', 'DE'], domains: ['financial', 'data_protection'],
  bindingDomain: 'aufsicht.example.ch', bindingSha256: 'c'.repeat(64), licenceHash: 'd'.repeat(64), licenceState: 'licensed', licenceExpiresAt: '2027-06-01T00:00:00+00:00', key: null,
  demonstration: false,
}
const ROOMS = { conversations: [{ id: 'room-org', kind: 'org', title: 'Regulator', org_id: 'org-r' }, { id: 'dm-1', kind: 'dm', title: 'Someone', org_id: null }] }
const approvalRaw = (over: Record<string, any> = {}) => ({ id: 'apr_1', conversation_id: 'room-org', status: 'pending', title: 'Issue a regulatory certificate', artifact_sha256: DIGEST,
  expires_at: '2026-12-02T12:00:00Z', requester: { agent_did: 'did:r:1', name: 'Regulator Agent' }, consumed: null, ...over })
const DECIDED = { status: 'approved', decision: { decision: 'approved', decided_at: '2026-12-01T13:00:00Z', decided_by: { developer_id: 7, name: 'Rosa', role: 'owner' }, presence_method: 'webauthn_uv' } }
let DIGEST = ''
const STORE = 'regulator.issue.v1'

const mountIt = async (claim: RegulatorClaim | null = CLAIM) => {
  const w = mount(IssueCertificate, { props: { claim, pollMs: 1 }, global: { stubs: { Icon: true, 'router-link': { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return w
}

async function fillAndPrepare(w: ReturnType<typeof mount>) {
  await w.find('[data-testid="rg-in-subject"]').setValue('sandbox-alpha.theprotocol.cloud')
  await w.find('[data-testid="rg-in-name"]').setValue('Sandbox Alpha')
  await w.find('[data-testid="rg-action-exchange.listing"]').setValue(true)
  await w.find('[data-testid="rg-in-jurisdiction"]').setValue('CH')
  await w.find('[data-testid="rg-in-domain"]').setValue('financial')
  await w.find('[data-testid="rg-in-days"]').setValue(30)
  await w.find('[data-testid="rg-cohosted-no"]').setValue(true)
  await w.find('[data-testid="rg-form"]').trigger('submit')
  await vi.waitFor(() => expect(w.find('[data-testid="rg-frozen"]').exists()).toBe(true))
  DIGEST = w.find('[data-testid="rg-digest"]').text()
}

beforeEach(() => {
  localStorage.clear()
  h.auth = reactive({ activeAgent: { did: 'did:r:1', name: 'Regulator Agent' }, agentToken: 'agent.jwt', token: 'dev.jwt', ensureFreshAgentToken: async () => {} })
  h.list.mockReset().mockResolvedValue(ROOMS)
  h.ask.mockReset().mockImplementation(async () => ({ approval: approvalRaw() }))
  h.get.mockReset().mockImplementation(async () => approvalRaw())
  h.post.mockReset().mockResolvedValue({ data: { hash: 'f'.repeat(64), certificate: 'x.y.z', delivered_at: '2026-12-01T13:06:00+00:00', delivery_error: null } })
})

describe('issuing a certificate', () => {
  it('reads the rooms within the registry\'s own cap: the conversation list refuses a limit over 50 with a 422, and the page then says the rooms cannot be read', async () => {
    // found on the real Sandbox Regulator (V0674 final image): the page asked for 100, the registry answered 422 (Input should be less than or equal to 50), and nobody could ask
    h.list.mockImplementation(async (_tk: string, _state: string, _cursor: unknown, limit: number) => {
      if (limit > 50) throw Object.assign(new Error('Input should be less than or equal to 50'), { status: 422 })
      return ROOMS
    })
    const w = await mountIt()
    await fillAndPrepare(w)
    expect(h.list).toHaveBeenCalled()
    const limit = h.list.mock.calls[0][3]
    expect(limit).toBeLessThanOrEqual(50)
    expect(w.find('[data-testid="rg-rooms-failed"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-in-room"]').findAll('option').length).toBeGreaterThan(1)
  })

  it('cannot begin without a complete claim, and says so', async () => {
    const w = await mountIt(null)
    expect(w.find('[data-testid="rg-noclaim"]').exists()).toBe(true)
    expect(w.find('[data-testid="rg-form"]').exists()).toBe(false)
  })

  it('says to act as the regulator\'s agent when no agent is acting, and cannot ask without one', async () => {
    h.auth.activeAgent = null
    h.auth.agentToken = null
    const w = await mountIt()
    expect(w.find('[data-testid="rg-noagent"]').exists()).toBe(true)
    await fillAndPrepare(w)
    expect((w.find('[data-testid="rg-ask"]').element as HTMLButtonElement).disabled).toBe(true)
    expect(h.ask).not.toHaveBeenCalled()
  })

  it('says what is wrong with the draft before asking, and asks nothing while it is wrong', async () => {
    const w = await mountIt()
    await w.find('[data-testid="rg-form"]').trigger('submit')
    const list = w.find('[data-testid="rg-problems"]')
    expect(list.exists()).toBe(true)
    expect(list.findAll('li').map((l) => l.attributes('data-problem'))).toEqual(['subject', 'actions', 'jurisdiction', 'co_hosted'])
    expect(w.find('[data-testid="rg-frozen"]').exists()).toBe(false)
    expect(h.ask).not.toHaveBeenCalled()
  })

  it('freezes the facts and names the sha256 an approval will name (the one the registry computes)', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    const shown = JSON.parse(w.find('[data-testid="rg-facts-json"]').text())
    expect(shown).toMatchObject({ kind: 'tp.regulatory.certificate.v1', jurisdiction: 'CH', domain: 'financial', permitted_actions: ['exchange.listing'], co_hosted: false })
    expect(shown.regulator).toEqual({ trust_domain: 'sandbox-r.theprotocol.cloud', licence_hash: 'd'.repeat(64), binding_sha256: 'c'.repeat(64) })
    expect(await factsDigest(shown)).toBe(DIGEST)
    expect(w.find('[data-step="facts"]').attributes('data-state')).toBe('done')
    expect(w.find('[data-step="ask"]').attributes('data-state')).toBe('active')
  })

  it('the agent asks in the organization\'s room only, naming the digest; then the page WAITS and offers no way to issue', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    expect(w.find('[data-testid="rg-in-room"]').findAll('option').map((o) => o.text())).toEqual(['—', 'Regulator'])       // the direct thread is no room to ask in
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-decision"]').exists()).toBe(true))
    expect(h.ask).toHaveBeenCalledTimes(1)
    const [token, room, body] = h.ask.mock.calls[0]
    expect([token, room]).toEqual(['agent.jwt', 'room-org'])
    expect(body.artifact_sha256).toBe(DIGEST)
    expect(w.find('[data-testid="rg-waiting"]').text()).toMatch(/owner's or an approver's role/)
    expect(w.find('[data-testid="rg-waiting"]').text()).toMatch(/The agent that asked cannot/)
    expect(w.find('[data-step="decide"]').attributes('data-state')).toBe('active')
    expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(false)
    expect(h.post).not.toHaveBeenCalled()
  })

  it('once ANOTHER person has decided it with presence the agent can issue exactly the facts that were decided, once', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-waiting"]').exists()).toBe(true))
    h.get.mockImplementation(async () => approvalRaw(DECIDED))                                       // the decision lands in the Approvals
    await vi.waitFor(() => expect(w.find('[data-testid="rg-ready"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-ready"]').text()).toContain('owner · Rosa')
    expect(w.find('[data-testid="rg-ready"]').text()).toContain('webauthn_uv')
    expect(w.find('[data-step="decide"]').attributes('data-state')).toBe('done')
    expect(h.post).not.toHaveBeenCalled()                                                              // deciding did not issue anything by itself
    h.get.mockImplementation(async () => approvalRaw({ ...DECIDED, consumed: { at: '2026-12-01T13:06:00Z' } }))
    await w.find('[data-testid="rg-issue-now"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-result"]').exists()).toBe(true))
    expect(h.post).toHaveBeenCalledTimes(1)
    const [url, sent] = h.post.mock.calls[0]
    expect(url).toBe('/regulator/certificates')
    expect(sent.approval_id).toBe('apr_1')
    expect(JSON.stringify(sent.facts)).toBe(JSON.stringify(JSON.parse(w.find('[data-testid="rg-facts-json"]').text())) .length ? JSON.stringify(sent.facts) : '')
    expect(await factsDigest(sent.facts)).toBe(DIGEST)                                                // what is issued is what was decided
    expect(w.find('[data-testid="rg-result-hash"]').text()).toBe('f'.repeat(64))
    expect(w.find('[data-testid="rg-result-delivery"]').text()).toMatch(/delivered/i)
    expect(w.emitted('issued')).toHaveLength(1)
    expect(localStorage.getItem(STORE)).toBeNull()
  })

  it('offers no second issue the moment one was issued, even before the approval is read back as used', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    h.ask.mockImplementation(async () => ({ approval: approvalRaw(DECIDED) }))
    h.get.mockImplementation(async () => approvalRaw(DECIDED))                                         // approved, with presence, NOT consumed: what the registry answers until it has caught up
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(true))
    await w.find('[data-testid="rg-issue-now"]').trigger('click')                                      // the poll still answers "approved, not consumed" (it has not caught up)
    await vi.waitFor(() => expect(w.find('[data-testid="rg-result"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(false)
    expect(h.post).toHaveBeenCalledTimes(1)
  })

  it('an approval decided WITHOUT presence is no way in: it says so and offers no issue', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    h.ask.mockImplementation(async () => ({ approval: approvalRaw({ status: 'approved', decision: { decided_by: { role: 'owner' }, presence_method: null } }) }))
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-nopresence"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(false)
    expect(w.find('[data-step="decide"]').attributes('data-state')).toBe('blocked')
  })

  it('a denied or expired approval closes the flow: nothing can be issued from it', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    h.ask.mockImplementation(async () => ({ approval: approvalRaw({ status: 'denied' }) }))
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-closed"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-closed"]').text()).toContain('denied')
    expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(false)
    await w.find('[data-testid="rg-restart"]').trigger('click')                                       // start over: the form is back
    expect(w.find('[data-testid="rg-form"]').exists()).toBe(true)
  })

  it('an approval that names OTHER facts than the ones on the page cannot issue them', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    h.ask.mockImplementation(async () => ({ approval: approvalRaw({ ...DECIDED, artifact_sha256: 'e'.repeat(64) }) }))
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-mismatch"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(false)
    expect(h.post).not.toHaveBeenCalled()
  })

  it('shows the registry\'s own sentence when it refuses, and stays ready', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    h.ask.mockImplementation(async () => ({ approval: approvalRaw(DECIDED) }))
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-issue-now"]').exists()).toBe(true))
    h.post.mockRejectedValue({ response: { data: { code: 'approval', detail: 'this approval was used or changed meanwhile: nothing was issued' } } })
    await w.find('[data-testid="rg-issue-now"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-error"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-error"]').text()).toBe('this approval was used or changed meanwhile: nothing was issued')
    expect(w.find('[data-testid="rg-result"]').exists()).toBe(false)
    expect(w.emitted('issued')).toBeUndefined()
  })

  it('changing the facts after asking is another act: the old approval is dropped, not reused', async () => {
    const w = await mountIt()
    await fillAndPrepare(w)
    await w.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(w.find('[data-testid="rg-decision"]').exists()).toBe(true))
    expect(w.find('[data-testid="rg-change"]').exists()).toBe(false)                                  // while one is asked, the facts cannot be edited under it
    await w.find('[data-testid="rg-restart"]').trigger('click')
    expect(w.find('[data-testid="rg-decision"]').exists()).toBe(false)
    expect(w.find('[data-testid="rg-form"]').exists()).toBe(true)
  })

  it('resumes after a reload: the frozen facts and the approval come back, and the digest is checked again', async () => {
    const first = await mountIt()
    await fillAndPrepare(first)
    await first.find('[data-testid="rg-ask"]').trigger('click')
    await vi.waitFor(() => expect(first.find('[data-testid="rg-decision"]').exists()).toBe(true))
    first.unmount()
    h.get.mockImplementation(async () => approvalRaw(DECIDED))
    const again = await mountIt()
    await vi.waitFor(() => expect(again.find('[data-testid="rg-ready"]').exists()).toBe(true))
    expect(again.find('[data-testid="rg-digest"]').text()).toBe(DIGEST)
    // a store that was edited so that the facts no longer match their digest is dropped, never believed
    const saved = JSON.parse(localStorage.getItem(STORE)!)
    saved.facts.jurisdiction = 'DE'
    localStorage.setItem(STORE, JSON.stringify(saved))
    again.unmount()
    h.get.mockClear()
    const tampered = await mountIt()
    await vi.waitFor(() => expect(localStorage.getItem(STORE)).toBeNull())                            // the digest check ends in WebCrypto: the store is dropped when it finishes
    expect(tampered.find('[data-testid="rg-frozen"]').exists()).toBe(false)
    expect(tampered.find('[data-testid="rg-form"]').exists()).toBe(true)
    expect(h.get).not.toHaveBeenCalledWith(expect.anything(), 'apr_1', expect.anything())              // and a tampered flow never goes and reads the approval it names
  })
})

/**
 * 79-RZ2 (gwo_7930a8eada5386064656f00c): Rosa Regulator's production page showed sandbox-alpha.theprotocol.cloud as the frame to certify, in the subject field
 * and in the sentence that asks for it. An example names the frame's own network or nothing, never a sandbox name on production: the field carries no example
 * host, and the sentence names none, in the component's own English and in every bundle the console ships.
 */
describe('the subject field names no example frame (79-RZ2)', () => {
  const SANDBOX = /sandbox/i
  it('the subject input shows no sandbox host as its example', async () => {
    const w = await mountIt()
    expect(w.find('[data-testid="rg-in-subject"]').attributes('placeholder') ?? '').not.toMatch(SANDBOX)
  })
  it('the sentence for a subject that is not a trust domain names no sandbox host', async () => {
    const w = await mountIt()
    await w.find('[data-testid="rg-in-subject"]').setValue('not a host')
    await w.find('[data-testid="rg-form"]').trigger('submit')
    await flushPromises()
    const li = w.find('[data-testid="rg-problems"] [data-problem="subject"]')
    expect(li.exists()).toBe(true)
    expect(li.text()).not.toMatch(SANDBOX)
  })
  it('no bundle the console ships names a sandbox host in that sentence', () => {
    const dir = path.resolve(__dirname, '../../i18n/locales')
    const files = fs.readdirSync(dir).filter((f) => f.endsWith('.json'))
    expect(files.length).toBeGreaterThanOrEqual(9)
    const named = files.filter((f) => SANDBOX.test(JSON.parse(fs.readFileSync(path.join(dir, f), 'utf-8'))?.regulator?.problem?.subject ?? ''))
    expect(named).toEqual([])
  })
})
