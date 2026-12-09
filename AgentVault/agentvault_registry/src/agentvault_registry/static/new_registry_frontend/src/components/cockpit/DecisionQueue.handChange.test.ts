/**
 * V0683 83-DZ: the hand acting for an agent is one of the facts a human confirms, and the server counts it in "the same
 * thing" (its facts digest). The decision card says when it changed against the last decision: a hand that acts now and
 * did not before, another hand, or a hand that no longer acts is a line of "Changed since your last decision", in the
 * words the screen shows ("not shown" for the side without the line), both sides in one language. An agent's announcement
 * is compared over what it stated: a fact it left out is no divergence, a hand it named that is not the ask's is one
 * (and so is a unit, on an ask with an amount), an amount or a unit written another way is the same, and anything else
 * the agent sent is shown as text (its JSON as received), never read through a reactive view.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { setLocale } from '@/i18n'

const h = vi.hoisted(() => ({ receipts: vi.fn(), pending: vi.fn(), intents: vi.fn() }))
const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const BASE = {
  verb: 'contracts.engage', amount: '12', currency: 'ECU', counterparty_did: 'did:theprotocol:cp',
  agent_did: 'did:theprotocol:principal', mandate_id: 'm-1',
}
const HAND_1 = 'did:theprotocol:hand-1'
const HAND_2 = 'did:theprotocol:hand-2'

const ask = (facts: Record<string, unknown>, digest: string, actionRef: string | null = null) => ({
  id: 'ch-2', mandate_id: 'm-1', action_type: 'contracts.engage', action_ref: actionRef, facts,
  challenge_hash: 'ab', created_at: iso(-10_000), expires_at: iso(600_000), facts_digest: digest, posture: 'standard',
})
const earlier = (facts: Record<string, unknown>, digest: string) => ({
  evidence_id: 1, mandate_id: 'm-1', event_type: 'challenge_approved', at: iso(-60_000), action_ref: null, payload: {},
  challenge: {
    id: 'ch-1', action_type: 'contracts.engage', facts, status: 'approved', method: 'webauthn_uv', device_id: 1,
    created_at: iso(-70_000), expires_at: iso(-10_000), resolved_at: iso(-60_000), delivery_acked_at: null,
    facts_digest: digest,
  },
})

vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: h.intents,
    receipts: h.receipts,
    ackChallenge: vi.fn(async () => ({})),
  },
}))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({
    posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => false),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}),
  }),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ supported: false, platformAvailable: ref(false), register: vi.fn(), sign: vi.fn() }),
}))

import DecisionQueue from './DecisionQueue.vue'

// each test's card goes when the test ends, so no card of an earlier test re-renders (or fails) in a later one
enableAutoUnmount(afterEach)

async function card(was: Record<string, unknown>, now: Record<string, unknown>, digests: [string, string]) {
  h.pending.mockResolvedValue({ challenges: [ask(now, digests[1])] })
  h.receipts.mockResolvedValue({ receipts: [earlier(was, digests[0])], count: 1 })
  const w = mount(DecisionQueue, { props: { variant: 'desk' } })
  await flushPromises()
  return w
}

const rows = (w: VueWrapper) =>
  w.findAll('[data-testid="dq-diff-row"]').map(r => [r.find('b').text(), r.find('s').text(), r.find('i').text()])

/** An announcement as the server hands it to the desk: the agent's facts cut to the comparable keys, each one it left
 *  out null (the hand only when named). */
const COMPARABLE = ['verb', 'action_ref', 'mandate_id', 'agent_did', 'amount', 'currency', 'counterparty_did',
  'counterparty_home_registry']
const announcement = (said: Record<string, unknown>) => ({
  id: 'lin-1', agent_did: BASE.agent_did, action_type: 'contracts.engage', action_ref: 'ref-1',
  facts_preview: { ...Object.fromEntries(COMPARABLE.map(k => [k, said[k] ?? null])),
    ...(said.acting_hand_did ? { acting_hand_did: said.acting_hand_did } : {}) },
  facts_digest: 'digest-announced', created_at: iso(-20_000), expires_at: iso(200_000), unverified: true, signable: false,
})

async function announced(said: Record<string, unknown>, now: Record<string, unknown>) {
  h.intents.mockResolvedValue({ items: [announcement(said)], available: true })
  h.pending.mockResolvedValue({ challenges: [ask(now, 'digest-now', 'ref-1')] })
  h.receipts.mockResolvedValue({ receipts: [], count: 0 })
  const w = mount(DecisionQueue, { props: { variant: 'desk' } })
  await flushPromises()
  return w
}

const preflightRows = (w: VueWrapper) =>
  w.findAll('[data-testid="dq-preflight-diff-row"]').map(r => [r.find('b').text(), r.find('s').text(), r.text()])

describe('the decision card when the hand acting for the agent changes', () => {
  beforeEach(() => {
    h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset()
    h.intents.mockResolvedValue({ items: [], available: true })
  })

  it('names a hand that acts now where the last decision had none', async () => {
    const w = await card(BASE, { ...BASE, acting_hand_did: HAND_1 }, ['digest-before', 'digest-now'])
    expect(w.find('[data-testid="dq-diff"]').text()).toContain('Changed since your last decision')
    expect(rows(w)).toEqual([['Through its hand', 'not shown', HAND_1]])
  })

  it('names the other hand when another hand acts', async () => {
    const w = await card({ ...BASE, acting_hand_did: HAND_1 }, { ...BASE, acting_hand_did: HAND_2 }, ['digest-before', 'digest-now'])
    expect(rows(w)).toEqual([['Through its hand', HAND_1, HAND_2]])
  })

  it('names a hand that no longer acts', async () => {
    const w = await card({ ...BASE, acting_hand_did: HAND_1 }, BASE, ['digest-before', 'digest-now'])
    expect(rows(w)).toEqual([['Through its hand', HAND_1, 'not shown']])
  })

  it("says nothing changed when the server reads the same thing, whatever the lines' words", async () => {
    const w = await card({ ...BASE, acting_hand_did: HAND_1 }, { ...BASE, acting_hand_did: HAND_2 }, ['same', 'same'])
    expect(w.find('[data-testid="dq-diff"]').exists()).toBe(false)
  })
})

describe("the decision card against the agent's announcement", () => {
  beforeEach(() => { h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset() })

  it('reads an announcement that said less than the ask, all of it true, as no divergence', async () => {
    const w = await announced({ amount: '12', currency: 'ECU', counterparty_did: BASE.counterparty_did },
                              { ...BASE, action_ref: 'ref-1', acting_hand_did: HAND_1 })
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('does not read a counterparty the announcement left out as one it said was none', async () => {
    const w = await announced({ amount: '12', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('names the hand when the announcement named another', async () => {
    const w = await announced({ amount: '12', currency: 'ECU', acting_hand_did: HAND_1 },
                              { ...BASE, action_ref: 'ref-1', acting_hand_did: HAND_2 })
    expect(w.find('[data-testid="dq-preflight-diff"]').text()).toContain('This is not what the agent announced')
    expect(preflightRows(w)).toEqual([['Through its hand', HAND_1, `Through its hand: ${HAND_1} → ${HAND_2}`]])
  })

  it('names a hand the announcement named that does not act', async () => {
    const w = await announced({ amount: '12', currency: 'ECU', acting_hand_did: HAND_1 }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Through its hand', HAND_1, `Through its hand: ${HAND_1} → not shown`]])
  })

  it('still names an amount that is not the one announced', async () => {
    const w = await announced({ amount: '10', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '10 ECU', 'Amount: 10 ECU → 12 ECU']])
  })

  it('reads an amount announced without its unit in the ask\'s unit', async () => {
    const w = await announced({ amount: '12' }, { ...BASE, action_ref: 'ref-1' })
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('names a unit announced without an amount when the ask is in another', async () => {
    const w = await announced({ currency: 'AVT' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '12 AVT', 'Amount: 12 AVT → 12 ECU']])
  })

  it('reads an amount and a unit written another way as the same', async () => {
    const w = await announced({ amount: '012.00', currency: ' ecu' }, { ...BASE, action_ref: 'ref-1' })
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('names an amount that differs only past what a float can hold', async () => {
    const w = await announced({ amount: '12.000000000000000001', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '12.000000000000000001 ECU', 'Amount: 12.000000000000000001 ECU → 12 ECU']])
  })

  it('names an amount announced with the other sign or other decimals', async () => {
    let w = await announced({ amount: '-12', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '-12 ECU', 'Amount: -12 ECU → 12 ECU']])
    w = await announced({ amount: '12.5', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '12.5 ECU', 'Amount: 12.5 ECU → 12 ECU']])
  })

  it('shows an amount longer than any amount', async () => {
    // how long reading it takes is pinned on the module itself (announced.test.ts), where the margin is wide
    const long = '1.' + '0'.repeat(100_000) + '1'
    const w = await announced({ amount: long, currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    const r = preflightRows(w)
    expect(r.map(x => x[0])).toEqual(['Amount'])
    expect(r[0][1]).toBe(`${long} ECU`)
  })

  it('shows what an agent stated as text, whatever it sent, and the ask with it', async () => {
    const w = await announced({ amount: JSON.parse('{"toString": 1}'), currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '{"toString":1} ECU', 'Amount: {"toString":1} ECU → 12 ECU']])
    expect(w.find('[data-testid="dq-lines"]').text()).toContain('12 ECU')
  })

  it('shows a list nested very deep as text, and the ask with it', async () => {
    // as its text, or as its bare shape where the engine cannot write it out (V8 before 13.8 cannot)
    const text = '['.repeat(100_000) + ']'.repeat(100_000)
    const w = await announced({ amount: JSON.parse(text), currency: 'ECU' }, { ...BASE, action_ref: 'ref-1' })
    const r = preflightRows(w)
    expect(r.map(x => x[0])).toEqual(['Amount'])
    expect(['[…] ECU', `${text} ECU`]).toContain(r[0][1])
    expect(w.find('[data-testid="dq-lines"]').text()).toContain('12 ECU')
  })

  it('shows an object shaped like a reactive ref as the agent sent it, not as its "value"', async () => {
    const w = await announced({ amount: JSON.parse('{"__v_isRef": true, "value": "12"}'), currency: 'ECU' },
                              { ...BASE, action_ref: 'ref-1' })
    expect(preflightRows(w)).toEqual([['Amount', '{"__v_isRef":true,"value":"12"} ECU',
                                       'Amount: {"__v_isRef":true,"value":"12"} ECU → 12 ECU']])
  })
})

describe('the decision card after a change of language', () => {
  beforeEach(() => {
    h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset()
    h.intents.mockResolvedValue({ items: [], available: true })
  })
  afterEach(async () => { await setLocale('en'); await flushPromises() })

  it('reads an announcement that matched as matching still', async () => {
    const w = await announced({ amount: '12', currency: 'ECU' }, { ...BASE, action_ref: 'ref-1', counterparty_did: null })
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
    await setLocale('fr'); await flushPromises()
    expect(w.find('[data-testid="dq-lines"]').exists()).toBe(true)
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('names only what changed since the last decision, in the new language', async () => {
    const w = await card({ ...BASE, counterparty_did: null }, { ...BASE, counterparty_did: null, acting_hand_did: HAND_1 },
                         ['digest-before', 'digest-now'])
    expect(rows(w)).toEqual([['Through its hand', 'not shown', HAND_1]])
    await setLocale('fr'); await flushPromises()
    expect(rows(w)).toEqual([['Via sa main', 'non affiché', HAND_1]])
  })
})
