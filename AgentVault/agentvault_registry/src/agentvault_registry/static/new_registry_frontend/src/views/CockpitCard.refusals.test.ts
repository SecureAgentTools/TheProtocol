import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'

/**
 * §COCKPITDESK (2026-10-15) — the Cockpit Card says why an action was refused. Revoke, Verify now, Test confirm and Deny
 * threw out of the click (nothing said, the list unchanged), a refused approval was swallowed, and a mandate's detail read
 * still in flight when another card opened put its evidence chain under that card.
 * V0683 83-DW: a code approves only a prompt that takes one (the pending list names its ways): a device-only prompt
 * is pointed to Approvals on an enrolled device, the prompt that cancels a waiting removal offers no Deny, and a
 * refusal sent as an object's JSON text is said by its message.
 * BASE (4b8942a6a): a code field and Deny on every prompt; the JSON text shown as it came.
 * V0683 83-DY: no prompt is approved here: each is approved in Approvals, where its facts are shown whole (the queue's
 * own test: components/cockpit/DecisionQueue.wholeFacts.test.ts), and this list shows no cut of their JSON. A contract
 * with a hand put the provider past the cut. BASE for 83-DY: 84012a011, where the first test below is red.
 */
const h = vi.hoisted(() => ({ api: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: new Proxy({}, { get: (_t, k: string) => (h.api[k] ??= vi.fn()) }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: vi.fn().mockResolvedValue([]) } }))

import CockpitCard from './CockpitCard.vue'

const refused = (detail: string) => Object.assign(new Error('Request failed with status code 403'), { response: { status: 403, data: { detail } } })
const mandate = (id: string) => ({ id, agent_did: `did:theprotocol:${id}`, status: 'signed', tier: 'standard', scope: ['teg.transfer'],
  issued_at: '2026-10-14T00:00:00Z', content_hash: 'ab'.repeat(32), resolved: { valid: true, effective_scope: ['teg.transfer'], reasons: [] } })
const challenge = { id: 'ch1', action_type: 'contract.release', action_ref: null, challenge_hash: 'cd'.repeat(32),
  expires_at: '2026-10-15T05:00:00Z', facts: { amount: 5 } }
function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}
const stubs = { Icon: true, ReadFailedNotice: true, RouterLink: RouterLinkStub }
// a contract's prompt with the hand acting for the agent, at the length a registry gives identifiers
const PROVIDER = 'did:theprotocol:eu.theprotocol.cloud:5d1c7a0e-3b9f-4c2a-9e61-0f2b7c8d4e17'
const HAND = 'did:theprotocol:eu.theprotocol.cloud:8a2f4c6e-1d3b-4f5a-b7c9-2e4d6f8a0b1c'
const contractCreate = { ...challenge, id: 'ch-create', mandate_id: 'm1', action_type: 'contracts.engage',
  action_ref: 'contract-create', methods: ['device', 'totp'],
  facts: { verb: 'contracts.engage', action_ref: 'contract-create', mandate_id: 'm1', amount: '250', currency: 'ECU',
           agent_did: 'did:theprotocol:eu.theprotocol.cloud:c3e5a7b9-0d2f-4a6c-8e1b-3d5f7a9c1e2b',
           acting_hand_did: HAND, counterparty_did: PROVIDER, counterparty_home_registry: 'https://eu.theprotocol.cloud' } }

describe('the Cockpit Card', () => {
  beforeEach(() => {
    h.api = {}
    h.api.delegatable = vi.fn().mockResolvedValue({ mode: 'enforce', delegatable: ['teg.transfer'], non_delegatable: [], presence: { totp_enrolled: true } })
    h.api.myMandates = vi.fn().mockResolvedValue({ mandates: [mandate('m1'), mandate('m2')] })
    h.api.pendingChallenges = vi.fn().mockResolvedValue({ challenges: [challenge] })
  })

  it('V0683 83-DY: a prompt a code approves is sent to Approvals, with no code field and no cut of its facts', async () => {
    h.api.pendingChallenges = vi.fn().mockResolvedValue({ challenges: [contractCreate] })
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    expect(w.findAll('input[placeholder="TOTP"]'), 'no code approves it here').toHaveLength(0)
    expect(w.findAll('button').filter((b) => b.text() === 'Approve')).toHaveLength(0)
    const to = w.find('[data-testid="ck-in-approvals"]')
    expect(to.text()).toBe('Read it whole and approve it in Approvals.')
    expect(w.findComponent(RouterLinkStub).props('to')).toEqual({ name: 'pocket-approvals' })
    expect(w.text(), 'no part of the facts is shown here').not.toContain('acting_hand_did')
    expect(w.text()).not.toContain(HAND)
    expect(w.findAll('button').filter((b) => b.text() === 'Deny'), 'Deny stays').toHaveLength(1)
    w.unmount()
  })

  it('a refused deny says why', async () => {
    h.api.denyChallenge = vi.fn().mockRejectedValue(refused('challenge is no longer pending'))
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    await w.findAll('button').find((b) => b.text() === 'Deny')!.trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ck-confirm-error"]').text()).toBe('Not denied: challenge is no longer pending')
    w.unmount()
  })

  it('a device-only prompt points to an enrolled device, and the removal cancel offers no Deny', async () => {
    h.api.pendingChallenges = vi.fn().mockResolvedValue({ challenges: [
      { ...challenge, id: 'ch-dev', action_type: 'device_add', methods: ['device'] },
      { ...challenge, id: 'ch-cx', action_type: 'device_removal.cancel', methods: ['device'] },
      { ...challenge, id: 'ch-code', methods: ['device', 'totp'] },
    ] })
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    expect(w.findAll('input[placeholder="TOTP"]'), 'no code field on any prompt').toHaveLength(0)
    expect(w.findAll('[data-testid="ck-in-approvals"]'), 'the prompt that takes a code').toHaveLength(1)
    expect(w.findAll('[data-testid="ck-device-only"]')).toHaveLength(2)
    expect(w.findAll('button').filter((b) => b.text() === 'Deny'), 'no Deny on the removal cancel').toHaveLength(2)
    w.unmount()
  })

  it("V0683 83-DX: a removal's own prompt offers no Deny either; a new device's still does", async () => {
    h.api.pendingChallenges = vi.fn().mockResolvedValue({ challenges: [
      { ...challenge, id: 'ch-rm', action_type: 'device_key_remove', methods: ['device'] },
      { ...challenge, id: 'ch-dev', action_type: 'device_add', methods: ['device'] },
    ] })
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    const denies = w.findAll('button').filter((b) => b.text() === 'Deny')
    expect(denies, 'Deny only on the new device').toHaveLength(1)
    await denies[0].trigger('click')
    await flushPromises()
    expect(h.api.denyChallenge).toHaveBeenCalledWith('ch-dev')
    w.unmount()
  })

  it("a refusal sent as an object's JSON text is said by its message", async () => {
    h.api.denyChallenge = vi.fn().mockRejectedValue(refused(JSON.stringify({ error: 'challenge_not_deniable',
      message: 'This prompt is approved on an enrolled device or left to expire; it cannot be declined.' })))
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    await w.findAll('button').find((b) => b.text() === 'Deny')!.trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ck-confirm-error"]').text())
      .toBe('Not denied: This prompt is approved on an enrolled device or left to expire; it cannot be declined.')
    w.unmount()
  })

  it('a refused revoke says why, where the mandates are', async () => {
    h.api.getMandate = vi.fn().mockResolvedValue({ ...mandate('m1'), evidence: [], chain_ok: true })
    h.api.revokeMandate = vi.fn().mockRejectedValue(refused('mandate is already revoked'))
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    await w.findAll('button').find((b) => b.text().includes('did:theprotocol:m1'))!.trigger('click')
    await flushPromises()
    await w.findAll('button').find((b) => b.text().includes('Revoke'))!.trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ck-mandate-error"]').text()).toBe('Not revoked: mandate is already revoked')
    w.unmount()
  })

  it("a card's detail read landing after another card opened is dropped", async () => {
    const slow = deferred<unknown>()
    h.api.getMandate = vi.fn((id: string) => id === 'm1' ? slow.promise
      : Promise.resolve({ ...mandate('m2'), evidence: [{ seq: 1, event_type: 'issued', created_at: '2026-10-14T00:00:00Z' }], chain_ok: true }))
    const w = mount(CockpitCard, { global: { stubs } })
    await flushPromises()
    const row = (id: string) => w.findAll('button').find((b) => b.text().includes(`did:theprotocol:${id}`))!
    await row('m1').trigger('click')
    await row('m2').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('1 links, intact')
    slow.resolve({ ...mandate('m1'), evidence: [], chain_ok: false, chain_break_at: 7 })
    await flushPromises()
    expect(w.text(), "m1's broken chain is never shown under m2").not.toContain('BROKEN')
    expect(w.text()).toContain('1 links, intact')
    w.unmount()
  })
})
