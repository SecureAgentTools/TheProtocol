/**
 * V0684 83-EA: the decision card's lines are the lines of the language the card is shown in, and the acknowledgement
 * hashes exactly those lines under that language's name: after a change of language the card in front of the human is
 * redrawn in the new language, and a card that comes forward later (whose amount the queue had already read in the old
 * language) is shown and acknowledged in the new one. A challenge's facts are read as the registry sent them, never
 * through a deep reactive view: a fact shaped like a reactive ref is shown as what it is, not as its "value".
 * RED on fe0bba062 (BASE): every test but the control at the end.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { setLocale } from '@/i18n'
import { useI18n } from '@/composables/useI18n'
import { buildPresentation, presentationHash } from './presentation'

const h = vi.hoisted(() => ({ receipts: vi.fn(), pending: vi.fn(), intents: vi.fn(), ack: vi.fn() }))
const NOW = Date.now()
const iso = (ms: number) => new Date(NOW + ms).toISOString()
const MONEY = {
  verb: 'contracts.engage', amount: '12', currency: 'ECU', counterparty_did: 'did:theprotocol:cp',
  agent_did: 'did:theprotocol:principal', mandate_id: 'm-1',
}

const ask = (id: string, facts: Record<string, unknown>, ageMs: number) => ({
  id, mandate_id: 'm-1', action_type: String(facts.verb), action_ref: (facts.action_ref as string) ?? null, facts,
  challenge_hash: 'ab', created_at: iso(-ageMs), expires_at: iso(600_000), facts_digest: `digest-${id}`, posture: 'standard',
})

vi.mock('@/services/api/liability', () => ({
  liabilityApi: {
    pendingChallenges: h.pending,
    pendingIntents: h.intents,
    receipts: h.receipts,
    ackChallenge: h.ack,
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


async function desk(challenges: unknown[]): Promise<VueWrapper> {
  h.pending.mockResolvedValue({ challenges })
  const w = mount(DecisionQueue, { props: { variant: 'desk' } })
  await flushPromises()
  return w
}
const shown = (w: VueWrapper) =>
  w.findAll('[data-testid="dq-lines"] .dq-line').map(l => `${l.find('dt').text()}: ${l.find('dd').text()}`)
const acksOf = (id: string) => h.ack.mock.calls.filter(c => c[0] === id).map(c => c[1])
/** The card's acknowledgement goes out after a digest, which can take longer than one tick: wait for the one call. */
const acked = (id: string) => vi.waitFor(() => { expect(acksOf(id).length).toBe(1); return acksOf(id) }, { timeout: 4000 })
/** The lines the card must show for these facts in the language now set, and their hash under that language's name. */
async function expected(facts: Record<string, unknown>, locale: string) {
  const lines = buildPresentation(facts, useI18n().t as any)
  return { lines, hash: await presentationHash(lines, locale) }
}

describe('the decision card after a change of language', () => {
  beforeEach(() => {
    h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset(); h.ack.mockReset()
    h.ack.mockResolvedValue({})
    h.receipts.mockResolvedValue({ receipts: [], count: 0 })
    h.intents.mockResolvedValue({ items: [], available: true })
  })
  afterEach(async () => { await setLocale('en'); await flushPromises() })

  it('redraws the card in front of the human in the new language', async () => {
    const w = await desk([ask('ch-a', { ...MONEY, action_ref: 'ref-a' }, 20_000)])
    expect(shown(w).join(' | ')).toContain('Amount')
    await setLocale('fr'); await flushPromises()
    const fr = shown(w).join(' | ')
    expect(fr).toContain('Montant')
    expect(fr).not.toContain('Amount')
    await acked('ch-a')   // its digest ends in this test, not in the next one's count
  })

  it('shows and acknowledges a card that comes forward later in the language it is shown in', async () => {
    const A = ask('ch-a', { ...MONEY, action_ref: 'ref-a' }, 20_000)
    const B = ask('ch-b', { ...MONEY, amount: '30', action_ref: 'ref-b' }, 10_000)
    const w = await desk([A, B])
    expect(w.findAll('[data-testid="dq-queued-row"]').length).toBe(1)     // B waits; the queue reads its amount
    expect((await acked('ch-a')).map(a => a.locale)).toEqual(['en'])
    await setLocale('fr'); await flushPromises()
    h.pending.mockResolvedValue({ challenges: [B] })                         // A was answered
    await (w.vm as any).reload(); await flushPromises()
    const want = await expected(B.facts, 'fr')
    expect(shown(w)).toEqual(want.lines.map(l => `${l.label}: ${l.value}`))
    const [ackB] = await acked('ch-b')
    expect(ackB.locale).toBe('fr')
    expect(want.hash).toBeTruthy()
    expect(ackB.presentation_hash).toBe(want.hash)
  })
})

describe("a challenge's facts as the registry sent them", () => {
  beforeEach(() => {
    h.receipts.mockReset(); h.pending.mockReset(); h.intents.mockReset(); h.ack.mockReset()
    h.ack.mockResolvedValue({})
    h.receipts.mockResolvedValue({ receipts: [], count: 0 })
    h.intents.mockResolvedValue({ items: [], available: true })
  })

  const VOTE = {
    verb: 'governance.vote', kind: 'governance.vote', proposal_id: 7, choice: 'for',
    agent_did: 'did:theprotocol:principal', mandate_id: 'm-1',
  }

  it('shows a fact shaped like a reactive ref as what it is, and acknowledges those lines', async () => {
    const facts = { ...VOTE, proposal_title: JSON.parse('{"__v_isRef": true, "value": "Lower the fee"}') }
    const w = await desk([ask('ch-v', facts, 10_000)])
    const want = await expected(facts, 'en')
    const proposal = shown(w).find(l => l.startsWith('Proposal'))
    expect(proposal).toBe(`Proposal: ${want.lines.find(l => l.key === 'proposal')!.value}`)
    expect(proposal).not.toContain('Lower the fee')
    expect((await acked('ch-v'))[0].presentation_hash).toBe(want.hash)
  })

  it('shows a plain title as the title (the control)', async () => {
    const w = await desk([ask('ch-v', { ...VOTE, proposal_title: 'Lower the fee' }, 10_000)])
    expect(shown(w)).toContain('Proposal: #7 Lower the fee')
  })
})
