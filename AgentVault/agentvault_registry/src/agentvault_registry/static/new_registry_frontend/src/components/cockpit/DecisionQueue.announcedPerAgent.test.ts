/**
 * V0684 83-EA: an ask and an announcement are one action when the same agent names the same reference. Another agent's
 * announcement under the reference of this agent's ask is not compared with that ask, and stays on the strip as its own
 * (the ask does not take its place). An announcement that stated "no counterparty" (the registry lists the facts it
 * stated) reads as stated, not as left out; one from before that list reads as it did.
 * RED on fe0bba062 (BASE): every test but the two controls at the end.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ receipts: vi.fn(), pending: vi.fn(), intents: vi.fn() }))
const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const AGENT = 'did:theprotocol:principal'
const OTHER_AGENT = 'did:theprotocol:another-agent'
const CP = 'did:theprotocol:cp'
const FACTS = {
  verb: 'contracts.engage', action_ref: 'ref-1', amount: '12', currency: 'ECU', counterparty_did: CP,
  agent_did: AGENT, mandate_id: 'm-1',
}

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

enableAutoUnmount(afterEach)

const COMPARABLE = ['verb', 'action_ref', 'mandate_id', 'agent_did', 'amount', 'currency', 'counterparty_did',
  'counterparty_home_registry']
/** An announcement as the registry hands it to the desk: each comparable fact left out null, and (from V0684) the list
 *  of the facts the agent stated. */
const announcement = (id: string, agent: string, said: Record<string, unknown>, stated?: string[]) => ({
  id, agent_did: agent, action_type: 'contracts.engage', action_ref: 'ref-1',
  facts_preview: Object.fromEntries(COMPARABLE.map(k => [k, said[k] ?? null])),
  facts_digest: `digest-${id}`, created_at: iso(-20_000), expires_at: iso(200_000), unverified: true, signable: false,
  ...(stated ? { facts_stated: stated } : {}),
})
const ask = (facts: Record<string, unknown>) => ({
  id: 'ch-1', mandate_id: 'm-1', action_type: 'contracts.engage', action_ref: 'ref-1', facts,
  challenge_hash: 'ab', created_at: iso(-10_000), expires_at: iso(600_000), facts_digest: 'digest-now', posture: 'standard',
})

async function desk(intents: unknown[], facts: Record<string, unknown> = FACTS): Promise<VueWrapper> {
  h.intents.mockResolvedValue({ items: intents, available: true })
  h.pending.mockResolvedValue({ challenges: [ask(facts)] })
  h.receipts.mockResolvedValue({ receipts: [], count: 0 })
  const w = mount(DecisionQueue, { props: { variant: 'desk' } })
  await flushPromises()
  return w
}
const diffRows = (w: VueWrapper) =>
  w.findAll('[data-testid="dq-preflight-diff-row"]').map(r => [r.find('b').text(), r.find('s').text()])
const stripRows = (w: VueWrapper) => w.findAll('[data-testid="dq-preflight-row"]').length

describe('an announcement is read against the ask of the agent that made it', () => {
  beforeEach(() => { h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset() })

  it("compares the ask with its own agent's announcement, not another agent's under the same reference", async () => {
    const w = await desk([
      announcement('lin-other', OTHER_AGENT, { amount: '12', currency: 'ECU' }),
      announcement('lin-own', AGENT, { amount: '10', currency: 'ECU' }),
    ])
    expect(diffRows(w)).toEqual([['Amount', '10 ECU']])
  })

  it("does not compare the ask with another agent's announcement at all", async () => {
    const w = await desk([announcement('lin-other', OTHER_AGENT, { amount: '99', currency: 'ECU' })])
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it("keeps another agent's announcement on the strip: the ask is not its action", async () => {
    const w = await desk([
      announcement('lin-other', OTHER_AGENT, { amount: '12', currency: 'ECU' }),
      announcement('lin-own', AGENT, { amount: '12', currency: 'ECU' }),
    ])
    expect(stripRows(w)).toBe(1)
    expect(w.find('[data-testid="dq-preflight-row"]').text()).toContain('ref-1')
  })
})

describe('an announcement that said "no counterparty"', () => {
  beforeEach(() => { h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset() })

  it('reads as said: an ask with a counterparty is not what was announced', async () => {
    const w = await desk([announcement('lin-own', AGENT, { amount: '12', currency: 'ECU' },
                                       ['amount', 'currency', 'counterparty_did'])])
    expect(diffRows(w)).toEqual([['Counterparty', 'none at this stage']])
  })

  it('reads a hand said to be none as none', async () => {
    const w = await desk([announcement('lin-own', AGENT, { amount: '12', currency: 'ECU', counterparty_did: CP },
                                       ['amount', 'currency', 'counterparty_did', 'acting_hand_did'])],
                         { ...FACTS, acting_hand_did: 'did:theprotocol:hand-1' })
    expect(diffRows(w)).toEqual([['Through its hand', 'not shown']])
  })

  it('a fact a confirmation always holds, said to be null, still reads as left out (a control)', async () => {
    const w = await desk([announcement('lin-own', AGENT, { amount: '12', currency: 'ECU', counterparty_did: CP },
                                       ['amount', 'currency', 'counterparty_did', 'action_ref', 'agent_did'])])
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })

  it('an announcement from before the list reads a counterparty it left out as left out (a control)', async () => {
    const w = await desk([announcement('lin-own', AGENT, { amount: '12', currency: 'ECU' })])
    expect(w.find('[data-testid="dq-preflight-diff"]').exists()).toBe(false)
  })
})
