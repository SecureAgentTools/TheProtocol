/**
 * V0683 83-DY: a prompt a code approves is approved where its facts are shown whole. The Cockpit Card points every
 * prompt to Approvals (views/CockpitCard.refusals.test.ts); there the queue shows a contract's provider and the hand
 * acting for the agent each on its own line, at their full length, in the reader's language, beside the code field.
 * The facts' JSON comes back with its keys by length, so a cut of it ended before the provider once the hand was named.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { computed, ref } from 'vue'

const h = vi.hoisted(() => ({ receipts: vi.fn(), pending: vi.fn(), intents: vi.fn() }))
const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
// identifiers at the length a registry gives them (its host and a UUID)
const PROVIDER = 'did:theprotocol:eu.theprotocol.cloud:5d1c7a0e-3b9f-4c2a-9e61-0f2b7c8d4e17'
const HAND = 'did:theprotocol:eu.theprotocol.cloud:8a2f4c6e-1d3b-4f5a-b7c9-2e4d6f8a0b1c'
const AGENT = 'did:theprotocol:eu.theprotocol.cloud:c3e5a7b9-0d2f-4a6c-8e1b-3d5f7a9c1e2b'
const CREATE = {
  id: 'ch-create', mandate_id: 'm-1', action_type: 'contracts.engage', action_ref: 'contract-create',
  methods: ['device', 'totp'],
  facts: {
    schema: 'cockpit.challenge.v2', verb: 'contracts.engage', action_ref: 'contract-create', mandate_id: 'm-1',
    agent_did: AGENT, amount: '250', currency: 'ECU', acting_hand_did: HAND, counterparty_did: PROVIDER,
    counterparty_home_registry: 'https://eu.theprotocol.cloud', auto_stepped_up: true,
  },
  challenge_hash: 'ab', created_at: iso(-10_000), expires_at: iso(600_000), facts_digest: 'd-1', posture: 'standard',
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

describe('a contract with a hand, in Approvals', () => {
  it("shows the provider and the hand whole, each on its own line, beside the code field", async () => {
    h.pending.mockResolvedValue({ challenges: [CREATE] })
    h.receipts.mockResolvedValue({ receipts: [], count: 0 })
    h.intents.mockResolvedValue({ items: [], available: true })
    // as Approvals mounts it on a browser that holds no device key
    const w = mount(DecisionQueue, { props: { variant: 'phone', signWith: vi.fn(async () => null), signReady: false } })
    await flushPromises()
    const lines = w.findAll('[data-testid="dq-lines"] .dq-line').map(l => [l.find('dt').text(), l.find('dd').text()])
    expect(lines).toContainEqual(['Counterparty', PROVIDER])
    expect(lines).toContainEqual(['Through its hand', HAND])
    expect(w.find('[data-testid="dq-totp"]').exists(), 'the code is typed where the facts are whole').toBe(true)
  })
})
