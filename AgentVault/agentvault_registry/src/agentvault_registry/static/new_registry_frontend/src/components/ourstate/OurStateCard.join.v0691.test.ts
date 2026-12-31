/**
 * V0691 join: the room draws both kinds of card with one component. A contract's live card in a round of changes (91-CH) says so and
 * until when, and the approval card beside it shows the facts of its act (91-CA). Neither takes the other's words or buttons.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'

vi.mock('@/services/api/chat', () => {
  const calls: Record<string, ReturnType<typeof vi.fn>> = {}
  return { chatApi: new Proxy({}, { get: (_t, k: string) => (calls[k] ??= vi.fn().mockResolvedValue({})) }) }
})
vi.mock('@/composables/useConsentPosture', () => ({
  useConsentPosture: () => ({ posture: ref(null), readFloorMs: computed(() => 0), deskAuthenticatorAllowed: computed(() => true),
    methodFloor: computed(() => 'webauthn_uv'), streakBadgeAt: computed(() => 3), load: vi.fn(async () => {}) }),
}))

import OurStateCard from '@/components/ourstate/OurStateCard.vue'

const stubs = { global: { stubs: { Icon: true } } }
const UNTIL = new Date(Date.now() + 3 * 86400_000).toISOString()
const asked = () => mount(OurStateCard, { props: { card: { v: 1, type: 'contract.live', refs: { contract_id: 'ctr_1' }, data: {
  contract_id: 'ctr_1', title: 'Harbour survey', status: 'in_progress', total_amount: '10', currency: 'ECU', client_did: 'did:p',
  client_name: 'Mara', provider_did: 'did:w', provider_name: 'Harbor', parts: [{ seq: 1, title: 'Part 1', status: 'submitted' }],
  acts: { did: 'did:w', what: 'hand_in', part: 1 }, again: { until: UNTIL, part: 1, then: 'did:p', by: 'payer' } } } as any,
  myAgents: { 'did:p': 'Mara' } }, ...stubs })
const approval = () => mount(OurStateCard, { props: { card: { v: 1, type: 'approval.request', refs: { approval_id: 'apr_1' }, data: {
  approval_id: 'apr_1', title: 'Roll', expires_at: null, production_impact: true, requester_did: 'did:x',
  act_facts: { does: ['Rolls V0691 to the five networks'], where: ['eu'], version: { from: 'V0690', to: 'V0691' },
    way_back: 'Yes: the old images stay', starts: null } } } as any, liveApproval: 'pending' }, ...stubs })

beforeEach(() => { sessionStorage.clear(); setActivePinia(createPinia()) })

describe('the two cards of a room', () => {
  it('the contract card says changes are asked and until when, with no facts of an act on it', () => {
    const w = asked()
    expect(w.text()).toContain('Changes asked')
    expect(w.text()).toContain('Changes are asked. Harbor has until')
    expect(w.find('[data-testid="act-facts"]').exists()).toBe(false)
  })

  it('the approval card beside it shows the facts of its act, and nothing of a round', () => {
    asked()
    const w = approval()
    expect(w.find('[data-testid="act-facts"]').text()).toContain('Rolls V0691 to the five networks')
    expect(w.text()).not.toContain('Changes asked')
  })
})
